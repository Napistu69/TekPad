"""One running window: a second start hands its files to the open TekPad window and exits.

Each test runs real TekPad processes (python app.py ...) offscreen, with their own settings folder and their
own local-socket name, so they never touch a TekPad you may have open."""
import json
import os
import socket
import subprocess
import sys
import time
import uuid

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)




def wait_for(cond, timeout=20.0, step=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return bool(cond())


class Launch:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.cfg = tmp_path / "cfg"
        self.cfg.mkdir(exist_ok=True)
        self.name = "TekPad-test-" + uuid.uuid4().hex[:12]
        self.procs = []

    def env(self):
        e = dict(os.environ)
        e.update(QT_QPA_PLATFORM="offscreen", TEKPAD_CONFIG=str(self.cfg / "config.json"),
                 TEKPAD_LEGACY_CONFIG="", TEKPAD_INSTANCE=self.name)
        if sys.platform == "win32":
            e.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
        return e

    def settings(self, **kw):
        data = {"settings": dict({"restore_session": False, "watch_files": False}, **kw)}
        (self.cfg / "config.json").write_text(json.dumps(data), encoding="utf-8")

    def start(self, *files):
        p = subprocess.Popen([sys.executable, os.path.join(ROOT, "app.py"), *map(str, files)],
                             cwd=ROOT, env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.procs.append(p)
        return p

    def listening(self):
        from PySide6.QtNetwork import QLocalSocket
        s = QLocalSocket()
        s.connectToServer(self.name)
        ok = s.waitForConnected(200)
        s.abort()
        return ok

    def ask(self, paths):
        """Act as a second start would, and report whether the running window accepted."""
        from tekpad import instance
        return instance.send_to_running([str(p) for p in paths], self.name)

    def close(self):
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
        for p in self.procs:
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(5)


@pytest.fixture
def launch(app, tmp_path):
    lz = Launch(tmp_path)
    yield lz
    lz.close()


def make_file(tmp_path, name, text="hello\n"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_second_launch_hands_the_file_over_and_exits_zero(launch, tmp_path):
    a = make_file(tmp_path, "a.txt")
    b = make_file(tmp_path, "b.txt")
    first = launch.start(a)
    assert wait_for(launch.listening), "first TekPad never started listening"
    second = launch.start(b)
    assert second.wait(30) == 0
    assert first.poll() is None, "the first window must stay open"
    # the running window is still answering, and still the one listening
    assert launch.ask([]) is True


def test_second_launch_with_no_file_just_comes_forward_and_exits(launch, tmp_path):
    first = launch.start()
    assert wait_for(launch.listening)
    second = launch.start()
    assert second.wait(30) == 0
    assert first.poll() is None


def test_toggle_off_opens_a_separate_window(launch, tmp_path):
    launch.settings(single_window=False)
    a = make_file(tmp_path, "a.txt")
    b = make_file(tmp_path, "b.txt")
    first = launch.start(a)
    assert wait_for(lambda: first.poll() is not None or launch.listening() or time.sleep(0.5))
    time.sleep(1.0)
    second = launch.start(b)
    time.sleep(4.0)
    assert second.poll() is None, "with the setting off the second start must keep its own window"
    assert first.poll() is None


def test_running_window_with_toggle_off_says_no(launch, tmp_path):
    first = launch.start()
    assert wait_for(launch.listening)
    # switch the setting off in the saved settings: the running window reads its own live setting, so this
    # checks the new start's side: a start with the setting off never asks and keeps its own window
    launch.settings(single_window=False)
    second = launch.start(make_file(tmp_path, "c.txt"))
    time.sleep(4.0)
    assert second.poll() is None


def test_files_reach_the_running_window_as_tabs(app, make_window, tmp_path):
    """In-process: the server opens handed-over files as tabs, and an already open file is just focused."""
    from tekpad import instance
    import threading
    a = make_file(tmp_path, "a.txt")
    b = make_file(tmp_path, "b.txt")
    win = make_window(paths=[a])
    name = "TekPad-test-" + uuid.uuid4().hex[:12]
    srv = instance.InstanceServer(win, name=name, accepts=lambda: win.settings.single_window)
    assert srv.listen()
    got = []
    srv.files_received.connect(got.append)

    code = ("import sys; from PySide6.QtCore import QCoreApplication; a = QCoreApplication([]); "
            "sys.path.insert(0, %r); from tekpad import instance; "
            "print('YES' if instance.send_to_running(sys.argv[2:], sys.argv[1]) else 'NO')" % ROOT)

    def hand(paths):
        p = subprocess.Popen([sys.executable, "-c", code, name, *map(str, paths)], cwd=ROOT,
                             env=dict(os.environ, QT_QPA_PLATFORM="offscreen"), stdout=subprocess.PIPE)
        assert wait_for(lambda: _pump_once(app) and p.poll() is not None, 20)
        return p.communicate()[0].decode().strip() == "YES"

    assert hand([b]) is True
    win.wait_idle()
    assert [os.path.basename(d.path) for d in win.docs] == ["a.txt", "b.txt"]
    assert os.path.basename(win.current_doc().path) == "b.txt"
    assert hand([a]) is True
    assert len(win.docs) == 2, "an open file is focused, not opened twice"
    assert os.path.basename(win.current_doc().path) == "a.txt"
    win.settings.single_window = False
    assert hand([b]) is False, "a window with the setting off refuses, so the new start opens its own window"
    srv.close()


def _pump_once(app):
    app.processEvents()
    return True


def test_stale_socket_left_after_a_crash_is_recovered(app, make_window):
    from tekpad import instance
    name = "TekPad-test-" + uuid.uuid4().hex[:12]
    if sys.platform != "win32":
        # a Unix socket file left behind by a process that died without cleaning up
        path = os.path.join("/tmp", name)
        if os.path.exists(path):
            os.unlink(path)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(path)
        s.close()
        assert os.path.exists(path)
    win = make_window()
    srv = instance.InstanceServer(win, name=name)
    assert srv.listen(), "a stale socket must not stop the new window from listening"
    assert srv.server.isListening()
    srv.close()
    if sys.platform != "win32" and os.path.exists(path):
        os.unlink(path)


def test_second_listener_does_not_take_over_a_live_one(app, make_window):
    from tekpad import instance
    name = "TekPad-test-" + uuid.uuid4().hex[:12]
    w1, w2 = make_window(), make_window()
    s1 = instance.InstanceServer(w1, name=name)
    s2 = instance.InstanceServer(w2, name=name)
    assert s1.listen()
    assert not s2.listen()
    assert s1.server.isListening()
    s1.close()


def test_server_name_is_per_user_and_local():
    from tekpad import instance
    n = instance.server_name()
    assert n.startswith("TekPad-")
    assert "/" not in n and "\\\\" not in n


def test_setting_defaults_on_and_is_saved(isolated_config):
    from tekpad.settings import Settings
    s = Settings.load()
    assert s.single_window is True
    s.single_window = False
    s.save()
    assert Settings.load().single_window is False
    assert Settings.from_dict({"single_window": "no"}).single_window is True
