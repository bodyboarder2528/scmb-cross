"""Screen capture for SCMB.

Three sources, all with the same interface: start(on_ready, on_error), ready(), crop(box), stop().
  * PortalCapture  - Wayland: the desktop's own screen-share prompt (xdg-desktop-portal ScreenCast)
                     read through GStreamer from PipeWire. KDE asks once which screen to share; the
                     answer is remembered with a restore token, so later starts are silent.
  * MssCapture     - X11 and Windows: reads just the boxes straight off the screen with `mss`
                     (the same library the Windows original uses). No prompt.
  * FileCapture    - testing: a still image (or a folder of them) instead of the screen.

crop(box) takes a box in screen coordinates relative to the chosen monitor (logical pixels on
Wayland) and returns a grayscale numpy image, or None.

on_ready(info) gets {'restore_token', 'position' (x, y) or None, 'size' (w, h) or None}.
"""
import os
import threading

import cv2
import numpy as np


def _crop_frame(frame, box, scale):
    """Cut a box (logical px) out of a physical-pixel BGRA frame, as grayscale."""
    x, y = int(round(box["x"] * scale)), int(round(box["y"] * scale))
    w, h = max(1, int(round(box["w"] * scale))), max(1, int(round(box["h"] * scale)))
    H, W = frame.shape[:2]
    x, y = max(0, min(x, W - 1)), max(0, min(y, H - 1))
    part = frame[y:y + h, x:x + w]
    if part.size == 0:
        return None
    gray = cv2.cvtColor(part, cv2.COLOR_BGRA2GRAY)
    if abs(scale - 1.0) > 0.01:  # keep the OCR input the size the thresholds were tuned for
        gray = cv2.resize(gray, (max(1, int(round(box["w"]))), max(1, int(round(box["h"])))),
                          interpolation=cv2.INTER_AREA)
    return gray


# ---------------------------------------------------------------- Wayland
class PortalCapture:
    """Needs a dbus GLib main loop running (the GTK app provides it)."""

    PORTAL = "org.freedesktop.portal.Desktop"
    PORTAL_PATH = "/org/freedesktop/portal/desktop"
    SC_IFACE = "org.freedesktop.portal.ScreenCast"
    REQ_IFACE = "org.freedesktop.portal.Request"

    def __init__(self, restore_token=None):
        import dbus
        from dbus.mainloop.glib import DBusGMainLoop
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
        Gst.init(None)
        DBusGMainLoop(set_as_default=True)  # portal replies arrive as signals on the GTK main loop
        self.dbus, self.Gst = dbus, Gst
        self.bus = dbus.SessionBus()
        self.portal = self.bus.get_object(self.PORTAL, self.PORTAL_PATH)
        self.sc = dbus.Interface(self.portal, self.SC_IFACE)
        self.restore_token = restore_token
        self.session = None
        self.pipeline = None
        self.sink = None
        self._lock = threading.Lock()
        self._frame = None
        self.logical_w = None  # set by the app once it knows the monitor's logical width

    # --- portal request plumbing -------------------------------------------------
    def _request(self, method, *args, options, on_response):
        import secrets
        token = "scmb" + secrets.token_hex(6)
        options["handle_token"] = token
        sender = self.bus.get_unique_name()[1:].replace(".", "_")
        path = f"{self.PORTAL_PATH}/request/{sender}/{token}"

        def handler(code, results):
            match.remove()
            on_response(int(code), results)

        match = self.bus.add_signal_receiver(handler, "Response", self.REQ_IFACE, self.PORTAL, path)
        getattr(self.sc, method)(*args, options)

    def start(self, on_ready, on_error):
        import secrets
        dbus = self.dbus

        def fail(step, code):
            on_error(f"screen share {step} was cancelled or failed (code {code})")

        def created(code, res):
            if code:
                return fail("setup", code)
            self.session = res["session_handle"]
            opts = {"types": dbus.UInt32(1), "multiple": False,
                    "cursor_mode": dbus.UInt32(1), "persist_mode": dbus.UInt32(2)}
            if self.restore_token:
                opts["restore_token"] = self.restore_token
            self._request("SelectSources", dbus.ObjectPath(self.session), options=opts, on_response=selected)

        def selected(code, res):
            if code:
                return fail("source selection", code)
            self._request("Start", dbus.ObjectPath(self.session), "", options={}, on_response=started)

        def started(code, res):
            if code:
                return fail("start", code)
            streams = res.get("streams") or []
            if not streams:
                return on_error("no screen was shared")
            node, props = streams[0]
            self.restore_token = str(res.get("restore_token", "")) or self.restore_token
            fd = self.sc.OpenPipeWireRemote(dbus.ObjectPath(self.session), {}).take()
            try:
                self._start_pipeline(fd, int(node))
            except Exception as e:  # noqa: BLE001
                return on_error(f"couldn't open the PipeWire stream: {e}")
            pos = tuple(int(v) for v in props["position"]) if "position" in props else None
            size = tuple(int(v) for v in props["size"]) if "size" in props else None
            on_ready({"restore_token": self.restore_token, "position": pos, "size": size})

        self._request("CreateSession", options={"session_handle_token": "scmb" + secrets.token_hex(4)},
                      on_response=created)

    # --- GStreamer -----------------------------------------------------------------
    def _start_pipeline(self, fd, node):
        Gst = self.Gst
        desc = (f"pipewiresrc fd={fd} path={node} always-copy=true do-timestamp=true keepalive-time=1000 "
                "! videoconvert ! video/x-raw,format=BGRx "
                "! appsink name=sink emit-signals=true max-buffers=1 drop=true sync=false")
        self.pipeline = Gst.parse_launch(desc)
        self.sink = self.pipeline.get_by_name("sink")
        self.sink.connect("new-sample", self._on_sample)
        self.pipeline.set_state(Gst.State.PLAYING)

    def _on_sample(self, sink):
        Gst = self.Gst
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        caps = sample.get_caps().get_structure(0)
        w, h = caps.get_value("width"), caps.get_value("height")
        buf = sample.get_buffer()
        ok, info = buf.map(Gst.MapFlags.READ)
        if ok:
            try:
                stride = len(info.data) // h
                arr = np.frombuffer(info.data, dtype=np.uint8, count=stride * h).reshape(h, stride)
                frame = arr[:, : w * 4].reshape(h, w, 4).copy()
            finally:
                buf.unmap(info)
            with self._lock:
                self._frame = frame
        return Gst.FlowReturn.OK

    def ready(self):
        return self._frame is not None

    def crop(self, box):
        with self._lock:
            frame = self._frame
        if frame is None:
            return None
        scale = (frame.shape[1] / self.logical_w) if self.logical_w else 1.0
        return _crop_frame(frame, box, scale)

    def stop(self):
        if self.pipeline:
            self.pipeline.set_state(self.Gst.State.NULL)
        if self.session:
            try:
                self.bus.get_object(self.PORTAL, self.session).Close(
                    dbus_interface="org.freedesktop.portal.Session")
            except self.dbus.DBusException:
                pass


# ---------------------------------------------------------------- X11 / Windows
class MssCapture:
    """Grabs only the boxes, straight off the screen. `monitor` is mss numbering: 1 = main screen.

    mss objects belong to the thread that made them, so each thread (the GUI thread for start(),
    the worker for crop()) gets its own.
    """

    def __init__(self, monitor=1):
        import mss  # noqa: F401  (fail early with a clear ImportError if it's missing)
        self.monitor_index = int(monitor or 1)
        self.mon = None
        self._local = threading.local()

    def _sct(self):
        s = getattr(self._local, "sct", None)
        if s is None:
            import mss
            make = getattr(mss, "MSS", None) or mss.mss  # mss 10.2+ renamed mss.mss() to mss.MSS()
            s = self._local.sct = make()
        return s

    def start(self, on_ready, on_error):
        mons = self._sct().monitors  # [0] = all screens together, [1..] = each screen
        if len(mons) < 2:
            return on_error("no screens found to read")
        if not 1 <= self.monitor_index < len(mons):
            print(f"[SCMB] Screen {self.monitor_index} doesn't exist, using screen 1 "
                  f"({len(mons) - 1} found).")
            self.monitor_index = 1
        self.mon = dict(mons[self.monitor_index])
        on_ready({"restore_token": None, "position": (self.mon["left"], self.mon["top"]),
                  "size": (self.mon["width"], self.mon["height"])})

    def ready(self):
        return self.mon is not None

    def crop(self, box):
        m = self.mon
        if m is None:
            return None
        x = max(0, min(int(box["x"]), m["width"] - 1))
        y = max(0, min(int(box["y"]), m["height"] - 1))
        w = max(1, min(int(box["w"]), m["width"] - x))
        h = max(1, min(int(box["h"]), m["height"] - y))
        shot = self._sct().grab({"left": m["left"] + x, "top": m["top"] + y, "width": w, "height": h})
        return cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2GRAY)

    def stop(self):
        pass


# ---------------------------------------------------------------- testing
class FileCapture:
    """Test source: a still image (or a folder of images, cycled) instead of the screen."""

    def __init__(self, path):
        files = [path] if os.path.isfile(path) else sorted(
            os.path.join(path, f) for f in os.listdir(path) if f.lower().endswith((".png", ".jpg", ".jpeg")))
        self.frames = [cv2.cvtColor(cv2.imread(f), cv2.COLOR_BGR2BGRA) for f in files]
        self.i = 0
        self.logical_w = None
        self._ok = False

    def start(self, on_ready, on_error):
        if not self.frames:
            return on_error("no test images found")
        self._ok = True
        h, w = self.frames[0].shape[:2]
        on_ready({"restore_token": None, "position": None, "size": (w, h)})

    def ready(self):
        return self._ok

    def crop(self, box):
        self.i = (self.i + 1) % (len(self.frames) * 100)
        return _crop_frame(self.frames[self.i // 100], box, 1.0)

    def stop(self):
        pass
