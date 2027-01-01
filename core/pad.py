# -*- coding: utf-8 -*-
"""手柄服务的实时输入客户端（不用宏）。

pokeldn 的控制器分两条路：
  - 宏：把编好的指令灌进板子，板子按自己的时钟播放，电脑这边中途插不进按键；
  - 实时手柄：电脑每次把「此刻该按什么」发给板子，板子转成 Pro Controller 报告给 NS。
本项目九阶段状态机每步都要先看图再决定，只能走实时手柄这条路。

服务在 127.0.0.1:47800 上接受一行一个 JSON 请求，这里只用到：
    status / connect / send / tap
输入报告 8 字节：buttons u16(LE) + hat u8 + LX LY RX RY + vendor u8。
两块板分工：这块是手柄板（servise 的 --serial 指定），开房板是另一块，见 core/launcher.py。
"""
from __future__ import annotations

import json
import socket
import struct
import threading
import time

BUTTON_BITS = {
    "Y": 0x0001, "B": 0x0002, "A": 0x0004, "X": 0x0008,
    "L": 0x0010, "R": 0x0020, "ZL": 0x0040, "ZR": 0x0080,
    "MINUS": 0x0100, "PLUS": 0x0200, "LSTICK": 0x0400, "RSTICK": 0x0800,
    "HOME": 0x1000, "CAPTURE": 0x2000,
}
HAT_VALUES = {
    "UP": 0, "UPRIGHT": 1, "RIGHT": 2, "DOWNRIGHT": 3, "DOWN": 4,
    "DOWNLEFT": 5, "LEFT": 6, "UPLEFT": 7, "CENTER": 8,
}
NEUTRAL_REPORT = struct.pack("<HBBBBBB", 0, 8, 128, 128, 128, 128, 0)


def build_report(buttons="", left=(0.0, 0.0), right=(0.0, 0.0)) -> str:
    """按键名（可含方向名）转 8 字节报告 hex。摇杆取值 -1~1，上/右为正。"""
    names = [buttons] if isinstance(buttons, str) else list(buttons)
    mask, hat = 0, 8
    for raw in names:
        name = str(raw).strip().upper()
        if not name:
            continue
        if name in BUTTON_BITS:
            mask |= BUTTON_BITS[name]
        elif name in HAT_VALUES:
            hat = HAT_VALUES[name]
        else:
            raise ValueError(f"未知按键: {raw}")

    def axis(v: float) -> int:
        return max(0, min(255, int(round(128 + float(v) * 127))))

    lx, ly = left
    rx, ry = right
    return struct.pack("<HBBBBBB", mask, hat, axis(lx), axis(-ly), axis(rx), axis(-ry), 0).hex()


class PadClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 47800, timeout: float = 5.0):
        self.host = host
        self.port = int(port)
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._fp = None
        self._lock = threading.RLock()
        self.last_error = ""
        self.last_status: dict = {}
        self.recovery_count = 0

    # ---------- 连接 ----------
    @property
    def connected(self) -> bool:
        return self._sock is not None

    def connect(self) -> bool:
        with self._lock:
            if self._sock is not None:
                return True
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
                sock.settimeout(max(20.0, self.timeout))
                self._sock = sock
                self._fp = sock.makefile("rwb")
                self.last_error = ""
                return True
            except OSError as exc:
                self.last_error = f"手柄服务未就绪（{self.host}:{self.port}）：{exc}"
                self.close()
                return False

    def close(self) -> None:
        # 断开前先松开所有键，否则板子会保持最后那个按键的状态。
        # 这里必须直接写 socket——走 send() 会在断线时触发重连，等于边关边开。
        if self._fp is not None:
            try:
                payload = json.dumps({"op": "send", "report": NEUTRAL_REPORT.hex()}).encode("utf-8") + b"\n"
                self._fp.write(payload)
                self._fp.flush()
            except Exception:  # noqa: BLE001 - 已经断了就没什么可松的
                pass
        with self._lock:
            for obj in (self._fp, self._sock):
                try:
                    obj.close() if obj is not None else None
                except OSError:
                    pass
            self._fp = None
            self._sock = None

    # ---------- 协议 ----------
    def call(self, op: str, timeout: float | None = None, **fields) -> dict:
        """发一条命令；服务连接重置，或BLE服务回复“disconnected”时自动恢复并重试一次。

        BLE单次写失败时服务会丢掉旧链路并回复 ok:false/disconnected。旧实现只对TCP层
        ConnectionError重试，板子瞬断一次就让整个状态机异常停机。这里只重试明确的链路
        错误（写入没有成功）；超时、宏错误、参数错误等仍立即原样抛出。
        """
        last: Exception | None = None
        for attempt in range(2):
            if attempt:
                time.sleep(0.6 if isinstance(last, ConnectionError) else 0.8)
            try:
                reply = self._call_once(op, timeout=timeout, **fields)
                if attempt:
                    self.recovery_count += 1
                return reply
            except ConnectionError as exc:
                last = exc
                self.close()
            except RuntimeError as exc:
                if not self._transient_board_error(exc):
                    raise
                last = exc
                self.last_error = str(exc)
                # 服务进程还活着，只是内部BLE对象已drop；保持本机TCP连接，下一次请求由服务重新找板子。
        if isinstance(last, ConnectionError):
            raise last
        raise RuntimeError(f"手柄蓝牙连接断开，自动重连失败：{last}") from last

    @staticmethod
    def _transient_board_error(exc: Exception) -> bool:
        """仅把明确的BLE链路丢失视为可重试；按键超时等可能有副作用的错误绝不重发。"""
        text = str(exc or "").strip().lower()
        return text in {"disconnected", "not connected"} or text.startswith("no pokeldn-pad found")

    def _call_once(self, op: str, timeout: float | None = None, **fields) -> dict:
        with self._lock:
            if not self.connect():
                raise ConnectionError(self.last_error)
            if self._sock is None or self._fp is None:
                raise ConnectionError("手柄连接已断开")
            if timeout:
                self._sock.settimeout(timeout)
            payload = json.dumps({"op": op, **fields}, ensure_ascii=False).encode("utf-8") + b"\n"
            try:
                self._fp.write(payload)
                self._fp.flush()
                line = self._fp.readline()
            except OSError as exc:
                self.last_error = f"手柄通信失败：{exc}"
                self.close()
                raise ConnectionError(self.last_error) from exc
            finally:
                if timeout and self._sock is not None:
                    try:
                        self._sock.settimeout(max(20.0, self.timeout))
                    except OSError:
                        pass
            if not line:
                self.close()
                raise ConnectionError("手柄服务断开了连接")
            try:
                reply = json.loads(line)
            except json.JSONDecodeError as exc:
                self.close()
                raise ConnectionError(f"手柄回复无法解析：{line[:80]!r}") from exc
            if not reply.get("ok", True):
                raise RuntimeError(str(reply.get("error") or "手柄命令被拒绝"))
            return reply

    # ---------- 动作 ----------
    def status(self) -> dict:
        reply = self.call("status")
        self.last_status = reply
        return reply

    def send(self, report: str) -> None:
        self.call("send", report=report)

    def tap(self, buttons, ms: int = 90) -> None:
        """按下 → 保持 → 松开。

        松开这一步必须无论如何都发出去：中途 send 抛错（服务重启、板子掉线）
        会导致「一直按着」，角色会自己往前走，比报错严重得多。
        """
        report = build_report(buttons)
        held = max(30, int(ms))
        self.send(report)
        try:
            time.sleep(held / 1000.0)
        finally:
            self._release_neutral()

    def _release_neutral(self) -> None:
        """尽最大努力松开所有键；连接断了先重连再补发一次中性报告。"""
        try:
            self.send(NEUTRAL_REPORT.hex())
        except (ConnectionError, RuntimeError, OSError):
            # 连接已经断了，重连后再补一次松开，避免板子停在按下状态
            self.close()
            try:
                self.send(NEUTRAL_REPORT.hex())
            except Exception:  # noqa: BLE001 - 已经尽力，不能因此打断状态机
                pass

    def hold_combo(self, holds, press, lead_ms: int = 180, hold_ms: int = 450) -> None:
        """先只按住 holds，保持 lead_ms 后叠加 press，再保持 hold_ms 后全部松开。

        21 系列的 Switch 本地模式要求先按住 L+R，再按下左摇杆（LSTICK）。
        分两帧发报告可以严格复现“按住 L+R 的同时按下左摇杆”；无论中途哪次
        send 抛错，finally 都会发送中性报告松开，绝不让键卡住。
        """
        held = [holds] if isinstance(holds, str) else list(holds)
        pressed = [press] if isinstance(press, str) else list(press)
        self.send(build_report(held))
        try:
            time.sleep(max(0, int(lead_ms)) / 1000.0)
            self.send(build_report(held + pressed))
            time.sleep(max(30, int(hold_ms)) / 1000.0)
        finally:
            self._release_neutral()

    def hold(self, buttons, ms: int = 400) -> None:
        self.tap(buttons, ms)

    def press(self, buttons, ms: int = 90, wait: float = 0.0) -> None:
        self.tap(buttons, ms)
        if wait > 0:
            time.sleep(wait)

    # 这里刻意不封装 play/stop（宏）。
    # 手柄工具有「宏」和「实时手柄」两个功能：宏是把编好的指令灌给板子，板子按自己的时钟跑，
    # 跑起来之后电脑这边就插不进按键了。本项目的九阶段状态机每一步都要看屏幕再决定下一步，
    # 全部走实时报告（send + tap），所以宏这条路不用。

    # ---------- 状态 ----------
    def port_open(self) -> bool:
        """只探测服务端口是否在听（0.3s 内），不会惊动板子。"""
        try:
            with socket.create_connection((self.host, self.port), timeout=0.3):
                return True
        except OSError:
            return False

    def safe_status(self) -> dict:
        try:
            return self.status()
        except (ConnectionError, RuntimeError, OSError, ValueError) as exc:
            return {"ok": False, "connected": False, "error": str(exc)}
