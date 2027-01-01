# -*- coding: utf-8 -*-
"""局域网开房：按需申请管理员权限，放行“冒险助手运行时”的 UDP 入站。

只在用户主动选择「本地局域网开房」时由界面调用。启动、轮询、切换板子都不调用这里，
所以默认不会弹 UAC；规则已经放行时只做只读探测，也不会再弹。

安全边界：
- 只处理程序路径与当前开房进程完全相同的防火墙规则（settings.python_exe），不动其它 Python；
- 阻止规则只“停用”，不删除，用户之后可以在 Windows 防火墙里恢复；
- 允许规则只放行局域网 UDP 端口：30000、40000、49152-49155，远端限 LocalSubnet，不向公网开放。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

LAN_RULE_PREFIX = "MaxLairHelper LAN Host (UDP)"
LAN_RULE_DESC = ("Allow MaxLair Helper LAN hosting "
                 "(UDP 30000, 40000, 49152-49155; local subnet only)")
LAN_UDP_PORTS = "30000,40000,49152-49155"

_RESULT_FILE_NAME = "lan_firewall_result.json"
_SCRIPT_FILE_NAME = "lan_firewall_ensure.ps1"


def _b64(value: str) -> str:
    return base64.b64encode(str(value).encode("utf-8")).decode("ascii")


def _program(program: str) -> str:
    return os.path.normpath(os.path.abspath(str(program or "").strip()))


def rule_name(program: str) -> str:
    """每个 Python 路径用独立的规则名，避免同一台电脑上两份安装互相覆盖放行规则。"""
    key = os.path.normcase(_program(program))
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    return f"{LAN_RULE_PREFIX} {digest}"


def _is_admin() -> bool:
    """当前进程是否已经是管理员；是的话不需要再弹 UAC。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 - 探测失败按“不是管理员”处理
        return False


def probe_script(program: str) -> str:
    """只读探测脚本：返回 JSON，不修改任何防火墙规则。"""
    program_b64 = _b64(program)
    return r"""
$ErrorActionPreference='SilentlyContinue'
function Test-LanUdpPorts([string]$spec) {
  if ([string]::IsNullOrWhiteSpace($spec) -or $spec -eq '*') { return $true }
  $ranges=@()
  foreach ($part in $spec.Split(',')) {
    $p=$part.Trim()
    if ($p -match '^(\d+)-(\d+)$') { $ranges += ,@([int]$Matches[1],[int]$Matches[2]) }
    elseif ($p -match '^\d+$') { $n=[int]$p; $ranges += ,@($n,$n) }
  }
  foreach ($need in @(30000,40000,49152,49153,49154,49155)) {
    $hit=$false
    foreach ($rg in $ranges) {
      if ($need -ge $rg[0] -and $need -le $rg[1]) { $hit=$true; break }
    }
    if (-not $hit) { return $false }
  }
  return $true
}
$program=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__PROGRAM_B64__'))
$ruleName='__RULE_NAME__'
$fw=New-Object -ComObject HNetCfg.FwPolicy2
$currentProfiles=0
try { $currentProfiles=[int]$fw.CurrentProfileTypes } catch { $currentProfiles=7 }
$blocks=@()
$ourRule=$false
$otherAllow=$false
foreach ($r in @($fw.Rules)) {
  if (-not $r.ApplicationName) { continue }
  if ($r.ApplicationName -ine $program) { continue }
  if ([int]$r.Direction -ne 1) { continue }
  if (-not $r.Enabled) { continue }
  $action=[int]$r.Action
  if ($action -eq 0) {
    $blockProto=[int]$r.Protocol
    if ($blockProto -eq 17 -or $blockProto -eq 256) { $blocks += [string]$r.Name }
    continue
  }
  if ($action -ne 1) { continue }
  $proto=[int]$r.Protocol
  if ($proto -eq 256) { $covers=$true }
  elseif ($proto -eq 17) { $covers=(Test-LanUdpPorts ([string]$r.LocalPorts)) }
  else { continue }
  if (-not $covers) { continue }
  $profiles=[int]$r.Profiles
  if (($profiles -band $currentProfiles) -eq 0) { continue }
  $remote=[string]$r.RemoteAddresses
  if (-not ([string]::IsNullOrWhiteSpace($remote) -or $remote -eq '*' -or $remote -match '(?i)localsubnet')) { continue }
  if ([string]$r.Name -ieq $ruleName) { $ourRule=$true } else { $otherAllow=$true }
}
@{ blocks=@($blocks); our_rule=$ourRule; other_allow=$otherAllow } | ConvertTo-Json -Compress -Depth 4
""".replace("__PROGRAM_B64__", program_b64).replace("__RULE_NAME__", rule_name(program))


def apply_script(program: str, result_file: str) -> str:
    """管理员授权后运行的修复脚本：停用精确阻止规则 + 新增限定 UDP 的允许规则。"""
    program_b64 = _b64(program)
    result_b64 = _b64(result_file)
    return r"""
$ErrorActionPreference='Stop'
$program=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__PROGRAM_B64__'))
$resultPath=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__RESULT_B64__'))
$ruleName='__RULE_NAME__'
$result=@{ok=$false;error='';disabled=0;added=$false;verified=$false}
try {
  $fw=New-Object -ComObject HNetCfg.FwPolicy2

  # 先装好限定端口的允许规则，避免“阻止还没停、允许也没加上”的空窗。
  try { $fw.Rules.Remove($ruleName) | Out-Null } catch { }
  $rule=New-Object -ComObject HNetCfg.FWRule
  $rule.Name=$ruleName
  $rule.Description='__RULE_DESC__'
  $rule.ApplicationName=$program
  $rule.Protocol=17
  $rule.LocalPorts='__UDP_PORTS__'
  $rule.RemoteAddresses='LocalSubnet'
  $rule.Direction=1
  $rule.Action=1
  $rule.Enabled=$true
  $rule.Profiles=7
  $fw.Rules.Add($rule)
  $result.added=$true

  # 只停用“同一程序路径”的入站阻止规则；不删除、不碰其它 Python 路径。
  $toDisable=@()
  foreach ($r in @($fw.Rules)) {
    if (-not $r.ApplicationName) { continue }
    if ($r.ApplicationName -ine $program) { continue }
    if ([int]$r.Direction -ne 1) { continue }
    if (-not $r.Enabled) { continue }
    if ([int]$r.Action -eq 0) {
      $blockProto=[int]$r.Protocol
      if ($blockProto -eq 17 -or $blockProto -eq 256) { $toDisable += $r }
    }
  }
  foreach ($r in $toDisable) {
    $r.Enabled=$false
    $result.disabled=[int]$result.disabled+1
  }

  # 复核：没有启用的入站阻止规则，且我们自己的允许规则在。
  $blocks=0
  $ours=0
  foreach ($r in @($fw.Rules)) {
    if (-not $r.ApplicationName) { continue }
    if ($r.ApplicationName -ine $program) { continue }
    if ([int]$r.Direction -ne 1) { continue }
    if (-not $r.Enabled) { continue }
    if ([int]$r.Action -eq 0) {
      $blockProto=[int]$r.Protocol
      if ($blockProto -eq 17 -or $blockProto -eq 256) { $blocks++ }
    }
    if ([string]$r.Name -ieq $ruleName -and [int]$r.Action -eq 1) { $ours++ }
  }
  if ($blocks -eq 0 -and $ours -ge 1) {
    $result.ok=$true
    $result.verified=$true
  } else {
    $result.error=('复核失败：仍有阻止规则 ' + $blocks + ' 条，放行规则 ' + $ours + ' 条')
  }
} catch {
  $result.error=$_.Exception.Message
}
[IO.File]::WriteAllText($resultPath, ($result | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding($false)))
if ($result.ok) { exit 0 } else { exit 1 }
""".replace("__PROGRAM_B64__", program_b64).replace("__RESULT_B64__", result_b64) \
   .replace("__RULE_NAME__", rule_name(program)).replace("__RULE_DESC__", LAN_RULE_DESC) \
   .replace("__UDP_PORTS__", LAN_UDP_PORTS)


def _run_ps(script: str, timeout: int = 30) -> str:
    """只读 PowerShell 查询；返回 stdout，失败以 ERR: 开头。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; " + script],
            capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:  # noqa: BLE001
        return "ERR:" + str(exc)
    text = (out.stdout or "").strip()
    if out.returncode != 0 and not text:
        text = (out.stderr or "").strip()
    if out.returncode != 0:
        return "ERR:" + (text[-400:] or f"PowerShell 返回码 {out.returncode}")
    return text


def _parse_json(raw: str) -> dict[str, Any]:
    text = str(raw or "").strip()
    start = text.find("{")
    if start > 0:
        text = text[start:]
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"返回不是 JSON：{text[-200:]}") from exc
    return data if isinstance(data, dict) else {}


def probe(program: str) -> dict[str, Any]:
    """只读：当前 Python 的入站阻止/放行是否满足局域网开房。"""
    program = _program(program)
    base = {"program": program, "blocks": [], "our_rule": False, "other_allow": False}
    if os.name != "nt":
        return {**base, "ok": True, "ready": True,
                "note": "非 Windows 系统不需要设置 Windows 防火墙"}
    raw = _run_ps(probe_script(program), timeout=25)
    if raw.startswith("ERR:"):
        return {**base, "ok": False, "ready": False, "error": raw[4:]}
    try:
        data = _parse_json(raw)
    except ValueError as exc:
        return {**base, "ok": False, "ready": False, "error": str(exc)}
    blocks = [str(x) for x in (data.get("blocks") or [])]
    our_rule = bool(data.get("our_rule"))
    other_allow = bool(data.get("other_allow"))
    return {**base, "ok": True, "blocks": blocks, "our_rule": our_rule,
            "other_allow": other_allow, "ready": bool(not blocks and (our_rule or other_allow))}


def _run_apply_direct(ps1: Path, result_file: Path) -> dict[str, Any]:
    """当前进程已是管理员：直接运行修复脚本。"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)],
            capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    if result_file.is_file():
        try:
            return _parse_json(result_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
    err = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()
    return {"ok": False, "error": err[-400:] or f"修复脚本返回码 {proc.returncode}"}


def _run_apply_elevated(ps1: Path, result_file: Path) -> dict[str, Any]:
    """请求一次 UAC；用户取消时返回 cancelled=True，不反复弹窗。"""
    ps1_b64 = _b64(str(ps1))
    launcher = (
        "$s=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + ps1_b64 + "')); "
        "$p=Start-Process powershell -Verb RunAs -PassThru -Wait -WindowStyle Hidden "
        "-ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File \"' + $s + '\"'); "
        "exit $p.ExitCode"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", launcher],
            capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    if result_file.is_file():
        try:
            data = _parse_json(result_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            data = {"ok": False, "error": str(exc)}
        if data.get("ok"):
            return data
        if str(data.get("error") or "").strip():
            return data
    err = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()
    lowered = err.lower()
    cancelled = ("cancel" in lowered or "取消" in err or "1223" in err)
    return {"ok": False, "cancelled": cancelled,
            "error": ("管理员授权已取消" if cancelled
                      else (err[-400:] or f"管理员授权返回码 {proc.returncode}"))}


def ensure(program: str, result_dir: Path | str) -> dict[str, Any]:
    """确保局域网开房能收到 Switch 广播；仅在需要时申请一次管理员授权。"""
    program = _program(program)
    if os.name != "nt":
        return {"ok": True, "ready": True, "already": True, "elevated": False,
                "program": program, "message": "当前系统不需要设置 Windows 防火墙。"}
    before = probe(program)
    if before.get("ready"):
        return {"ok": True, "ready": True, "already": True, "elevated": False,
                "program": program, "blocks": before.get("blocks") or [],
                "message": "局域网开房已放行，无需管理员权限。"}
    out_dir = Path(result_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        ps1 = out_dir / _SCRIPT_FILE_NAME
        result_file = out_dir / _RESULT_FILE_NAME
        try:
            result_file.unlink()
        except FileNotFoundError:
            pass
        ps1.write_text(apply_script(program, str(result_file)), encoding="utf-8-sig")
    except OSError as exc:
        return {"ok": False, "ready": False, "elevated": False, "program": program,
                "error": f"写入局域网授权脚本失败：{exc}"}
    admin = _is_admin()
    try:
        payload = _run_apply_direct(ps1, result_file) if admin else _run_apply_elevated(ps1, result_file)
    except Exception as exc:  # noqa: BLE001
        payload = {"ok": False, "error": str(exc)}
    if not payload.get("ok"):
        cancelled = bool(payload.get("cancelled"))
        err = str(payload.get("error") or "管理员授权未完成")
        return {"ok": False, "ready": False, "elevated": not admin, "cancelled": cancelled,
                "program": program, "blocks_before": before.get("blocks") or [],
                "error": ("管理员授权已取消；局域网开房可能收不到 Switch 广播。"
                          "再次点击「本地局域网开房」可以重试授权。"
                          if cancelled else f"局域网开房权限未设置成功：{err}")}
    after = probe(program)
    if after.get("ready"):
        return {"ok": True, "ready": True, "already": False, "elevated": not admin,
                "program": program, "blocks_before": before.get("blocks") or [],
                "disabled_rules": int(payload.get("disabled") or 0),
                "message": ("管理员授权完成：局域网开房已放行。" if not admin
                            else "局域网开房已放行。")}
    return {"ok": False, "ready": False, "elevated": not admin, "program": program,
            "blocks_before": before.get("blocks") or [],
            "error": (after.get("error")
                      or "已执行授权，但复核时仍发现防火墙阻止或放行规则不完整；"
                         "请检查 Windows 防火墙或第三方安全软件。")}
