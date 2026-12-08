# -*- coding: utf-8 -*-
"""采集卡子进程。

本机（OpenCV 4.11 + MSMF）在子线程里 VideoCapture 会卡死在打开阶段，
所以把设备独占放在独立进程里：主线程打开 → 循环读 → 写入共享内存，主程序只读。

共享内存布局（前 64 字节头 + BGR 画面）：
    0..3   u32 seq    奇数为正在写，偶数为可读
    4..7   u32 width
    8..11  u32 height
    12..15 u32 state  0 未就绪 / 1 有画面 / 2 读失败
    16..23 f64 时间戳
"""
from __future__ import annotations

import argparse
import ctypes
import os
import sys
import time
from multiprocessing import shared_memory
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
try:
    from core import paths as _paths
except Exception:  # noqa: BLE001
    _paths = None

import cv2

# 采集子进程只是读帧/缩放，单线程即可，避免 OpenCV 线程池空转
cv2.setNumThreads(1)
import numpy as np

HEADER = 64
# DSHOW 排前面：采集卡（UVC）在 DSHOW 下最稳，且打开只要 0.5 秒；
# MSMF 打开要 15 秒，而且设备被别的程序占着时会「打开成功但一帧都不出」。
BACKENDS = (("DSHOW", cv2.CAP_DSHOW), ("MSMF", cv2.CAP_MSMF))
ALL_BACKENDS = {name: api for name, api in BACKENDS}
STILL_ACTIVE = 259


def parent_alive(pid: int) -> bool:
    """父进程是否还活着（父进程被强杀时本进程要自己退出，避免占着共享内存）。"""
    if pid <= 0:
        return True
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        k32.CloseHandle(handle)


def _probe_std(cap, n: int = 6, gap: float = 0.12) -> tuple[float, float]:
    """读几帧，返回 (最大平均亮度, 该帧的标准差)。

    只看亮度会把「很暗但正常的场景」当成没信号（NS 的夜晚/对话画面平均亮度只有 5 左右）。
    标准差能区分：真没信号的纯黑 std≈0，暗场景 std 有 10+。
    """
    best_m, best_s = 0.0, 0.0
    for _ in range(n):
        try:
            ok, frame = cap.read()
        except Exception:  # noqa: BLE001
            ok, frame = False, None
        if ok and frame is not None:
            m = float(frame.mean())
            if m > best_m:
                best_m, best_s = m, float(frame.std())
        time.sleep(gap)
    return best_m, best_s


def _probe_mean(cap, n: int = 6, gap: float = 0.12) -> float:
    """读几帧，返回最大平均亮度。用来判断这个格式到底是"有画面"还是"纯黑"。

    HCL-UC300L 实测：同一时刻 DSHOW 全黑、MSMF 亮度 181。只看能不能 read 分不出来。
    """
    best = 0.0
    for _ in range(n):
        try:
            ok, frame = cap.read()
        except Exception:  # noqa: BLE001
            ok, frame = False, None
        if ok and frame is not None:
            best = max(best, float(frame.mean()))
        time.sleep(gap)
    return best


def _configure(cap, width: int, height: int, fourcc: str | None) -> None:
    """设分辨率/格式。DSHOW 里改 FOURCC 会把分辨率重置，所以最后再设一次分辨率。"""
    if not width or not height:
        return
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    if fourcc:
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    cap.set(cv2.CAP_PROP_FPS, 30)


def _hint_path() -> Path:
    if _paths is not None:
        return _paths.logs_dir() / "cap_backend.txt"
    return Path(__file__).resolve().parent.parent / "data" / "logs" / "cap_backend.txt"


def _read_hint() -> str:
    try:
        return _hint_path().read_text(encoding="utf-8").strip().upper()
    except OSError:
        return ""


def _write_hint(name: str) -> None:
    try:
        p = _hint_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(name, encoding="utf-8")
    except OSError:
        pass


def _candidates(name: str, width: int, height: int):
    """每种后端要试的 (FOURCC, 宽, 高)。0,0 表示不设分辨率、用设备原生格式。"""
    if name == "DSHOW":
        return [("MJPG", width, height), (None, width, height), (None, 0, 0)]
    return [(None, width, height), (None, 0, 0)]


def open_capture(index: int, width: int, height: int, log=print, prefer: str = "auto"):
    """挑一个真能出画面的后端+格式，返回 (cap, 后端名)。

    顺序：上次成功的后端优先 → 另一个后端；每种后端把格式挨个试一遍，
    读几帧看亮度，谁亮用谁。全黑时留最后一个句柄，交给上层等 NS 输出。
    """
    order = list(BACKENDS)
    hint = ""
    if prefer and prefer != "auto" and prefer.upper() in ALL_BACKENDS:
        hint = prefer.upper()
    else:
        h = _read_hint()
        if h in ALL_BACKENDS:
            hint = h
    if hint:
        order = [x for x in order if x[0] == hint] + [x for x in order if x[0] != hint]

    fallback = None
    for name, api in order:
        for fourcc, w, h in _candidates(name, width, height):
            t0 = time.time()
            try:
                cap = cv2.VideoCapture(index, api)
            except Exception as exc:  # noqa: BLE001
                log(f"[cap] {name} 异常 {exc}")
                continue
            if cap is None or not cap.isOpened():
                if cap is not None:
                    cap.release()
                log(f"[cap] {name} 打不开设备 {index}（被其他程序占用，或该序号没有设备）")
                break
            _configure(cap, w, h, fourcc)
            aw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            ah = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            mean, std = _probe_std(cap)
            tag = f"{name} {fourcc or '默认'} {aw}x{ah}"
            if mean >= 4.0 or std >= 8.0:
                log(f"[cap] {tag} 有画面（亮度 {mean:.0f} 起伏 {std:.0f}，{time.time() - t0:.1f}s）")
                _write_hint(name)
                if fallback is not None and fallback is not cap:
                    try:
                        fallback.release()
                    except Exception:  # noqa: BLE001
                        pass
                return cap, name
            log(f"[cap] {tag} 纯黑（亮度 {mean:.1f}），换下一个")
            if fallback is not None:
                try:
                    fallback.release()
                except Exception:  # noqa: BLE001
                    pass
            fallback = cap
    if fallback is not None:
        log("[cap] 所有后端/格式都没画面，先留着最后一个，等 NS 输出")
        return fallback, ""
    return None, ""


def open_av(device: str, width: int, height: int):
    """PyAV（FFmpeg dshow）抓采集卡：OpenCV 不稳时的第三条路。"""
    try:
        from avcap import AvCapture
    except Exception as exc:  # noqa: BLE001
        print(f"[cap] PyAV 不可用：{exc}", flush=True)
        return None, ""
    try:
        return AvCapture(device, width, height), "PYAV"
    except Exception as exc:  # noqa: BLE001
        print(f"[cap] PyAV 打不开「{device}」：{exc}", flush=True)
        return None, ""


def open_window(title_part: str, width: int, height: int):
    """窗口采集：用 OBS 的投影窗口当信号源（采集卡在 OpenCV 下打不开时的兜底）。"""
    try:
        from wincap import WindowCapture
    except Exception as exc:  # noqa: BLE001
        print(f"[cap] 窗口采集不可用：{exc}", flush=True)
        return None, ""
    wc = WindowCapture(title_part, width, height)
    if not wc.isOpened():
        print(f"[cap] 找不到标题包含「{title_part}」的窗口（别最小化）", flush=True)
        return None, ""
    return wc, "WINDOW"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shm", required=True)
    ap.add_argument("--index", type=int, default=0)
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--fps", type=float, default=12.0)
    ap.add_argument("--backend", default="auto", help="auto / dshow / msmf")
    ap.add_argument("--window", default="", help="抓窗口：标题包含这段文字（为空则用采集卡）")
    ap.add_argument("--av", default="", help="用 PyAV 抓指定设备名（DirectShow 名字）")
    ap.add_argument("--parent", type=int, default=0)
    args = ap.parse_args()
    parent = args.parent or os.getppid()

    shm = None
    for _ in range(40):
        try:
            shm = shared_memory.SharedMemory(name=args.shm)
            break
        except FileNotFoundError:
            time.sleep(0.25)
    if shm is None:
        print("[cap] 共享内存不存在，退出", flush=True)
        return 2

    head = np.ndarray((HEADER,), dtype=np.uint8, buffer=shm.buf[:HEADER])
    u32 = head[:16].view(np.uint32)
    f64 = head[16:24].view(np.float64)
    u32[1], u32[2], u32[3] = args.width, args.height, 0
    frame_view = np.ndarray((args.height, args.width, 3), dtype=np.uint8,
                            buffer=shm.buf[HEADER:HEADER + args.width * args.height * 3])

    if args.window:
        print(f"[cap] 采集源：窗口（标题包含「{args.window}」）", flush=True)
    interval = 1.0 / max(1.0, args.fps)
    while True:
        if not parent_alive(parent):
            print("[cap] 主程序已退出，本进程一并退出", flush=True)
            return 0
        if args.av:
            cap, backend = open_av(args.av, args.width, args.height)
        elif args.window:
            cap, backend = open_window(args.window, args.width, args.height)
        else:
            cap, backend = open_capture(args.index, args.width, args.height, prefer=args.backend)
        if cap is None:
            if args.av:
                print(f"[cap] PyAV 打不开「{args.av}」，2 秒后重试", flush=True)
            elif args.window:
                print(f"[cap] 窗口「{args.window}」还没出现，2 秒后重试", flush=True)
            else:
                print(f"[cap] 打不开采集卡 {args.index}，2 秒后重试。"
                      f"若 OBS / PotPlayer 正在预览同一张采集卡，先把它们关掉或停掉预览。", flush=True)
            time.sleep(2.0)
            continue
        fails = 0
        blacks = 0
        try:
            while True:
                if not parent_alive(parent):
                    print("[cap] 主程序已退出，本进程一并退出", flush=True)
                    return 0
                ok, frame = cap.read()
                if not ok or frame is None:
                    # NS 息屏/切换分辨率时读不到帧是常态，保持设备打开继续等。
                    # 重开设备要 16 秒左右，所以只在长时间（约 60 秒）无画面时才重开，
                    # 否则画面一恢复反而更慢。
                    fails += 1
                    u32[3] = 0
                    if fails == 1:
                        print("[cap] 暂时没有画面，继续等待", flush=True)
                    elif fails == 18:
                        print(f"[cap] 设备已打开（{backend}）但 9 秒内一帧都没有。"
                              f"两种可能：① 采集卡被别的程序独占（OBS 预览最常见）；"
                              f"② NS 没输出画面。先把 OBS 的预览停掉再看。", flush=True)
                    if fails >= 120:
                        print("[cap] 连续 60 秒没有画面，重开设备", flush=True)
                        break
                    time.sleep(0.5)
                    continue
                fails = 0
                _m = float(frame.mean())
                if _m < 2.0 and float(frame.std()) < 6.0:   # 纯黑且没有起伏，才算没信号
                    blacks += 1
                    if blacks >= 360:      # 约 30 秒纯黑：换后端/格式重开
                        print("[cap] 连续 30 秒纯黑，重开设备换后端试试", flush=True)
                        break
                else:
                    blacks = 0
                if frame.shape[1] != args.width or frame.shape[0] != args.height:
                    frame = cv2.resize(frame, (args.width, args.height), interpolation=cv2.INTER_AREA)
                seq = int(u32[0])
                u32[0] = seq + 1          # 奇数：正在写
                np.copyto(frame_view, frame)
                f64[0] = time.time()
                u32[3] = 1
                u32[0] = seq + 2          # 偶数：写完
                time.sleep(interval)
        except Exception as exc:  # noqa: BLE001
            print(f"[cap] 读帧异常 {exc}", flush=True)
        finally:
            try:
                cap.release()
            except Exception:  # noqa: BLE001
                pass
        time.sleep(0.5)


if __name__ == "__main__":
    raise SystemExit(main())

