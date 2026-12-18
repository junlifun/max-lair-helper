# -*- coding: utf-8 -*-
"""采集卡抓帧（主进程侧）。

设备在 core/capworker.py 的独立进程里打开，写入共享内存；这里只读最新帧。
这样主进程不会被 MSMF 的“只能主线程打开”规则卡住，采集卡掉线也能自己重开。
"""
from __future__ import annotations

import base64
import os
import subprocess
import sys
import threading
import time
from multiprocessing import shared_memory
from pathlib import Path

from . import paths
from .proc import child_owner_env, kill_stale_owned

import cv2
import numpy as np

HEADER = 64
ROOT = Path(__file__).resolve().parent.parent


class Capture:
    def __init__(self, index: int = 0, width: int = 1920, height: int = 1080,
                 fps: float = 12.0, save_dir: str | Path = "captures",
                 backend: str = "auto", source: str = "device", window: str = "OBS",
                 device_name: str = "HCL-UC300L"):
        src = str(source).lower()
        self.source = src if src in ("window", "av") else "device"
        self.window = str(window or "OBS")
        self.device_name = str(device_name or "HCL-UC300L")
        self.index = int(index)
        self.width = int(width)
        self.height = int(height)
        self.fps = float(fps)
        self.backend_pref = str(backend or "auto")
        self.save_dir = Path(save_dir)

        self._shm: shared_memory.SharedMemory | None = None
        self._proc: subprocess.Popen | None = None
        self._head = None
        self._u32 = None
        self._f64 = None
        self._view = None

        self._frame: np.ndarray | None = None
        self._stamp = 0.0
        self._last_seq = -1
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        self.backend = ""
        self.error = ""
        self.nosignal = False      # 画面是 OBS 的「无信号」占位图
        self.dark_frames = 0       # 连续黑帧数（过场黑屏不算掉线，要连续黑一会儿才算）
        self._nosig_tpl = self._load_nosig_template()
        self.frames = 0
        self._last_demand = 0.0     # 最近一次有人要画面（引擎/预览）

    def configure(self, index=None, width=None, height=None, fps=None,
                  backend=None, source=None, window=None, device_name=None) -> None:
        """保存设置后在「重连采集」时套用，不用重启整个程序。"""
        if index is not None:
            self.index = int(index)
        if width is not None:
            self.width = int(width)
        if height is not None:
            self.height = int(height)
        if fps is not None:
            self.fps = float(fps)
        if backend is not None:
            self.backend_pref = str(backend or "auto")
        if source is not None:
            src = str(source).lower()
            self.source = src if src in ("window", "av") else "device"
        if window is not None:
            self.window = str(window or "OBS")
        if device_name is not None:
            self.device_name = str(device_name or "HCL-UC300L")

    # ---------- 生命周期 ----------
    def start(self) -> bool:
        if self.running:
            return True
        self._stop.clear()
        if not self._prepare_shm():
            return False
        self._spawn_worker()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="capture-read")
        self._thread.start()
        # MSMF 打开要 20 秒上下（DSHOW 只要 2 秒），所以等 35 秒再判失败
        deadline = time.time() + 35.0
        while time.time() < deadline and self._frame is None:
            time.sleep(0.1)
        if self._frame is None:
            self.error = "采集进程已启动，但 35 秒内没有画面（检查 NS 是否输出、HDMI 是否插好）"
        return self._frame is not None

    def _prepare_shm(self) -> bool:
        size = HEADER + self.width * self.height * 3
        self._close_shm()
        for attempt in range(5):
            try:
                self._shm = shared_memory.SharedMemory(name=f"gda_cap_{self.index}",
                                                       create=True, size=size)
                break
            except FileExistsError:
                try:
                    old = shared_memory.SharedMemory(name=f"gda_cap_{self.index}")
                    old.close()
                    old.unlink()
                except (FileNotFoundError, OSError):
                    # 上一轮的采集子进程还占着，第二次失败就把它清掉
                    if attempt == 2:
                        self._kill_stale_worker()
                time.sleep(0.3)
            except OSError as exc:
                self.error = f"共享内存创建失败：{exc}"
                return False
        if self._shm is None:
            self.error = "共享内存创建失败"
            return False
        self._head = np.ndarray((HEADER,), dtype=np.uint8, buffer=self._shm.buf[:HEADER])
        self._u32 = self._head[:16].view(np.uint32)
        self._f64 = self._head[16:24].view(np.float64)
        self._view = np.ndarray(
            (self.height, self.width, 3), dtype=np.uint8,
            buffer=self._shm.buf[HEADER:HEADER + self.width * self.height * 3],
        )
        self._u32[1], self._u32[2], self._u32[3] = self.width, self.height, 0
        self._u32[0] = 0
        self._last_seq = -1
        return True

    def _kill_stale_worker(self) -> None:
        """只清自家残留或已退出旧实例的采集 worker；不碰另一个活着的实例。"""
        kill_stale_owned("capture", "capworker.py", include_owner=True)

    def _spawn_worker(self) -> None:
        script = ROOT / "core" / "capworker.py"
        cmd = [
            sys.executable, "-u", str(script),
            "--shm", f"gda_cap_{self.index}",
            "--index", str(self.index),
            "--width", str(self.width),
            "--height", str(self.height),
            "--fps", str(self.fps),
            "--backend", self.backend_pref,
            "--parent", str(os.getpid()),
        ]
        if self.source == "window":
            cmd += ["--window", self.window]
        elif self.source == "av":
            cmd += ["--av", self.device_name]
        try:
            log_dir = paths.logs_dir()
            log_dir.mkdir(parents=True, exist_ok=True)
            self._log_file = open(log_dir / "capworker.log", "ab", buffering=0)
            self._proc = subprocess.Popen(
                cmd, stdout=self._log_file, stderr=subprocess.STDOUT,
                env=child_owner_env("capture"),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            self.error = f"采集进程起不来：{exc}"
            print(f"[cap] 采集进程起不来：{exc}", flush=True)

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        self._close_shm()

    def _close_shm(self) -> None:
        shm, self._shm = self._shm, None
        if shm is not None:
            try:
                shm.close()
                shm.unlink()
            except (OSError, FileNotFoundError):
                pass

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # ---------- 读帧 ----------
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                seq = int(self._u32[0]) if self._u32 is not None else 0
                state = int(self._u32[3]) if self._u32 is not None else 0
                if seq != self._last_seq and seq % 2 == 0 and state == 1:
                    now = time.time()
                    # 没人要画面时（引擎空闲、预览关闭）不用每帧都拷贝 6MB：
                    # 每 6 帧才拷一次，但时间戳照更新，看门狗不会误判掉线。
                    demand = (now - self._last_demand) < 3.0
                    if not demand and ((seq // 2) % 6) != 0:
                        self._last_seq = seq
                        self._stamp = now
                        self.frames += 1
                        time.sleep(1.0 / max(2.0, self.fps * 2))
                        continue
                    frame = self._view.copy()
                    # 不同主机/采集分辨率（NS2 可能是 1440p/4K）统一缩到 1920x1080：
                    # 所有 OCR 区域和模板都是按 1080p 定的，缩完就不用改任何 ROI。
                    if frame.shape[0] != 1080 or frame.shape[1] != 1920:
                        try:
                            import cv2
                            frame = cv2.resize(frame, (1920, 1080), interpolation=cv2.INTER_AREA)
                        except Exception:  # noqa: BLE001
                            pass
                    self._last_seq = seq
                    placeholder = self._nosignal_score(frame) >= 0.75
                    self.nosignal = placeholder
                    # 过场黑屏是正常的（几帧到一两秒），不能一黑就判"没信号"
                    self.dark_frames = self.dark_frames + 1 if float(frame[::8, ::8].mean()) < 4.0 else 0
                    with self._lock:
                        self._frame = frame
                        # 时间戳照常更新（占位图也"有新帧"，否则看门狗会一直以为卡住去重连）；
                        # 「占位图不能给引擎用」交给 fresh_frame 判断
                        self._stamp = time.time()
                        self.frames += 1
                    self.error = ""
                elif state == 2:
                    self.error = "采集进程读帧失败，正在自动重开"
            except (ValueError, TypeError, AttributeError) as exc:
                self.error = f"共享内存读取异常：{exc}"
            time.sleep(1.0 / max(2.0, self.fps * 2))

    def frame(self) -> np.ndarray | None:
        self._last_demand = time.time()
        with self._lock:
            return None if self._frame is None else self._frame.copy()

    def fresh_frame(self, max_age: float = 1.0) -> np.ndarray | None:
        self._last_demand = time.time()
        with self._lock:
            if self._frame is None or self.nosignal or time.time() - self._stamp > max_age:
                return None
            return self._frame.copy()

    def stale(self) -> float:
        """距上一帧多少秒。画面卡死（子进程 read 阻塞）时用它判断。"""
        with self._lock:
            if self._stamp <= 0:
                return 999.0
            return time.time() - self._stamp

    def has_signal(self, threshold: float = 4.0) -> bool:
        frame = self.frame()
        if frame is None or self.nosignal:
            return False
        if self.dark_frames >= 40:        # 约 2 秒全黑，才当成真的没信号
            return False
        return float(frame.mean()) >= threshold or self.dark_frames < 40

    def save(self, prefix: str = "frame") -> str:
        frame = self.frame()
        if frame is None:
            return ""
        self.save_dir.mkdir(parents=True, exist_ok=True)
        path = self.save_dir / f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}.png"
        ok, buf = cv2.imencode(".png", frame)
        if ok:
            # 中文路径下 cv2.imwrite 会失败，改用 tofile
            buf.tofile(str(path))
        return str(path) if ok else ""

    def jpeg(self, width: int = 1100, quality: int = 72) -> str:
        frame = self.frame()
        if frame is None:
            return ""
        h, w = frame.shape[:2]
        if w > width:
            frame = cv2.resize(frame, (width, int(h * width / w)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
        if not ok:
            return ""
        return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")

    def status(self) -> dict:
        return {
            "running": self.running,
            "worker": bool(self._proc and self._proc.poll() is None),
            "backend": self.backend or self._backend_hint() or "",
            "source": self.source,
            "window": self.window if self.source == "window" else "",
            "device_name": self.device_name,
            "error": self.error,
            "signal": self.has_signal(),
            "nosignal": bool(self.nosignal),
            "frames": self.frames,
            "size": [self.width, self.height],
            "index": self.index,
            "fps": self.fps,
            # 最近一帧的平均亮度：全 0 = 采集卡在出帧但 HDMI 没信号（黑帧），
            # 比"有没有帧"更能说明问题，界面诊断面板直接显示它
            "luma": self.luma(),
            "stale": round(self.stale(), 1),
        }

    @staticmethod
    def _load_nosig_template():
        """OBS 的「无信号」占位图模板（labels/obs_nosignal.png），没有就返回 None。"""
        try:
            import cv2
            raw = (paths.labels_dir() / "obs_nosignal.png").read_bytes()
            return cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
        except Exception:  # noqa: BLE001
            return None

    def _nosignal_score(self, frame) -> float:
        """和「无信号」模板的相似度。固定位置裁一块比，很快（约 1ms）。"""
        tpl = self._nosig_tpl
        if tpl is None or frame is None:
            return 0.0
        try:
            import cv2
            h, w = frame.shape[:2]
            sx, sy = w / 1920.0, h / 1080.0
            x0, y0 = int(660 * sx), int(170 * sy)
            x1, y1 = int(1080 * sx), int(590 * sy)
            crop = frame[y0:y1, x0:x1]
            if crop.size == 0:
                return 0.0
            t = cv2.resize(tpl, (crop.shape[1], crop.shape[0])) if tpl.shape[:2] != crop.shape[:2] else tpl
            return float(cv2.matchTemplate(crop, t, cv2.TM_CCOEFF_NORMED).max())
        except Exception:  # noqa: BLE001
            return 0.0

    def _backend_hint(self) -> str:
        """子进程把最后成功出画面的后端写在 logs/cap_backend.txt（DSHOW / MSMF）。"""
        try:
            return (paths.logs_dir() / "cap_backend.txt").read_text(encoding="utf-8").strip().upper()
        except OSError:
            return ""

    def luma(self) -> float:
        frame = self.frame()
        return 0.0 if frame is None else round(float(frame.mean()), 1)

