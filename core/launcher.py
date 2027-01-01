# -*- coding: utf-8 -*-
"""调用 pokeldn 的 swsh_host.py 开一个指定神兽的 Max Lair 房间。

    python bin/swsh_host.py --lan --lair-legendary 145 --lair-seed 0x1234

主机在神兽下发后 5 秒离场（--lair-leave），房主交给真机，电脑伙伴补位。
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import paths
from . import settings as settings_mod
from .proc import child_owner_env, kill_stale_owned


class HostLauncher:
    def __init__(self, log_cb=None):
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._lines: list[str] = []
        self._lock = threading.RLock()
        self.last_error = ""
        # 只用于把“等待控制台超时后的正常退出（0）”和真正的启动/串口错误区分开；
        # _read() 收尸时写入，下一次 start() 前清空。
        self.last_exit_code: int | None = None
        self.log_cb = log_cb
        self.species = 0
        self.seed = ""
        self.started_at = 0.0
        # 这一趟实际是以哪种方式启动的（设置可能在中途被切换），以及局域网主机的
        # 真实连接阶段。界面据此显示“等待 Switch 广播 / Switch 已接入”，不再把
        # “进程在跑”误写成“已经连上”。
        self.started_lan = False
        self.lan_stage = ""
        self.lan_detail = ""

    # ---------- 状态 ----------
    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _log(self, line: str) -> None:
        with self._lock:
            self._note_lan_line(line)
            self._lines.append(line)
            if len(self._lines) > 800:
                del self._lines[:-400]
        if self.log_cb:
            self.log_cb(line)

    def _note_lan_line(self, line: str) -> None:
        """从 swsh_host.py 的日志里只读提取局域网连接阶段，不改变主机行为。"""
        low = str(line or "").lower()
        if "no console browsed" in low:
            self.lan_stage, self.lan_detail = "no_browse", "没有收到 Switch 的局域网广播"
        elif "[lan]" in low:
            if "waiting for the console's first browse" in low:
                self.lan_stage, self.lan_detail = "waiting_browse", "等待 Switch 的局域网广播"
            elif "a browse from" in low or "browse from" in low or "browse #" in low:
                self.lan_stage, self.lan_detail = "browse_seen", "已收到 Switch 局域网广播"
            elif "keyed by the first browse" in low:
                self.lan_stage, self.lan_detail = "keyed", "正在建立局域网会话"
            elif "left the session" in low:
                self.lan_stage, self.lan_detail = "left", "Switch 已离开房间"
        if "joined the mesh as station" in low or "seated at" in low:
            self.lan_stage, self.lan_detail = "joined", "Switch 已接入房间"
        if "the adventure has started" in low:
            self.lan_stage, self.lan_detail = "started", "冒险已开始"

    def logs(self, count: int = 80) -> list[str]:
        with self._lock:
            return self._lines[-count:]

    @staticmethod
    def startup_error_from_log(text: str) -> str:
        """把子进程“串口被独占”的堆栈翻成用户能处理的提示；其它启动错误不误分类。"""
        raw = str(text or "")
        m = re.search(r"could not open port ['\"]([^'\"]+)['\"]:\s*PermissionError", raw)
        if m:
            port = m.group(1)
            return (f"开房板 {port} 被其他程序独占（Windows 拒绝访问），不是板子没插或驱动坏了。"
                    "请关闭正在占用该串口的程序（另一个助手实例、串口监视器、烧录工具等），"
                    f"或拔插开房板后再试；若仍失败请重启电脑释放被占用的 {port}。")
        m = re.search(r"could not open port ['\"]([^'\"]+)['\"]:", raw)
        if m:
            return f"打不开开房板串口 {m.group(1)}：请检查开房板是否插稳、是否被其它程序占用，必要时拔插后再试。"
        return ""

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "pid": self._proc.pid if self._proc else None,
            "species": self.species,
            "seed": self.seed,
            "error": self.last_error,
            "exit_code": self.last_exit_code,
            "elapsed": round(time.time() - self.started_at, 1) if self.running else 0,
            "process_use_lan": bool(self.started_lan),
            "lan_stage": self.lan_stage,
            "lan_detail": self.lan_detail,
            "lan_broadcast_seen": bool(
                self.running and self.lan_stage in ("browse_seen", "keyed", "joined", "started")),
            "lan_connected": bool(self.running and self.lan_stage in ("joined", "started")),
        }

    # ---------- 环境检查 ----------
    @staticmethod
    def keys_path(host_cfg: dict[str, Any] | None = None) -> Path:
        """密钥文件位置：设置里填了就用它；否则用程序目录下的 keys/prod.keys；最后才是 ~/.switch。"""
        raw = str((host_cfg or {}).get("keys") or "").strip()
        if raw:
            return Path(raw).expanduser()
        local = paths.keys_dir() / "prod.keys"
        home = Path.home() / ".switch" / "prod.keys"
        if local.is_file():
            return local
        if home.is_file():
            return home
        # 两个都没有：指向程序目录，界面会显示「缺失：…\keys\prod.keys」，正好告诉用户放哪
        return local

    def check_runtime(self, settings: dict[str, Any] | None = None) -> dict[str, Any]:
        settings = settings or settings_mod.load()
        repo = settings_mod.repo_path(settings)
        python = settings_mod.python_exe(settings)
        script = repo / "bin" / "swsh_host.py"
        out = {"repo": str(repo), "python": python, "script": script.is_file(), "deps": False, "error": ""}
        host_cfg = settings.get("host") or {}
        kp = self.keys_path(host_cfg)
        out["keys_path"] = str(kp)
        out["keys"] = kp.is_file()
        out["use_lan"] = bool(host_cfg.get("use_lan", True))
        if not script.is_file():
            out["error"] = f"找不到 {script}，请先克隆 pokeldn 仓库"
            return out
        try:
            proc = subprocess.run(
                [python, "-c", "import trio, zstandard, Crypto, serial"],
                cwd=str(repo), capture_output=True, text=True, timeout=25,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out["deps"] = proc.returncode == 0
            if not out["deps"]:
                out["error"] = (proc.stderr or proc.stdout or "").strip()[-400:]
        except (OSError, subprocess.TimeoutExpired) as exc:
            out["error"] = f"解释器不可用: {exc}"
        return out

    # ---------- 板子诊断 ----------
    @staticmethod
    def radio_port(host_cfg: dict[str, Any] | None = None) -> str:
        """设置里的无线板串口，去掉 esp32: 前缀；auto / 留空返回空串。"""
        raw = str((host_cfg or {}).get("radio") or "").strip()
        if raw.lower().startswith("esp32:"):
            raw = raw.split(":", 1)[1].strip()
        if raw.lower() in ("", "auto"):
            return ""
        return raw.upper()

    @staticmethod
    def probe_ports(pad_port: str = "") -> dict[str, Any]:
        """列出串口并标出哪块像 pokeldn 的板子、哪块正被手柄占着。

        ESP32-S3 的 USB VID 是 303A（Espressif），蓝牙串口和主板串口都不是。
        板子被别的程序占着时，串口能列出来但打不开——这一层只看"在不在"，
        不做开关串口的动作，免得把正在跑的采集/开房搅乱。

        两块板分工：一块烧无线固件给开房（esp32:COMx），一块烧手柄固件给手柄服务。
        两块板都是 303A，光看 VID 分不出来，只能靠手柄服务报的 link 认领。
        """
        rows: list[dict[str, Any]] = []
        error = ""
        try:
            from serial.tools import list_ports  # pyserial
        except ImportError:
            return {"ok": False, "error": "缺 pyserial，无法列串口", "ports": [], "boards": []}
        here = str(pad_port or "").strip().upper()
        for item in list_ports.comports():
            hwid = (item.hwid or "").upper()
            desc = item.description or ""
            device = item.device
            is_board = ("303A" in hwid) or ("ESP32" in desc.upper()) or ("CH340" in hwid)
            rows.append({
                "device": device,
                "desc": desc,
                "hwid": item.hwid or "",
                # 303A = Espressif；有些板子会报 1A86(CH340) 之类的串口芯片
                "is_board": is_board,
                # S3 原生 USB Serial/JTAG 是 303a:1001，手柄服务找板时会跳过这个口，
                # 所以开房板是 S3 时不存在「手柄服务去开它串口把它复位」的风险
                "native_s3": (item.vid, item.pid) == (0x303A, 0x1001),
                # pad = 手柄服务报它正占着这个口（只可能是手柄走串口的老款经典板）
                "role": "pad" if (is_board and here and device.upper() == here) else "",
            })
        if not rows:
            error = "没有检测到任何串口。板子插好了吗？数据线是不是只有充电功能？"
        return {"ok": True, "error": error, "ports": rows, "pad_port": pad_port}

    def port_present(self, settings: dict[str, Any]) -> dict[str, Any]:
        """开房板在不在。只列串口、不打开端口，可以几秒一次地轮询给状态灯用。

        打开端口会复位板子，所以这里绝不能像 SerialPad 那样去 connect——判"插着"只看得见枚举。
        """
        want = self.radio_port(settings.get("host") or {})
        try:
            from serial.tools import list_ports
            ports = list(list_ports.comports())
        except ImportError:
            return {"online": False, "device": want, "native_s3": False, "error": "缺 pyserial，列不了串口"}

        def as_row(p) -> dict[str, Any]:
            return {
                "online": True, "device": p.device, "desc": p.description or "",
                # S3 原生 USB 口（303a:1001）不会有「手柄服务抢串口」的问题
                "native_s3": (p.vid, p.pid) == (0x303A, 0x1001), "error": "",
            }

        if want:
            for p in ports:
                if p.device.upper() == want:
                    return as_row(p)
            return {"online": False, "device": want, "native_s3": False,
                    "error": f"{want} 不在串口列表里（板子没插、线只供电，或被别的程序占着）"}
        boards = [p for p in ports
                  if ("303A" in (p.hwid or "").upper())
                  or ("CH340" in (p.hwid or "").upper())
                  or ("ESP32" in (p.description or "").upper())]
        if not boards:
            return {"online": False, "device": "", "native_s3": False, "error": "没检测到 ESP32 板子"}
        first = as_row(boards[0])
        if len(boards) > 1:
            first["ambiguous"] = True
            first["error"] = f"检测到 {len(boards)} 块板，串口没填死，不知道开房用哪块"
        return first

    def check_boards(self, settings: dict[str, Any], pad_port: str = "",
                     pad_connected: bool = False) -> dict[str, Any]:
        """开房前对两块板的检查：串口不能和手柄板撞，多串口时还必须填死。

        手柄板正常是插 NS、电脑用蓝牙连它，这时它不在电脑的串口列表里（pad_port 为空），
        两板互不相干；只有手柄走串口的老款经典板才谈得上抢串口。
        """
        host_cfg = settings.get("host") or {}
        use_lan = bool(host_cfg.get("use_lan", True))
        if use_lan:
            # LAN 模式不碰串口，两块板怎么插都无所谓
            return {"ok": True, "error": "", "warn": ""}
        radio = self.radio_port(host_cfg)
        pad = str(pad_port or (settings.get("pad") or {}).get("serial_port") or "").strip().upper()
        if not radio:
            # auto 只能在没有歧义时用：上游 auto_port() 要求「恰好一个 USB 串口」，多一个就抛错。
            # 本项目手柄板插 NS、不走串口，正常情况下电脑上只有开房板一个；这里先数一遍兜住意外。
            usb = 0
            try:
                from serial.tools import list_ports
                usb = len([p for p in list_ports.comports() if p.vid is not None])
            except ImportError:
                usb = 0
            if usb > 1:
                return {
                    "ok": False, "warn": "",
                    "error": (f"检测到 {usb} 个 USB 串口，但「开房板串口」留空等于 esp32:auto——"
                              "auto 要求电脑上只有一块板，两块板会直接拒绝选板。把开房那块填进 COM。"),
                }
            return {"ok": True, "error": "",
                    "warn": ("开房板串口留空，按 auto 现找。电脑上只有开房板一个 USB 串口时没问题"
                             "（手柄板插 NS，不在电脑串口里）；以后再往电脑上插别的板就得填死。")}
        if pad and radio == pad:
            return {
                "ok": False, "warn": "",
                "error": (f"{radio} 是手柄板，正在给手柄服务用。开房要用另一块烧无线固件的板子，"
                          "换成它对应的 COM 口，否则两个进程抢同一个串口，手柄会掉线。"),
            }
        if not pad:
            if pad_connected:
                # 蓝牙连着 = 手柄板插在 NS 上，根本不在电脑串口里，没什么可抢的
                return {"ok": True, "error": "", "warn": ""}
            return {"ok": True, "error": "",
                    "warn": "手柄服务还没连上。手柄板插 NS、电脑用蓝牙连它，不占电脑串口，"
                            "所以开房串口填唯一那个即可。"}
        return {"ok": True, "error": "", "warn": ""}

    # ---------- 启动/停止 ----------
    def start(self, species: int, seed: str = "", settings: dict[str, Any] | None = None,
              extra: list[str] | None = None, pad_port: str = "", pad_connected: bool = False) -> bool:
        self.stop()
        kill_stale_owned("host", "swsh_host.py", include_owner=True)
        settings = settings or settings_mod.load()
        repo = settings_mod.repo_path(settings)
        python = settings_mod.python_exe(settings)
        script = repo / "bin" / "swsh_host.py"
        if not script.is_file():
            self.last_error = f"找不到开房脚本：{script}"
            return False

        host_cfg = settings.get("host", {})
        use_lan = bool(host_cfg.get("use_lan", True))
        self.started_lan = bool(use_lan)
        self.lan_stage = "starting" if use_lan else ""
        self.lan_detail = ""
        # 两块板：开房板和手柄板必须分开。撞了就先拦住，别等子进程去抢串口。
        guard = self.check_boards(settings, pad_port, pad_connected)
        if not guard["ok"]:
            self.last_error = guard["error"]
            self._log("[host] " + self.last_error)
            return False

        cmd = [python, "-u", str(script)]
        if use_lan:
            cmd.append("--lan")
        cmd += ["--lair-legendary", str(int(species))]
        if str(seed).strip():
            cmd += ["--lair-seed", self._seed_arg(str(seed))]
        name = str(host_cfg.get("player_name") or "").strip()
        if name:
            cmd += ["--player-name", name]
        leave = host_cfg.get("leave_seconds")
        if leave not in (None, ""):
            cmd += ["--lair-leave", str(float(leave))]
        raw_extra = str(host_cfg.get("extra_args") or "").strip()
        if raw_extra:
            cmd += raw_extra.split()
        if extra:
            cmd += list(extra)

        env = child_owner_env("host", os.environ)
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.setdefault("PYTHONUNBUFFERED", "1")
        env.setdefault("PYTHONUTF8", "1")
        # 关掉 stdin 就是 pokeldn 认的「优雅停止」信号，比 terminate 干净：
        # 强杀会留下没释放的串口，下次开房就会「板子被占用」。
        env["POKELDN_MANAGED_RUN"] = "1"
        data_dir = str(host_cfg.get("data_dir") or "").strip()
        if data_dir:
            env["POKELDN_DATA"] = data_dir
        if not use_lan:
            # 非 LAN 模式：走 ESP32 无线板（板子烧「无线通信固件」，插 USB）
            # 这块是开房板，和手柄板是两块不同的板子；两块板时 check_boards 已经要求填死，
            # 只有单板留空才会退化成 auto（上游 auto 要求电脑上只有一个 USB 串口）。
            env["POKELDN_RADIO"] = f"esp32:{self.radio_port(host_cfg) or 'auto'}"
            # 波特率不给的话上游按 921600 走，但显式传一次能避免被外部环境串味
            env["POKELDN_ESP32_BAUD"] = str(int(host_cfg.get("baud") or 921600))
            kp = self.keys_path(host_cfg)
            if not kp.is_file():
                self.last_error = f"板子模式要先放好 Switch 密钥：{kp} 不存在"
                self._log("[host] " + self.last_error)
                return False
            cmd += ["--keys", str(kp)]
        try:
            self._proc = subprocess.Popen(
                cmd, cwd=str(repo), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            self.last_error = f"开房进程启动失败：{exc}"
            self._proc = None
            return False

        self.species = int(species)
        self.seed = str(seed or "").strip()
        self.started_at = time.time()
        self.last_error = ""
        self.last_exit_code = None
        self._log(f"[cmd] {' '.join(cmd)}")
        self._reader = threading.Thread(target=self._read, daemon=True, name="host-log")
        self._reader.start()
        # Popen 成功不等于开房程序真的起来了：串口被独占等错误会在一瞬间退出。
        # 等过启动初期再返回；若已退出，把真实原因写进 last_error，让上层现有重试立刻生效。
        grace_end = time.monotonic() + 1.2
        while time.monotonic() < grace_end:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                break
            time.sleep(0.05)
        proc = self._proc
        if proc is not None and proc.poll() is not None:
            try:
                self._reader.join(timeout=1.0)
            except Exception:  # noqa: BLE001
                pass
            with self._lock:
                tail = "\n".join(self._lines[-120:])
            hint = self.startup_error_from_log(tail)
            if hint:
                self.last_error = hint
                self._log("[host] " + hint)
            elif not self.last_error:
                last = next((x.strip() for x in reversed(self._lines[-40:]) if x.strip()), "")
                self.last_error = "开房进程启动后立即退出" + (f"：{last[-240:]}" if last else "")
                self._log("[host] " + self.last_error)
            self._proc = None
            return False
        return True

    @staticmethod
    def _seed_arg(seed: str) -> str:
        seed = seed.strip()
        if seed.lower().startswith("0x"):
            return seed
        try:
            return hex(int(seed))
        except ValueError:
            pass
        try:
            # 界面允许直接填不带 0x 的十六进制（如 0123456789ABCDEF）
            return hex(int(seed, 16))
        except ValueError:
            return seed

    def _read(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                self._log(line.rstrip())
        except OSError:
            pass
        try:
            code = proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            code = proc.poll()
        self.last_exit_code = code
        self._log(f"[host] 进程结束，返回码 {code}")
        if code not in (0, None):
            with self._lock:
                tail = "\n".join(self._lines[-120:])
            hint = self.startup_error_from_log(tail)
            if hint:
                self.last_error = hint
            elif not self.last_error:
                last = next((x.strip() for x in reversed(self._lines[-40:]) if x.strip()), "")
                self.last_error = f"开房进程异常退出（返回码 {code}）" + (f"：{last[-240:]}" if last else "")

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.poll() is None:
            # 先关 stdin（pokeldn 的优雅停止），让脚本自己释放板子和网卡；
            # 3 秒还不退再 terminate，最后才 kill。直接 terminate 会留下占用的串口。
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=3)
                self._log("[host] 已按优雅方式停止")
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=6)
                    self._log("[host] 已终止（优雅停止超时）")
                except subprocess.TimeoutExpired:
                    proc.kill()
                    self._log("[host] 已强制结束")
        self._reader = None
