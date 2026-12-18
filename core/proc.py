# -*- coding: utf-8 -*-
"""按明确的父子归属清理残留子进程，绝不按通用关键字杀别的实例。

子进程启动时由 child_owner_env() 写入本进程 PID、启动时间（create_time）和角色。
只有同时满足以下条件才会被清理：
  · 是我们用同一角色启动的 Python 子进程；
  · 记录的父进程 PID 已不存在，或 PID 已被另一个不同启动时间的进程复用。
父进程还活着（例如另一个正在使用的正式版）一律不碰；无法核验身份的进程也不碰。
"""
from __future__ import annotations

import os

try:
    import psutil
except Exception:  # noqa: BLE001
    psutil = None

CHILD_ROLE_ENV = "MAXLAIR_HELPER_CHILD_ROLE"
OWNER_PID_ENV = "MAXLAIR_HELPER_OWNER_PID"
OWNER_START_ENV = "MAXLAIR_HELPER_OWNER_START"

# 角色 -> 只用于二次确认的脚本/模块关键字
CHILD_ROLES = {
    "capture": "capworker.py",
    "pad": "pokeldn.pad.service",
    "host": "swsh_host.py",
}


def child_owner_env(role: str, base: dict[str, str] | None = None) -> dict[str, str]:
    """给将启动的子进程环境加上可核验的归属标记。"""
    env = dict(os.environ if base is None else base)
    env[CHILD_ROLE_ENV] = str(role)
    env[OWNER_PID_ENV] = str(os.getpid())
    started = ""
    if psutil is not None:
        try:
            started = repr(float(psutil.Process(os.getpid()).create_time()))
        except Exception:  # noqa: BLE001
            started = ""
    env[OWNER_START_ENV] = started
    return env


def _owner_is_alive(pid: int, started: float | None) -> bool:
    """只有能证明旧父进程已死才返回 False；无法判断时保守当作还活着。"""
    if psutil is None or pid <= 0:
        return True
    try:
        proc = psutil.Process(pid)
        if not proc.is_running():
            return False
        if started is None:
            # 没有启动时间就无法排除 PID 复用，不杀。
            return True
        return abs(float(proc.create_time()) - started) < 0.05
    except psutil.NoSuchProcess:
        return False
    except Exception:  # noqa: BLE001 - 无权限/信息不明时宁可不杀
        return True


def _is_our_python(name: str, cmdline: list[str]) -> bool:
    return (str(name or "").lower() in ("python.exe", "pythonw.exe")
            and bool(cmdline))


def kill_stale_owned(role: str, keyword: str, *, include_owner: bool = False) -> int:
    """只杀角色、脚本、归属都能核验的残留子进程。

    默认只杀父进程已退出的旧实例遗留；退出流程可显式 include_owner=True，
    清理由当前进程启动且没能正常停下的自家子进程。
    """
    if psutil is None:
        return 0
    me = os.getpid()
    try:
        procs = list(psutil.process_iter(["pid", "name", "cmdline"]))
    except Exception:  # noqa: BLE001
        return 0
    killed = 0
    for proc in procs:
        try:
            info = proc.info or {}
            pid = int(info.get("pid") or 0)
            if not pid or pid == me or not _is_our_python(info.get("name"), info.get("cmdline") or []):
                continue
            if keyword not in " ".join(info.get("cmdline") or []):
                continue
            env = proc.environ()
            if env.get(CHILD_ROLE_ENV) != role:
                continue
            owner_pid = int(env.get(OWNER_PID_ENV) or 0)
            if owner_pid <= 0:
                continue
            if owner_pid == me:
                if not include_owner:
                    continue
                proc.kill()
                killed += 1
                continue
            raw_started = str(env.get(OWNER_START_ENV) or "").strip()
            try:
                started: float | None = float(raw_started) if raw_started else None
            except ValueError:
                started = None
            if _owner_is_alive(owner_pid, started):
                continue
            proc.kill()
            killed += 1
        except Exception:  # noqa: BLE001 - 进程消失/无权限都跳过
            continue
    return killed


def cleanup_stale_children(*, include_owner: bool = False) -> dict[str, int]:
    """默认清旧实例遗留；退出流程可显式一并清理自家仍存活的同角色子进程。"""
    return {
        role: kill_stale_owned(role, keyword, include_owner=include_owner)
        for role, keyword in CHILD_ROLES.items()
    }
