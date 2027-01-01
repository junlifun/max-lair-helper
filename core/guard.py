# -*- coding: utf-8 -*-
"""过载 / 卡死保护。

设计原则：
  · 不随随便便停：必须**连续多秒**超阈值才动作，瞬时尖峰不算。
  · 出了问题不能不停：分两级——先暂停（可自动恢复），持续恶化再安全停止。
  · 停止只清按键，不动窗口，人还能看到原因。

阈值（进程树 CPU = 本程序 + 采集子进程）：
  档位        暂停              停止
  严格        CPU≥250% / 内存<1.2G   CPU≥350% / 内存<600M
  标准        CPU≥350% / 内存<900M   CPU≥450% / 内存<400M
  宽松        CPU≥450% / 内存<600M   CPU≥550% / 内存<300M

另外：引擎在跑但 8 分钟没有任何新动作 → 判定卡死，安全停止。
"""
from __future__ import annotations

import threading
import time

try:
    import psutil
except Exception:  # noqa: BLE001
    psutil = None

LEVELS = {
    "strict": {"pause_cpu": 250.0, "stop_cpu": 350.0, "pause_mem": 1200.0, "stop_mem": 600.0},
    "normal": {"pause_cpu": 350.0, "stop_cpu": 450.0, "pause_mem": 900.0, "stop_mem": 400.0},
    "loose": {"pause_cpu": 450.0, "stop_cpu": 550.0, "pause_mem": 600.0, "stop_mem": 300.0},
}


class LoadGuard:
    """后台采样：过载先暂停、持续过载再停止；卡死也停止。"""

    SAMPLE = 10.0          # 采样间隔（秒）
    PAUSE_HOLD = 5         # 连续 5 次（约 50 秒）达阈值才暂停
    STOP_HOLD = 18         # 暂停后继续 3 分钟仍不过 -> 停止
    RECOVER_HOLD = 6       # 负载恢复连续 60 秒才自动继续
    STUCK_SECONDS = 480    # 8 分钟没有新动作 = 卡死

    def __init__(self, engine, log, settings_getter, on_stop=None):
        self.engine = engine
        self._on_stop = on_stop
        self.log = log                  # callable(level, msg)
        self._settings = settings_getter
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._bad = 0
        self._good = 0
        self._paused_by_guard = False
        self._last_step = None
        self._last_step_at = 0.0
        self._last_state = ""

    # ---------- 生命周期 ----------
    def start(self) -> None:
        if psutil is None:
            self.log("warn", "过载保护不可用：缺少 psutil")
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="load-guard")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ---------- 采样 ----------
    @staticmethod
    def _tree_cpu() -> float:
        try:
            me = psutil.Process()
            total = me.cpu_percent(interval=None)
            for ch in me.children(recursive=True):
                try:
                    total += ch.cpu_percent(interval=None)
                except Exception:  # noqa: BLE001
                    pass
            return float(total)
        except Exception:  # noqa: BLE001
            return 0.0

    @staticmethod
    def _avail_mb() -> float:
        try:
            return psutil.virtual_memory().available / (1024 * 1024)
        except Exception:  # noqa: BLE001
            return 99999.0

    def _cfg(self) -> dict:
        try:
            flow = (self._settings() or {}).get("flow") or {}
        except Exception:  # noqa: BLE001
            flow = {}
        return LEVELS.get(str(flow.get("guard_level") or "normal"), LEVELS["normal"])

    # ---------- 主循环 ----------
    def _loop(self) -> None:
        # 第一次调用 cpu_percent 是基准值，先空跑一次
        self._tree_cpu()
        while not self._stop.wait(self.SAMPLE):
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001
                self.log("warn", f"过载保护采样出错：{exc}")

    def _tick(self) -> None:
        if not getattr(self.engine, "running", False):
            self._bad = self._good = 0
            self._paused_by_guard = False
            self._last_step = None
            return
        cfg = self._cfg()
        cpu = self._tree_cpu()
        mem = self._avail_mb()
        step = getattr(self.engine, "step_index", 0)
        state = str(getattr(self.engine, "state", "") or "")
        last_act = float(getattr(self.engine, "_last_activity", 0.0) or 0.0)

        # 卡死：8 分钟没有任何新动作（按键、阶段变化、识图活动都算“有动作”）
        now = time.time()
        capture_waiting = bool(getattr(self.engine, "_capture_waiting", False))
        if capture_waiting:
            # 采集断帧时引擎按用户要求在等待恢复，不是状态机卡死；
            # 每次采样都把基准推进到当前，采集恢复后重新开始计 8 分钟。
            self._last_step = step
            self._last_state = state
            self._last_step_at = now
        elif step != self._last_step or state != self._last_state or last_act > self._last_step_at:
            self._last_step = step
            self._last_state = state
            self._last_step_at = max(now, last_act)
        elif self._last_step_at and now - self._last_step_at > self.STUCK_SECONDS:
            self.log("error", f"卡死保护：{int(self.STUCK_SECONDS / 60)} 分钟没有任何动作 → 安全停止")
            self.engine.last_error = "长时间没有任何动作，已安全停止（可能是画面卡住/手柄没发出去）"
            self.engine._guard_stop = True      # 保护停止：只停，不触发“关游戏恢复”
            self.engine.stop(user=False)
            if self._on_stop:
                try:
                    self._on_stop("卡死")
                except Exception:  # noqa: BLE001
                    pass
            self._last_step_at = now
            return

        over = cpu >= cfg["pause_cpu"] or mem <= cfg["pause_mem"]
        critical = cpu >= cfg["stop_cpu"] or mem <= cfg["stop_mem"]

        if self._paused_by_guard:
            if critical and self._bad >= self.STOP_HOLD:
                self.log("error", f"过载保护：持续过载（CPU {cpu:.0f}% / 可用 {mem:.0f}MB）→ 安全停止")
                self.engine.last_error = "电脑过载，已自动停止（不是脚本出错）"
                self.engine._guard_stop = True
                self.engine.stop(user=False)
                if self._on_stop:
                    try:
                        self._on_stop("过载")
                    except Exception:  # noqa: BLE001
                        pass
                self._paused_by_guard = False
                self._bad = 0
                return
            if not over:
                self._good += 1
                if self._good >= self.RECOVER_HOLD:
                    self.log("info", "过载已缓解 → 自动继续")
                    self.engine.resume()
                    self._paused_by_guard = False
                    self._bad = self._good = 0
            else:
                self._good = 0
                self._bad += 1
            return

        if over:
            self._bad += 1
            self._good = 0
            if self._bad >= self.PAUSE_HOLD:
                self.log("warn", f"过载保护：CPU {cpu:.0f}% / 可用 {mem:.0f}MB → 先暂停，等负载降下来")
                self.engine.pause()
                self._paused_by_guard = True
                self._good = 0
        else:
            self._bad = 0
