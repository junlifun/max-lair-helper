# -*- coding: utf-8 -*-
"""出闪通知：QQ 邮箱 SMTP（默认），也支持一个通用 webhook。

设计原则：
  · 只发消息，绝不碰游戏/按键/状态机；
  · 失败只返回错误，不抛异常，调用方记日志即可；
  · 关底闪时调用方会同步调用（程序马上就要退出），所以超时必须短。
"""
from __future__ import annotations

import smtplib
import ssl
import urllib.request
import json
from email.header import Header
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email import encoders
from email.utils import formataddr
from pathlib import Path
from typing import Any


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on", "开")


def _email_cfg(cfg: dict[str, Any]) -> dict[str, Any]:
    email = cfg.get("email") or {}
    user = str(email.get("user") or "").strip()
    return {
        "smtp": str(email.get("smtp") or "smtp.qq.com").strip(),
        "port": int(email.get("port") or 465),
        "user": user,
        "auth_code": str(email.get("auth_code") or "").strip(),
        "to": str(email.get("to") or user).strip(),
    }


def send_email(cfg: dict[str, Any], subject: str, body: str, timeout: float = 10.0,
               image: str = "") -> tuple[bool, str]:
    """发一封纯文本邮件（可选带一张 JPEG 附件）。cfg 是 settings.notify（整个 dict）。"""
    e = _email_cfg(cfg)
    if not e["user"]:
        return False, "没填发件邮箱"
    if not e["auth_code"]:
        return False, "没填 SMTP 授权码（QQ 邮箱设置里生成，不是登录密码）"
    if not e["to"]:
        return False, "没填收件邮箱"
    if "@" not in e["user"] or "@" not in e["to"]:
        return False, "邮箱格式不对"

    # 必须用 multipart 根节点：MIMEText 上直接 attach() 会抛 TypeError，
    # 之前被 except 静默吞掉，所以邮件里一直没有附件。
    msg = MIMEMultipart()
    msg["Subject"] = Header(str(subject), "utf-8")
    msg["From"] = formataddr(("极巨大冒险助手", e["user"]))
    msg["To"] = e["to"]
    msg.attach(MIMEText(str(body), "plain", "utf-8"))
    img = str(image or "").strip()
    if img:
        try:
            p = Path(img)
            if p.is_file():
                part = MIMEBase("image", "jpeg")
                part.set_payload(p.read_bytes())
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", "attachment",
                                filename=("utf-8", "", p.name))
                msg.attach(part)
        except Exception:  # noqa: BLE001 - 附件失败不影响正文
            pass

    try:
        if e["port"] == 465:
            server = smtplib.SMTP_SSL(e["smtp"], e["port"], timeout=timeout,
                                      context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(e["smtp"], e["port"], timeout=timeout)
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
        try:
            server.login(e["user"], e["auth_code"])
            server.sendmail(e["user"], [e["to"]], msg.as_string())
        finally:
            try:
                server.quit()
            except Exception:  # noqa: BLE001
                pass
        return True, ""
    except smtplib.SMTPAuthenticationError:
        return False, "授权码不对（QQ 邮箱要用「授权码」，不是登录密码）"
    except smtplib.SMTPException as exc:
        return False, f"SMTP 错误：{exc}"
    except OSError as exc:
        return False, f"网络错误：{exc}"
    except Exception as exc:  # noqa: BLE001
        return False, f"发送失败：{exc}"


def send_webhook(cfg: dict[str, Any], subject: str, body: str, timeout: float = 8.0,
                 image: str = "") -> tuple[bool, str]:
    url = str((cfg.get("webhook") or {}).get("url") or "").strip()
    if not url:
        return False, "没填 webhook 地址"
    payload = json.dumps({"title": subject, "text": body}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if 200 <= resp.status < 300:
                return True, ""
            return False, f"HTTP {resp.status}"
    except Exception as exc:  # noqa: BLE001
        return False, f"请求失败：{exc}"


def send(cfg: dict[str, Any], subject: str, body: str, image: str = "") -> tuple[bool, str]:
    """按 settings.notify.type 发通知。image 是可选附件路径（JPEG）。"""
    kind = str(cfg.get("type") or "email").strip().lower()
    if kind in ("email", "qqmail", "mail"):
        return send_email(cfg, subject, body, image=image)
    if kind in ("webhook", "http"):
        return send_webhook(cfg, subject, body, image=image)
    return False, f"不支持的通知类型：{kind}"
