"""Private helper for a single KDE RemoteDesktop portal session.

The system Python supplies Gio's file descriptor passing and the PipeWire
GStreamer plugin. Only fixed operations from the Electron controller arrive
on stdin. No provider or caller supplies a D-Bus address or script.
"""

import base64
import json
import os
import sys
import tempfile
import uuid

import gi
from gi.repository import Gio, GLib

bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
desktop = "org.freedesktop.portal.Desktop"
root = "/org/freedesktop/portal/desktop"
remote = "org.freedesktop.portal.RemoteDesktop"
cast = "org.freedesktop.portal.ScreenCast"
kwin = "org.kde.KWin"
session = None
streams = []
variant = GLib.Variant


def call(service, path, interface, method, args=None):
    return bus.call_sync(service, path, interface, method, args, None, 0, 2000, None).unpack()


def request(interface, method, signature, *args, **opts):
    token = "rt" + uuid.uuid4().hex
    path = root + "/request/" + bus.get_unique_name()[1:].replace(".", "_") + "/" + token
    response = []
    loop = GLib.MainLoop()

    def received(_, sender, path, interface, signal, values):
        response.extend(values.unpack())
        loop.quit()

    watch = bus.signal_subscribe(
        desktop, "org.freedesktop.portal.Request", "Response", path, None, 0, received
    )
    try:
        opts["handle_token"] = variant("s", token)
        (actual,) = call(desktop, root, interface, method, variant(signature, (*args, opts)))
        if actual != path:
            raise RuntimeError("Unexpected portal response")
        loop.run()
        if response[0] != 0:
            raise RuntimeError("Permission declined")
        return response[1]
    finally:
        bus.signal_unsubscribe(watch)


def supports_persistence():
    try:
        (version,) = call(
            desktop, root, "org.freedesktop.DBus.Properties", "Get",
            variant("(ss)", (remote, "version")),
        )
        return version >= 2
    except Exception:
        return False


def start(remember=False, restore_token=""):
    global session, streams
    session = request(
        remote,
        "CreateSession",
        "(a{sv})",
        session_handle_token=variant("s", "rt" + uuid.uuid4().hex),
    )["session_handle"]
    # Only RemoteDesktop controls persistence for a combined session.
    devices = {"types": variant("u", 3)}
    persist = remember and supports_persistence()
    if persist:
        devices["persist_mode"] = variant("u", 2)
        if restore_token:
            devices["restore_token"] = variant("s", restore_token)
    request(remote, "SelectDevices", "(oa{sv})", session, **devices)
    request(
        cast,
        "SelectSources",
        "(oa{sv})",
        session,
        types=variant("u", 1),
        multiple=variant("b", True),
        cursor_mode=variant("u", 1),
    )
    result = request(remote, "Start", "(osa{sv})", session, "")
    if result["devices"] & 3 != 3:
        raise RuntimeError("Missing keyboard or pointer permission")
    streams = [
        (node, *meta["position"], *meta["size"])
        for node, meta in result.get("streams", [])
        if meta.get("source_type") == 1 and "position" in meta and "size" in meta
    ]
    return {"streams": streams, "restoreToken": result.get("restore_token", "") if persist else ""}


# The window search service does not expose keyboard focus, stacking or
# cursor position. Take a one-shot compositor snapshot, then unload it.
# KWin lists an app's menus and panels (xdg_popup) as their own windows above
# it. It sets their parent from the protocol, which a client can't point at
# another client's surface. An X11 app's menus (override-redirect windows, such
# as Steam's) are listed too, but KWin never gives them a parent. managed is
# false for those alone, and their pid comes from the X server, not the app.
SCRIPT = """
const windows = workspace.stackingOrder.filter(w => !w.minimized &&
    (!w.desktops.length || w.desktops.includes(workspace.currentDesktopForScreen(w.output))) &&
    (!w.activities.length || w.activities.includes(workspace.currentActivity)));
const data = {
    cursor: workspace.cursorPos,
    windows: windows.map(w => ({
        id: String(w.internalId), active: w === workspace.activeWindow,
        frame: w.frameGeometry, pid: w.pid, app: String(w.resourceClass),
        popup: w.popupWindow === true, unmanaged: w.managed === false,
        parent: w.transientFor ? String(w.transientFor.internalId) : ""
    }))
};
callDBus("BUSNAME", "/Snapshot", "org.raticode.Snapshot", "Ready", JSON.stringify(data));
"""
interface = Gio.DBusNodeInfo.new_for_xml("""
<node><interface name="org.raticode.Snapshot">
<method name="Ready"><arg type="s" direction="in"/></method>
</interface></node>""").interfaces[0]


def snapshot(target=None):
    (owner,) = call(
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "GetNameOwner",
        variant("(s)", (kwin,)),
    )
    loop = GLib.MainLoop()
    entries = []

    def receive(_, sender, path, iface, method, args, invocation):
        if owner == sender:
            entries.append(args.unpack()[0])
            loop.quit()
        invocation.return_value(None)

    script = "rt-" + uuid.uuid4().hex
    handle = bus.register_object("/Snapshot", interface, receive)
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".js", dir=os.environ["XDG_RUNTIME_DIR"]
        ) as f:
            f.write(SCRIPT.replace("BUSNAME", bus.get_unique_name()))
            f.flush()
            api = "org.kde.kwin.Scripting"
            (idx,) = call(owner, "/Scripting", api, "loadScript", variant("(ss)", (f.name, script)))
            if idx < 0:
                raise RuntimeError("KWin script unavailable")
            try:
                call(owner, "/Scripting/Script" + str(idx), "org.kde.kwin.Script", "run")
                timer = GLib.timeout_add(500, loop.quit)
                loop.run()
                if not entries:
                    raise RuntimeError("KWin timeout")
                GLib.source_remove(timer)
                state = json.loads(entries[0])
                if target:
                    (info,) = call(owner, "/KWin", kwin, "getWindowInfo", variant("(s)", (target,)))
                    state["info"] = {
                        key: info.get(key)
                        for key in (
                            "uuid",
                            "pid",
                            "resourceClass",
                            "minimized",
                            "localhost",
                            "excludeFromCapture",
                            "type",
                            "hasTransientParent",
                            "caption",
                        )
                    }
                return state
            finally:
                call(owner, "/Scripting", api, "unloadScript", variant("(s)", (script,)))
    finally:
        bus.unregister_object(handle)


def capture(node):
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst

    Gst.init(None)
    _, x, y, width, height = next(item for item in streams if item[0] == node)
    # Open a new stream after the pre-capture window check. Never reuse a
    # buffered frame left from another application.
    values, fds = bus.call_with_unix_fd_list_sync(
        desktop,
        root,
        cast,
        "OpenPipeWireRemote",
        variant("(oa{sv})", (session, {})),
        None,
        0,
        3000,
        None,
        None,
    )
    fd = fds.get(values.unpack()[0])
    pipe = Gst.parse_launch(
        f"pipewiresrc fd={fd} path={node} ! videoconvert ! videoscale ! "
        f"video/x-raw,format=BGRx,width={width},height={height} ! "
        "appsink name=frame max-buffers=1 drop=true sync=false"
    )
    try:
        pipe.set_state(Gst.State.PLAYING)
        sample = pipe.get_by_name("frame").emit("try-pull-sample", 3 * Gst.SECOND)
        data = sample.get_buffer().extract_dup(0, width * height * 4)
        return base64.b64encode(data).decode("ascii")
    finally:
        pipe.set_state(Gst.State.NULL)


def dispatch(op, args):
    if op == "snapshot":
        return snapshot(*args)
    if op == "start":
        return start(*args)
    if op == "capture":
        return capture(*args)
    signatures = {
        "KeyboardKeysym": "iu",
        "KeyboardKeycode": "iu",
        "PointerMotionAbsolute": "udd",
        "PointerButton": "iu",
        "PointerAxisDiscrete": "ui",
    }
    call(
        desktop,
        root,
        remote,
        "Notify" + op,
        variant("(oa{sv}" + signatures[op] + ")", (session, {}, *args)),
    )
    return True


try:
    for line in sys.stdin:
        try:
            print(json.dumps({"result": dispatch(*json.loads(line))}), flush=True)
        except Exception:
            # D-Bus and GStreamer errors can contain private window information.
            print('{"failed":true}', flush=True)
finally:
    if session:
        call(desktop, session, "org.freedesktop.portal.Session", "Close")
