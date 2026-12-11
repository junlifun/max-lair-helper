# -*- coding: utf-8 -*-
"""神兽方案：一只神兽一份档案，含 seed、初始租借、三个节点规则、事件应对、最终战与收尾策略。"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from . import paths

PROFILE_FILE = paths.profiles_file()
SPECIES_FILE = paths.legendaries_file()

EVENT_CHOICES = ("accept", "skip")
PROFILE_VERSION = 3
CAPTURE_CHOICES = ("skip", "ball")
SHINY_ROAD_CHOICES = ("keep", "ignore")
SHINY_LEGEND_CHOICES = ("stop", "continue")
MOVE_MODE_CHOICES = ("fixed", "effective")
# 研究员：换 / 不换。光标默认停在「是」，所以两种都要显式按方向键，不能盲按 A
RESEARCHER_CHOICES = ("none", "swap", "keep")
# 背包客：按优先清单挑 / 空手走（B 退出）
BAG_MODE_CHOICES = ("none", "pick", "skip")
# 结算：带走（AAA）/ 不带走（BBB）
SETTLE_CHOICES = ("shiny", "none")   # shiny = 带走闪光（默认）/ none = 不做反应
BALL_MAX_RIGHT = 25          # 球列表最多按几下右键

# 背包客默认偏好：优先换这几个，禁止那几个
DEFAULT_ITEM_PRIORITY = ["生命宝珠", "达人带", "吃剩的东西", "气势披带", "弱点保险", "进化奇石"]
DEFAULT_ITEM_BAN = ["一般宝石", "青草种子", "薄雾种子", "电气种子", "精神种子", "苹野果"]


def species_table() -> list[dict[str, Any]]:
    try:
        data = json.loads(SPECIES_FILE.read_text(encoding="utf-8"))
        rows = data.get("species") or []
        return [r for r in rows if isinstance(r, dict) and r.get("id")]
    except (OSError, ValueError):
        return []


def _node(index: int) -> dict[str, Any]:
    """一批战斗的设置。程序不去认这一轮出现的宝可梦是谁，只按位置选、按规则打。

    事件（研究员/背包客/树果）都发生在**选完路之后、战斗之前**的路上；
    第三批打完没有选路，直接走向 BOSS，那段路上也可能遇到事件。
    树果由游戏自己判断吃不吃，玩家无法干预，所以没有对应设置项。
    """
    return {
        "index": index,
        "route": 1,                # 三个位置里选第几个（1-3）
        "dynamax": False,          # 默认不极巨化；本批遇到「极巨准备」时才用
        "encounter": 0,            # 从种子池拖过来的宝可梦编号（0 = 未指定）
        "move": 1,                 # 固定用第几个招式（1-4）
        "move_mode": "fixed",      # fixed 固定槽位 / effective 按「效果绝佳、有效果」自动挑
        "capture": "skip",         # 打完是否捕捉
        "ball_name": "精灵球",     # 按名字选球（每批独立保存）
        "ball_dir": "right",       # 选球方向：right 默认 / left
        "ball_right": 0,           # 旧字段，保留兼容
        "swap_after": False,       # 捕捉后是否提醒手动换人（不自动选队伍）
        "npc_researcher": "none",  # 遇到研究员：none 没预设 / swap 换 / keep 不换
        "npc_bag": {
            "mode": "none",        # 遇到背包客：none 没预设 / pick 按清单挑 / skip 空手走
            "priority": list(DEFAULT_ITEM_PRIORITY),
            "ban": list(DEFAULT_ITEM_BAN),
        },
    }


def new_profile(species: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"sp{species['id']}-{uuid.uuid4().hex[:6]}",
        "species": int(species["id"]),
        "name": species.get("zh") or species.get("en") or str(species["id"]),
        "en": species.get("en", ""),
        "enabled": True,
        "seed": "",            # 空 = 由 pokeldn 随机；填 0x... 或十进制
        "rental": 1,           # 初始租借位置 1-3
        "nodes": [_node(1), _node(2), _node(3)],
        "final": {
            "move": 1,
            "move_mode": "fixed",
            "dynamax": False,
            "capture": "ball",
            "ball_right": 0,
            "ball_name": "精灵球",
            "ball_dir": "right",
        },
        "settle": {"take": "shiny"},   # 闪光带走条件：shiny 带走闪光 / none 不做反应
        "shiny": {"road": "keep", "legend": "stop"},   # 旧字段，保留兼容；结算已不判闪
        "retry": {"on_fail": True, "max": 0},  # max 0 = 不限
        # 这只神兽的累计账本（跨重启保留）：
        # runs 总趟数、shinies 出闪次数、first_run 第一次开刷日期
        "stats": {"runs": 0, "shinies": 0, "boss_shinies": 0, "first_run": ""},
        # 手动标记「已经刷到闪」：空 = 没标；非空 = 标记时间（YYYY-MM-DD HH:MM）。
        # 和 stats.shinies（程序自己数的出闪次数）分开，避免手动标记被自动统计覆盖。
        "shiny_mark": "",
        "notes": "",
        "route_id": "",       # 来自路线库时记录稳定路线 id；手工新建为空
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _normalize_node(raw: dict[str, Any], index: int) -> dict[str, Any]:
    node = _node(index)
    if isinstance(raw, dict):
        node.update({k: v for k, v in raw.items() if k in node})
        # 旧版球位是 1-based 位置，现在是"右键次数"，语义不同不能直接沿用；
        # 旧值 ball=3 等价于现在的 ball_right=2，但有歧义，统一从 0 起算更安全。
        if "ball_right" not in raw and int(raw.get("ball") or 0) > 0:
            node["ball_right"] = min(BALL_MAX_RIGHT, max(0, int(raw["ball"]) - 1))
        # 旧版的"道具商人 buy/skip"迁移成背包客
        legacy_bag = raw.get("npc_merchant")
        if "npc_bag" not in raw and legacy_bag in ("buy", "trade"):
            node["npc_bag"] = {**node["npc_bag"], "mode": "pick"}
        bag = raw.get("npc_bag")
        if isinstance(bag, dict):
            mode = str(bag.get("mode") or "none")
            node["npc_bag"] = {
                "mode": mode if mode in BAG_MODE_CHOICES else "none",
                "priority": [str(x) for x in (bag.get("priority") or DEFAULT_ITEM_PRIORITY)],
                "ban": [str(x) for x in (bag.get("ban") or DEFAULT_ITEM_BAN)],
            }
    node["index"] = index
    node["route"] = min(3, max(1, int(node.get("route") or 1)))
    node["move"] = min(4, max(1, int(node.get("move") or 1)))
    node["ball_right"] = min(BALL_MAX_RIGHT, max(0, int(node.get("ball_right") or 0)))
    node["ball_name"] = str(node.get("ball_name") or "精灵球").strip() or "精灵球"
    node["ball_dir"] = "left" if str(node.get("ball_dir") or "right").lower() == "left" else "right"
    node["dynamax"] = bool(node.get("dynamax", False))
    node["npc_researcher"] = node["npc_researcher"] if node["npc_researcher"] in RESEARCHER_CHOICES else "none"
    node["capture"] = node["capture"] if node["capture"] in CAPTURE_CHOICES else "skip"
    node["ball_name"] = str(node.get("ball_name") or "精灵球").strip() or "精灵球"
    node["move_mode"] = node["move_mode"] if node["move_mode"] in MOVE_MODE_CHOICES else "fixed"
    node["swap_after"] = bool(node.get("swap_after"))
    node["encounter"] = max(0, int(node.get("encounter") or 0))
    return node


def normalize(raw: dict[str, Any]) -> dict[str, Any]:
    by_id = {int(s["id"]): s for s in species_table()}
    species_id = int(raw.get("species") or 0)
    base_species = by_id.get(species_id) or {"id": species_id, "zh": str(raw.get("name") or species_id)}
    item = new_profile(base_species)
    # final / settle 要按新结构重建，不能整块沿用旧字典（否则旧的 ball 会残留）
    item.update({k: v for k, v in raw.items() if k in item and k not in ("nodes", "final", "settle")})
    item["id"] = str(raw.get("id") or item["id"])
    item["species"] = species_id
    item["name"] = str(raw.get("name") or item["name"])
    item["enabled"] = bool(raw.get("enabled", True))
    item["rental"] = min(3, max(1, int(raw.get("rental") or 1)))
    item["seed"] = str(raw.get("seed") or "").strip()
    nodes = raw.get("nodes") if isinstance(raw.get("nodes"), list) else []
    item["nodes"] = [_normalize_node(nodes[i] if i < len(nodes) else {}, i + 1) for i in range(3)]

    final = raw.get("final") if isinstance(raw.get("final"), dict) else {}
    merged = {**item["final"], **{k: v for k, v in final.items() if k in item["final"]}}
    merged["move"] = min(4, max(1, int(merged.get("move") or 1)))
    if "ball_right" not in final and int(final.get("ball") or 0) > 0:
        merged["ball_right"] = min(BALL_MAX_RIGHT, max(0, int(final["ball"]) - 1))
    merged["ball_right"] = min(BALL_MAX_RIGHT, max(0, int(merged.get("ball_right") or 0)))
    merged["ball_name"] = str(merged.get("ball_name") or "精灵球").strip() or "精灵球"
    merged["ball_dir"] = "left" if str(merged.get("ball_dir") or "right").lower() == "left" else "right"
    merged["capture"] = merged["capture"] if merged["capture"] in CAPTURE_CHOICES else "ball"
    merged["move_mode"] = merged["move_mode"] if merged["move_mode"] in MOVE_MODE_CHOICES else "fixed"
    merged["dynamax"] = bool(merged.get("dynamax"))
    item["final"] = merged

    settle = raw.get("settle") if isinstance(raw.get("settle"), dict) else {}
    take = str(settle.get("take") or "shiny")
    # 兼容旧版：take=带走 → 带走闪光；leave=不带走 → 不做反应
    take = {"take": "shiny", "leave": "none"}.get(take, take)
    item["settle"] = {"take": take if take in SETTLE_CHOICES else "shiny"}

    # 累计账本：字段缺失或类型不对都归零，不能因为一条脏数据让整只神兽的计数变成字符串
    stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
    item["stats"] = {
        "runs": max(0, int(stats.get("runs") or 0)),
        "shinies": max(0, int(stats.get("shinies") or 0)),
        "boss_shinies": max(0, int(stats.get("boss_shinies") or 0)),
        "first_run": str(stats.get("first_run") or ""),
    }

    shiny = raw.get("shiny") if isinstance(raw.get("shiny"), dict) else {}
    item["shiny_mark"] = str(raw.get("shiny_mark") or "").strip()[:19]
    item["shiny"] = {
        "road": shiny.get("road") if shiny.get("road") in SHINY_ROAD_CHOICES else "keep",
        "legend": shiny.get("legend") if shiny.get("legend") in SHINY_LEGEND_CHOICES else "stop",
    }
    retry = raw.get("retry") if isinstance(raw.get("retry"), dict) else {}
    item["retry"] = {
        "on_fail": bool(retry.get("on_fail", True)),
        "max": max(0, int(retry.get("max") or 0)),
    }
    item["notes"] = str(raw.get("notes") or "")
    item["route_id"] = str(raw.get("route_id") or "").strip()[:80]
    item["updated"] = str(raw.get("updated") or time.strftime("%Y-%m-%d %H:%M:%S"))
    return item


def _migrate_none_defaults(rows: list[dict[str, Any]]) -> None:
    """v2 → v3：研究员/背包客以前默认是「不换 / 空手」，现在默认「无」。

    两者行为完全一样（遇到事件时「无」也按不换/空手处理），只是语义纠正：
    NPC 是随机遇到的，不是每批都有，不该默认成"必选策略"。
    「换 / 按清单挑」这种主动选择保留不动。
    """
    for row in rows:
        for node in (row.get("nodes") or []):
            if not isinstance(node, dict):
                continue
            if node.get("npc_researcher") == "keep":
                node["npc_researcher"] = "none"
            bag = node.get("npc_bag")
            if isinstance(bag, dict) and bag.get("mode") == "skip":
                bag["mode"] = "none"


class ProfileStore:
    def __init__(self, path: Path = PROFILE_FILE):
        self.path = Path(path)

    def load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        rows = data.get("profiles") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            return []
        version = int(data.get("version") or 1) if isinstance(data, dict) else 1
        rows = [r for r in rows if isinstance(r, dict)]
        migrated = version < PROFILE_VERSION
        if migrated:
            _migrate_none_defaults(rows)
        out = [normalize(r) for r in rows]
        if migrated and out:
            self.save_all(out)      # 迁移后立刻落盘，version 升到 3
        return out

    def save_all(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        clean = [normalize(r) for r in rows]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"version": PROFILE_VERSION, "profiles": clean},
                             ensure_ascii=False, indent=2)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.path)
        return clean

    def upsert(self, profile: dict[str, Any]) -> list[dict[str, Any]]:
        rows = self.load()
        item = normalize(profile)
        item["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        for i, row in enumerate(rows):
            if row["id"] == item["id"]:
                rows[i] = item
                break
        else:
            rows.append(item)
        return self.save_all(rows)

    def delete(self, profile_id: str) -> list[dict[str, Any]]:
        return self.save_all([r for r in self.load() if r["id"] != profile_id])

    def bump_stats(self, profile_id: str, runs: int = 0, shinies: int = 0,
                   boss_shinies: int = 0) -> dict[str, Any] | None:
        """给某只神兽记一笔账。每趟结束、每次标记闪光各调一次。

        直接写盘：刷闪是几小时的长跑，程序被强杀时不能把计数丢掉。
        """
        if not profile_id:
            return None
        rows = self.load()
        hit = None
        for row in rows:
            if row["id"] != profile_id:
                continue
            st = dict(row.get("stats") or {})
            st["runs"] = max(0, int(st.get("runs") or 0) + int(runs))
            st["shinies"] = max(0, int(st.get("shinies") or 0) + int(shinies))
            st["boss_shinies"] = max(0, int(st.get("boss_shinies") or 0) + int(boss_shinies))
            if runs and not st.get("first_run"):
                st["first_run"] = time.strftime("%Y-%m-%d")
            row["stats"] = st
            row["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
            hit = row
            break
        if hit is None:
            return None
        self.save_all(rows)
        return hit

    def replace(self, profile_id: str, patch: dict[str, Any]) -> list[dict[str, Any]]:
        rows = self.load()
        for i, row in enumerate(rows):
            if row["id"] == profile_id:
                merged = {**row, **patch, "id": profile_id}
                rows[i] = normalize(merged)
                break
        return self.save_all(rows)

    def ensure_species(self) -> list[dict[str, Any]]:
        """补齐 legendaries.json 里还没有方案的神兽，新条目默认停用，避免误跑。"""
        rows = self.load()
        have = {int(r["species"]) for r in rows}
        added = False
        for species in species_table():
            if int(species["id"]) in have:
                continue
            item = new_profile(species)
            item["enabled"] = False
            rows.append(item)
            added = True
        if added:
            self.save_all(rows)
        return sorted(rows, key=lambda r: int(r["species"]))


