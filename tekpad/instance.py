"""One running TekPad window: files opened from Explorer, "Open with" or a second launch go to it.

When TekPad starts and another TekPad window is already open, the new start hands its file(s) to that window
and exits quietly. The running window opens them as tabs (or switches to the tab if the file is already open)
and comes to the front. Settings -> Files -> "Open files in the running window" turns this off.

How the two copies talk: Qt's local sockets (PySide6.QtNetwork). On Windows these are *named pipes*, a
Windows feature for programs on the same computer to talk to each other. They are not network connections and
never leave the PC. The name includes your Windows user name and session, so two people on one PC never share
a window. Only your own user account may connect (QLocalServer.UserAccessOption).

After a crash, a leftover ("stale") name can block a new window from listening. Before listening, TekPad tries
to reach a running window; if nobody answers, it removes the leftover name and listens itself.
"""
from __future__ import annotations

import getpass
import json
import os
import sys
import time

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

PROTOCOL = 1
CONNECT_MS = 1500
REPLY_MS = 4000
MAX_MESSAGE = 4 * 1024 * 1024
NL = b"\n"


def _user_tag() -> str:
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    session = os.environ.get("SESSIONNAME", "") if sys.platform == "win32" else ""
    return "".join(c if c.isalnum() else "_" for c in f"{user}-{session}") or "user"


def is_portable() -> bool:
    """True when a portable.flag file sits beside TekPad.exe."""
    if not getattr(sys, "frozen", False):
        return False
    return os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "portable.flag"))


def server_name() -> str:
    override = os.environ.get("TEKPAD_INSTANCE")
    if override:
        return override
    return f"TekPad-{_user_tag()}" + ("-portable" if is_portable() else "")


def allow_foreground() -> None:
    """Windows only lets the program the user just started pass on the right to come to the front."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)      # ASFW_ANY
    except Exception:  # noqa: BLE001
        pass


def bring_to_front(win) -> None:
    if win.isMinimized():
        win.showNormal()
    elif not win.isVisible():
        win.show()
    win.raise_()
    win.activateWindow()
    if sys.platform == "win32":
        try:
            import ctypes
            hwnd = int(win.winId())
            user32 = ctypes.windll.user32
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)                     # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
        except Exception:  # noqa: BLE001
            pass


def _json(raw: bytes):
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def _read_line(sock: QLocalSocket, timeout_ms: int) -> bytes | None:
    buf = b""
    end = time.monotonic() + timeout_ms / 1000
    while NL not in buf:
        if sock.bytesAvailable():
            buf += bytes(sock.readAll())
            if len(buf) > MAX_MESSAGE:
                return None
            continue
        left = int((end - time.monotonic()) * 1000)
        if left <= 0:
            return None
        if not sock.waitForReadyRead(min(left, 250)):
            if sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
                buf += bytes(sock.readAll())
                break
    return buf.split(NL, 1)[0] if NL in buf else None


def send_to_running(paths: list[str], name: str | None = None) -> bool:
    """Hand `paths` (may be empty: just bring the window forward) to a running TekPad.
    True when a running window accepted them; False when none is running or it said no."""
    name = name or server_name()
    sock = QLocalSocket()
    sock.connectToServer(name)
    if not sock.waitForConnected(CONNECT_MS):
        return False
    allow_foreground()
    hello_raw = _read_line(sock, REPLY_MS)
    hello = _json(hello_raw) if hello_raw else None
    if not isinstance(hello, dict) or hello.get("protocol") != PROTOCOL or not hello.get("accepts", True):
        sock.abort()
        return False
    msg = {"protocol": PROTOCOL, "paths": [os.path.abspath(p) for p in paths]}
    sock.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(REPLY_MS)
    reply_raw = _read_line(sock, REPLY_MS)
    sock.disconnectFromServer()
    reply = _json(reply_raw) if reply_raw else None
    return isinstance(reply, dict) and reply.get("ok") is True


class InstanceServer(QObject):
    """Listens for later starts of TekPad and opens their files in this window."""

    files_received = Signal(list)

    def __init__(self, window, name: str | None = None, accepts=None, parent=None):
        super().__init__(parent or window)
        self.window = window
        self.name = name or server_name()
        self.accepts = accepts or (lambda: True)      # callable: does this window take files from new starts?
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._clients: dict = {}
        self.server.newConnection.connect(self._new_connection)

    def listen(self) -> bool:
        """Start listening. False if another running TekPad already listens (it stays the one window)."""
        probe = QLocalSocket()
        probe.connectToServer(self.name)
        if probe.waitForConnected(300):
            probe.abort()
            return False
        if self.server.listen(self.name):
            return True
        # Nobody answered, yet the name is taken: a leftover from a crash. Remove it and try again.
        QLocalServer.removeServer(self.name)
        return self.server.listen(self.name)

    def close(self):
        self.server.close()

    # ---- connections --------------------------------------------------------------------
    def _new_connection(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            self._clients[sock] = b""
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(lambda s=sock: self._drop(s))
            hello = {"protocol": PROTOCOL, "pid": os.getpid(), "accepts": bool(self.accepts())}
            sock.write((json.dumps(hello) + "\n").encode("utf-8"))
            sock.flush()
            if sock.bytesAvailable():
                self._read(sock)

    def _read(self, sock):
        if sock not in self._clients:
            return
        self._clients[sock] += bytes(sock.readAll())
        buf = self._clients[sock]
        if len(buf) > MAX_MESSAGE:
            self._reply(sock, False)
            return
        if NL not in buf:
            return
        del self._clients[sock]                    # one message per connection
        msg = _json(buf.split(NL, 1)[0])
        if not isinstance(msg, dict) or msg.get("protocol") != PROTOCOL or not self.accepts():
            self._reply(sock, False)
            return
        raw = msg.get("paths", [])
        paths = [p for p in raw if isinstance(p, str) and p.strip()] if isinstance(raw, list) else []
        self._reply(sock, True)
        self._open(paths)

    def _reply(self, sock, ok: bool):
        try:
            sock.write((json.dumps({"ok": ok}) + "\n").encode("utf-8"))
            sock.flush()
            sock.disconnectFromServer()
        except RuntimeError:
            pass

    def _drop(self, sock):
        self._clients.pop(sock, None)
        try:
            sock.deleteLater()
        except RuntimeError:          # already gone
            pass

    def _open(self, paths):
        win = self.window
        try:
            if paths:
                win.open_paths(paths)
            if getattr(win, "current_page", "editor") != "editor":
                win.navigate("editor")
        finally:
            bring_to_front(win)
        self.files_received.emit(paths)
