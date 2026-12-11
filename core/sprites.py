# -*- coding: utf-8 -*-
"""宝可梦图片按需下载：只下载程序需要的编号，缓存到 data/cache/sprites。

不打包任何宝可梦图片；只有用户在设置里点“下载图片”才联网。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import paths

API = "https://pokeapi.co/api/v2/pokemon/{id}"
RAW = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/{id}.png"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
UA = "MaxLairHelper/0.1.0"


class SpriteManager:
    def __init__(self, log: Callable[..., Any] | None = None):
        self.log = log or (lambda *a, **k: None)
        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self._progress: dict[str, Any] = {
            "running": False, "total": 0, "done": 0, "failed": 0,
            "current": "", "error": "",
        }
        paths.sprites_dir().mkdir(parents=True, exist_ok=True)

    # ---------- 需要的编号 ----------
    def needed_ids(self) -> list[int]:
        ids: set[int] = set()
        ids.update(self.legendary_ids())
        # 极巨大冒险里会遇到的普通宝可梦：lair_pokemon.json 每行第一列是全国图鉴号。
        # 不只是 47 只传说 BOSS，种子池里普通宝可梦也要有图。
        try:
            lair = paths.vendor_dir() / "pokeldn" / "swsh" / "data" / "lair_pokemon.json"
            data = json.loads(lair.read_text(encoding="utf-8"))
            for row in (data.get("rows") or []):
                try:
                    if isinstance(row, (list, tuple)) and row:
                        ids.add(int(row[0]))
                except (TypeError, ValueError):
                    pass
        except (OSError, ValueError):
            pass
        try:
            prof = json.loads(paths.profiles_file().read_text(encoding="utf-8"))
            profiles = prof.get("profiles") if isinstance(prof, dict) else []
            for p in profiles or []:
                for node in (p.get("nodes") or []) + [p.get("final") or {}]:
                    try:
                        n = int(node.get("encounter") or 0)
                        if n > 0:
                            ids.add(n)
                    except (TypeError, ValueError):
                        pass
        except (OSError, ValueError):
            pass
        return sorted(ids)

    def legendary_ids(self) -> set[int]:
        ids: set[int] = set()
        files = [paths.legendaries_file(), paths.resources_dir() / "legendaries.json"]
        for file in files:
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for row in data.get("species") or []:
                try:
                    ids.add(int(row.get("id")))
                except (TypeError, ValueError):
                    pass
            if ids:
                break
        return ids

    def normal_ids(self) -> list[int]:
        leg = self.legendary_ids()
        return [i for i in self.needed_ids() if i not in leg]

    def path_for(self, idx: int) -> Path:
        return paths.sprites_dir() / f"{int(idx)}.png"

    def _exists(self, idx: int) -> bool:
        p = self.path_for(idx)
        try:
            return p.is_file() and p.stat().st_size > 0 and p.read_bytes()[:8] == PNG_MAGIC
        except OSError:
            return False

    # ---------- 状态 ----------
    def status(self) -> dict[str, Any]:
        ids = self.needed_ids()
        present = [i for i in ids if self._exists(i)]
        with self._lock:
            progress = dict(self._progress)
        return {
            **progress,
            "total": len(ids),
            "legendary_total": len(self.legendary_ids()),
            "legendary_present": len([i for i in ids if i in self.legendary_ids() and self._exists(i)]),
            "normal_total": len(ids) - len(self.legendary_ids()),
            "normal_present": len([i for i in ids if i not in self.legendary_ids() and self._exists(i)]),
            "progress_total": int(progress.get("total") or 0),
            "present": len(present),
            "missing": len(ids) - len(present),
            "sprites": present,
        }

    def clear(self) -> dict[str, Any]:
        removed = 0
        for p in paths.sprites_dir().glob("*.png"):
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
        return {"ok": True, "removed": removed}

    # ---------- 下载 ----------
    def start(self, only_missing: bool = True, kind: str = "all") -> dict[str, Any]:
        with self._lock:
            if self._worker and self._worker.is_alive():
                return {"ok": False, "error": "图片下载已经在进行中", **self.status()}
            ids = self.needed_ids()
            if kind == "legendary":
                leg = self.legendary_ids()
                ids = [i for i in ids if i in leg]
            elif kind == "normal":
                leg = self.legendary_ids()
                ids = [i for i in ids if i not in leg]
            if only_missing:
                ids = [i for i in ids if not self._exists(i)]
            if not ids:
                return {"ok": True, "note": "没有需要下载的图片", **self.status()}
            self._stop.clear()
            self._progress = {
                "running": True, "total": len(ids), "done": 0, "failed": 0,
                "current": "", "error": "",
            }
            self._worker = threading.Thread(target=self._run, args=(ids,),
                                            daemon=True, name="sprite-download")
            self._worker.start()
        return {"ok": True, **self.status()}

    def _fetch(self, idx: int) -> bytes:
        # 普通宝可梦批量下载时优先走直链，快很多；失败再查 API 拿官方图
        urls: list[str] = [RAW.format(id=idx)]
        try:
            req = urllib.request.Request(API.format(id=idx), headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            sprites = payload.get("sprites") or {}
            other = sprites.get("other") or {}
            candidates = [
                sprites.get("front_default"),
                (other.get("official-artwork") or {}).get("front_default"),
                (other.get("home") or {}).get("front_default"),
            ]
            urls.extend([u for u in candidates if u])
        except Exception:
            pass
        last = ""
        for url in dict.fromkeys(urls):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    data = resp.read(2 * 1024 * 1024)
                if data[:8] == PNG_MAGIC:
                    return data
                last = "返回的不是 PNG"
            except Exception as exc:  # noqa: BLE001
                last = str(exc)[:80]
        raise RuntimeError(last or "下载失败")

    def _run(self, ids: list[int]) -> None:
        for idx in ids:
            if self._stop.is_set():
                break
            with self._lock:
                self._progress["current"] = str(idx)
            target = self.path_for(idx)
            part = target.with_suffix(".png.part")
            ok = False
            last = ""
            for _ in range(3):
                try:
                    data = self._fetch(idx)
                    part.write_bytes(data)
                    part.replace(target)
                    ok = True
                    break
                except Exception as exc:  # noqa: BLE001
                    last = str(exc)[:100]
                    time.sleep(0.5)
            with self._lock:
                if ok:
                    self._progress["done"] += 1
                else:
                    self._progress["failed"] += 1
                    self._progress["error"] = f"{idx}: {last}"
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
        with self._lock:
            self._progress["running"] = False
            self._progress["current"] = ""
            self.log("info", f"图片下载完成：成功 {self._progress['done']}，失败 {self._progress['failed']}")
