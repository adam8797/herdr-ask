"""Platform pieces: the file lock, process checks, running .py tools."""
import os
import subprocess
import sys

from conftest import ROOT

from herdr_ask import compat

WRITER = """
import sys
sys.path.insert(0, sys.argv[1])
from herdr_ask.store import Store
s = Store(sys.argv[2])
for _ in range(int(sys.argv[3])):
    with s.transaction() as st:
        st["inboxes"]["n"] = st["inboxes"].get("n", 0) + 1
"""


def test_lock_serialises_writers_across_processes(tmp_path):
    procs = [subprocess.Popen([sys.executable, "-c", WRITER, ROOT, str(tmp_path), "40"]) for _ in range(4)]
    assert [p.wait(timeout=120) for p in procs] == [0] * 4
    from herdr_ask.store import Store
    assert Store(str(tmp_path)).read()["inboxes"]["n"] == 160


def test_pid_alive():
    assert compat.pid_alive(os.getpid())
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert not compat.pid_alive(p.pid)


def test_py_tools_run_with_this_python(tmp_path):
    tool = tmp_path / "tool.py"
    tool.write_text("import sys; print('ok', *sys.argv[1:])")
    from herdr_ask import herdr
    r = herdr.call([str(tool), "a b", '{"x": "é"}'])
    assert r.stdout.strip() == 'ok a b {"x": "é"}'
