"""Wayland screen capture for SCMB-Linux.

Uses the desktop's own screen-share prompt (xdg-desktop-portal ScreenCast) and reads the
stream with GStreamer from PipeWire. KDE asks once which screen to share; the answer is
remembered with a restore token, so later starts are silent.
"""
import os
import secrets
import threading

import dbus
from dbus.mainloop.glib import DBusGMainLoop
import numpy as np
import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst, GLib  # noqa: E402

Gst.init(None)
DBusGMainLoop(set_as_default=True)  # portal replies arrive as signals on the GTK main loop

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SC_IFACE = "org.freedesktop.portal.ScreenCast"
REQ_IFACE = "org.freedesktop.portal.Request"


class PortalCapture:
    """Start with start(on_ready, on_error); then grab() returns the newest frame (BGRA numpy array).

    on_ready(info) gets {'restore_token', 'position' (x, y) or None, 'size' (w, h) logical or None}.
    Needs a dbus GLib main loop running (the GTK app provides it).
    """

    def __init__(self, restore_token=None):
        self.bus = dbus.SessionBus()
        self.portal = self.bus.get_object(PORTAL, PORTAL_PATH)
        self.sc = dbus.Interface(self.portal, SC_IFACE)
        self.restore_token = restore_token
        self.session = None
        self.pipeline = None
        self.sink = None
        self._lock = threading.Lock()
        self._frame = None
        self.frame_size = None  # physical (w, h)

    # --- portal request plumbing -------------------------------------------------
    def _request(self, method, *args, options, on_response):
        token = "scmb" + secrets.token_hex(6)
        options["handle_token"] = token
        sender = self.bus.get_unique_name()[1:].replace(".", "_")
        path = f"{PORTAL_PATH}/request/{sender}/{token}"

        def handler(code, results):
            match.remove()
            on_response(int(code), results)

        match = self.bus.add_signal_receiver(handler, "Response", REQ_IFACE, PORTAL, path)
        getattr(self.sc, method)(*args, options)

    def start(self, on_ready, on_error):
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
        desc = (f"pipewiresrc fd={fd} path={node} always-copy=true do-timestamp=true keepalive-time=1000 "
                "! videoconvert ! video/x-raw,format=BGRx "
                "! appsink name=sink emit-signals=true max-buffers=1 drop=true sync=false")
        self.pipeline = Gst.parse_launch(desc)
        self.sink = self.pipeline.get_by_name("sink")
        self.sink.connect("new-sample", self._on_sample)
        self.pipeline.set_state(Gst.State.PLAYING)

    def _on_sample(self, sink):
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
                self.frame_size = (w, h)
        return Gst.FlowReturn.OK

    def grab(self):
        with self._lock:
            return self._frame

    def stop(self):
        if self.pipeline:
            self.pipeline.set_state(Gst.State.NULL)
        if self.session:
            try:
                self.bus.get_object(PORTAL, self.session).Close(dbus_interface="org.freedesktop.portal.Session")
            except dbus.DBusException:
                pass


class FileCapture:
    """Test source: a still image (or a folder of images, cycled) instead of the screen."""

    def __init__(self, path):
        import cv2
        files = [path] if os.path.isfile(path) else sorted(
            os.path.join(path, f) for f in os.listdir(path) if f.lower().endswith((".png", ".jpg", ".jpeg")))
        self.frames = [cv2.cvtColor(cv2.imread(f), cv2.COLOR_BGR2BGRA) for f in files]
        self.i = 0
        self.frame_size = (self.frames[0].shape[1], self.frames[0].shape[0]) if self.frames else None

    def start(self, on_ready, on_error):
        if not self.frames:
            return GLib.idle_add(on_error, "no test images found")
        GLib.idle_add(on_ready, {"restore_token": None, "position": None, "size": None})

    def grab(self):
        if not self.frames:
            return None
        self.i = (self.i + 1) % (len(self.frames) * 50)
        return self.frames[self.i // 50]

    def stop(self):
        pass
