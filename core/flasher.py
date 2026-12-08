# -*- coding: utf-8 -*-
"""ESP32 固件烧录（用 esptool，系统 Python 里已经装了）。

只做三件事：找串口 → 认芯片 → 把合并镜像写到 0x0。
烧录期间板子的蓝牙/串口会被独占，所以调用方要先停掉手柄服务。
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

try:
    from serial.tools import list_ports
except Exception:  # noqa: BLE001
    list_ports = None

# 常见 ESP32 下载口的 USB VID
ESP_VIDS = {0x303A, 0x10C4, 0x1A86, 0x0403, 0x2E8A}
ESP_WORDS = ("usb 串行", "usb-serial", "usb jtag", "jtag", "cp210", "ch340", "ch910", "ft232", "serial")


def list_ports_info() -> list[dict]:
    """列出串口，并标出哪些像 ESP32。"""
    out: list[dict] = []
    if list_ports is None:
        return out
    for p in list_ports.comports():
        desc = f"{p.description or ''} {p.manufacturer or ''}".strip()
        vid = getattr(p, "vid", None)
        likely = (vid in ESP_VIDS) or any(w in desc.lower() for w in ESP_WORDS)
        out.append({"port": p.device, "desc": desc or p.device,
                    "vid": f"{vid:04x}" if isinstance(vid, int) else "",
                    "esp": bool(likely)})
    return out


def esp_ports() -> list[str]:
    return [p["port"] for p in list_ports_info() if p["esp"]]


def _run(args: list[str], timeout: float, on_line=None) -> tuple[int, str]:
    """跑 esptool，逐行回调。返回 (returncode, 全部输出)。"""
    buf: list[str] = []
    try:
        proc = subprocess.Popen(
            [sys.executable, "-u", "-m", "esptool", *args],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        return 1, f"起不来 esptool：{exc}"
    t0 = time.time()
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            buf.append(line)
            if on_line:
                on_line(line)
        if time.time() - t0 > timeout:
            proc.kill()
            buf.append("（超时，已终止）")
            break
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    return proc.returncode or 0, "\n".join(buf)


def chip_info(port: str, on_line=None) -> dict:
    """认芯片。esptool v5 用 chip-id，v4 用 chip_id。"""
    code, text = _run(["--port", port, "chip-id"], 25, on_line)
    if code != 0 or "chip" not in text.lower():
        code, text = _run(["--port", port, "chip_id"], 25, on_line)
    chip = ""
    for line in text.splitlines():
        low = line.lower()
        if "chip type:" in low:
            chip = line.split(":", 1)[1].strip()
            break
        if "detecting chip type" in low and "esp32" in low:
            chip = line.split("...", 1)[1].strip()
        if "chip is" in low and not chip:
            chip = line.split("is", 1)[1].strip()
    # "ESP32-S3 (QFN56) (revision v0.2)" → 取前面那段
    if "(" in chip:
        chip = chip.split("(", 1)[0].strip()
    return {"ok": code == 0 and bool(chip), "chip": chip, "output": text}


def flash_image(port: str, image: str | Path, on_line=None, baud: int = 921600) -> dict:
    """把合并镜像写到 0x0。返回 {ok, output, error}。"""
    img = Path(image)
    if not img.is_file():
        return {"ok": False, "error": f"镜像不存在：{img}", "output": ""}
    base = ["--chip", "esp32s3", "--port", port, "--baud", str(baud),
            "--before", "default_reset", "--after", "hard_reset"]
    # esptool v5 是 write-flash，v4 是 write_flash
    args = base + ["write-flash", "--flash-mode", "keep", "0x0", str(img)]
    code, text = _run(args, 240, on_line)
    if code != 0 and ("invalid choice" in text.lower() or "unknown" in text.lower()):
        code, text = _run(base + ["write_flash", "--flash_mode", "keep", "0x0", str(img)],
                          240, on_line)
    ok = code == 0 and ("Hash of data verified" in text or "Hard resetting" in text)
    error = ""
    if not ok:
        low = text.lower()
        if "failed to connect" in low or "no serial data" in low:
            error = "连不上下载模式：按住板子上的 BOOT 键，再点一下 RST（或重新插 USB），然后重试"
        elif "permission" in low or "拒绝访问" in text or "access is denied" in low:
            error = "串口被占用：先停掉手柄服务（工具里「停止服务」），再重试"
        else:
            error = f"esptool 返回码 {code}，看下面的输出"
    return {"ok": bool(ok), "error": error, "output": text}
