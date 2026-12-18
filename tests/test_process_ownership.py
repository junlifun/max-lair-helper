# -*- coding: utf-8 -*-
"""验证残留清理只认可核验的自家子进程，不按通用名称全局杀。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import proc as proc_mod


class _NoSuchProcess(Exception):
    pass


class _FakePsutil:
    NoSuchProcess = _NoSuchProcess

    def __init__(self, items, current=None):
        self.all = {p.pid: p for p in items}
        self.listed = list(items)
        self.current = current

    def Process(self, pid=None):
        if pid is None:
            if self.current is None:
                raise _NoSuchProcess(pid)
            return self.current
        if pid not in self.all:
            raise _NoSuchProcess(pid)
        return self.all[pid]

    def process_iter(self, attrs):
        return list(self.listed)


class _FakeProcess:
    def __init__(self, pid, name="python.exe", cmdline=None, env=None,
                 created=100.0, running=True):
        self.pid = int(pid)
        self.name = name
        self.cmdline = list(cmdline or [])
        self._env = dict(env or {})
        self._created = float(created)
        self._running = running
        self.killed = False
        self.info = {"pid": self.pid, "name": self.name, "cmdline": list(self.cmdline)}

    def create_time(self):
        return self._created

    def is_running(self):
        return self._running

    def environ(self):
        return dict(self._env)

    def kill(self):
        self.killed = True


def _env(role="host", owner_pid=999, started="100.0"):
    env = {
        proc_mod.CHILD_ROLE_ENV: role,
        proc_mod.OWNER_PID_ENV: str(owner_pid),
    }
    if started is not None:
        env[proc_mod.OWNER_START_ENV] = started
    return env


class ProcessOwnershipTests(unittest.TestCase):
    def test_dead_owner_stale_child_is_killed(self):
        child = _FakeProcess(501, cmdline=["python.exe", "bin/swsh_host.py"], env=_env())
        fake = _FakePsutil([child])
        with mock.patch.object(proc_mod, "psutil", fake):
            self.assertEqual(proc_mod.kill_stale_owned("host", "swsh_host.py"), 1)
        self.assertTrue(child.killed)

    def test_live_owner_is_never_killed(self):
        owner = _FakeProcess(999, name="pythonw.exe", cmdline=["pythonw.exe", "app.py"],
                             created=100.0, env=_env())
        child = _FakeProcess(501, cmdline=["python.exe", "bin/swsh_host.py"],
                             env=_env(owner_pid=999, started="100.0"))
        fake = _FakePsutil([owner, child])
        with mock.patch.object(proc_mod, "psutil", fake):
            self.assertEqual(proc_mod.kill_stale_owned("host", "swsh_host.py"), 0)
        self.assertFalse(child.killed)

    def test_reused_pid_with_different_create_time_is_stale(self):
        reused = _FakeProcess(999, cmdline=["other.exe"], created=555.0)
        child = _FakeProcess(501, cmdline=["python.exe", "bin/swsh_host.py"],
                             env=_env(owner_pid=999, started="100.0"))
        fake = _FakePsutil([reused, child])
        with mock.patch.object(proc_mod, "psutil", fake):
            self.assertEqual(proc_mod.kill_stale_owned("host", "swsh_host.py"), 1)
        self.assertTrue(child.killed)

    def test_missing_role_or_other_role_is_not_ours(self):
        no_role = _FakeProcess(501, cmdline=["python.exe", "bin/swsh_host.py"],
                               env={proc_mod.OWNER_PID_ENV: "999"})
        pad = _FakeProcess(502, cmdline=["python.exe", "bin/swsh_host.py"],
                           env=_env(role="pad"))
        fake = _FakePsutil([no_role, pad])
        with mock.patch.object(proc_mod, "psutil", fake):
            self.assertEqual(proc_mod.kill_stale_owned("host", "swsh_host.py"), 0)
        self.assertFalse(no_role.killed)
        self.assertFalse(pad.killed)

    def test_missing_start_time_with_live_pid_is_conservatively_kept(self):
        owner = _FakeProcess(999, name="pythonw.exe", cmdline=["pythonw.exe", "app.py"])
        child = _FakeProcess(501, cmdline=["python.exe", "bin/swsh_host.py"],
                             env=_env(owner_pid=999, started=""))
        fake = _FakePsutil([owner, child])
        with mock.patch.object(proc_mod, "psutil", fake):
            self.assertEqual(proc_mod.kill_stale_owned("host", "swsh_host.py"), 0)
        self.assertFalse(child.killed)

    def test_own_or_non_python_or_unrelated_process_is_never_killed(self):
        me = os.getpid()
        own = _FakeProcess(501, cmdline=["python.exe", "bin/swsh_host.py"],
                           env=_env(owner_pid=me))
        not_python = _FakeProcess(502, name="cmd.exe", cmdline=["cmd.exe", "swsh_host.py"],
                                  env=_env())
        unrelated = _FakeProcess(503, cmdline=["python.exe", "other.py"], env=_env())
        fake = _FakePsutil([own, not_python, unrelated])
        with mock.patch.object(proc_mod, "psutil", fake):
            self.assertEqual(proc_mod.kill_stale_owned("host", "swsh_host.py"), 0)
        for p in (own, not_python, unrelated):
            self.assertFalse(p.killed)

    def test_owner_can_explicitly_kill_only_its_own_matching_role(self):
        me = os.getpid()
        own = _FakeProcess(501, cmdline=["python.exe", "bin/swsh_host.py"],
                           env=_env(owner_pid=me))
        other = _FakeProcess(502, cmdline=["python.exe", "other.py"], env=_env(owner_pid=me))
        fake = _FakePsutil([own, other])
        with mock.patch.object(proc_mod, "psutil", fake):
            self.assertEqual(
                proc_mod.kill_stale_owned("host", "swsh_host.py", include_owner=True), 1)
        self.assertTrue(own.killed)
        self.assertFalse(other.killed)

    def test_child_owner_env_carries_verifiable_identity(self):
        pid = os.getpid()
        current = _FakeProcess(pid, created=123.5)
        fake = _FakePsutil([current], current=current)
        with mock.patch.object(proc_mod, "psutil", fake):
            env = proc_mod.child_owner_env("capture", {"PATH": "x"})
        self.assertEqual(env["PATH"], "x")
        self.assertEqual(env[proc_mod.CHILD_ROLE_ENV], "capture")
        self.assertEqual(env[proc_mod.OWNER_PID_ENV], str(pid))
        self.assertEqual(env[proc_mod.OWNER_START_ENV], "123.5")

    def test_cleanup_only_runs_scoped_roles(self):
        with mock.patch.object(proc_mod, "kill_stale_owned", return_value=0) as k:
            seen = proc_mod.cleanup_stale_children()
        self.assertEqual(set(seen), {"capture", "pad", "host"})
        self.assertEqual({c.args for c in k.call_args_list}, {
            ("capture", "capworker.py"), ("pad", "pokeldn.pad.service"),
            ("host", "swsh_host.py"),
        })
        self.assertTrue(all(c.kwargs == {"include_owner": False} for c in k.call_args_list))

    def test_cleanup_can_include_current_owners_only_on_explicit_request(self):
        with mock.patch.object(proc_mod, "kill_stale_owned", return_value=0) as k:
            proc_mod.cleanup_stale_children(include_owner=True)
        self.assertTrue(all(c.kwargs == {"include_owner": True} for c in k.call_args_list))


if __name__ == "__main__":
    unittest.main(verbosity=2)
