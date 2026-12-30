# -*- coding: utf-8 -*-
"""神兽方案：一只神兽一份档案，含 seed、初始租借、三个节点规则、事件应对、最终战与收尾策略。"""
from __future__ import annotations

import json
import os
import time
import uuid
import copy
import shutil
from pathlib import Path
from typing import Any

from . import paths
from . import timing as timing_mod

PROFILE_FILE = paths.profiles_file()
SPECIES_FILE = paths.legendaries_file()

EVENT_CHOICES = ("accept", "skip")
# v6：预设自己的 stats 增加成功/失败/重开次数，物种总账继续在 species_stats。
# v5 旧记录没有结果分布，迁移后保留 runs，新增计数为 0，界面不能把它当成真实零成功。
PROFILE_VERSION = 6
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
    第三批打完没有选路，直接走向神兽，那段路上也可能遇到事件。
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
        "preset_name": "",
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
        # runs 总趟数、wins/fails 成败次数、recoveries 成功重开游戏次数、
        # shinies 出闪次数、first_run 第一次开刷日期
        "stats": {"runs": 0, "wins": 0, "fails": 0, "recoveries": 0, "tracked": 0,
                  "shinies": 0, "boss_shinies": 0, "first_run": ""},
        # 手动标记「已经刷到闪」：空 = 没标；非空 = 标记时间（YYYY-MM-DD HH:MM）。
        # 和 stats.shinies（程序自己数的出闪次数）分开，避免手动标记被自动统计覆盖。
        "shiny_mark": "",
        "notes": "",
        # 按 seed + 配置 + 实际路径学习的 UI 进度时间轴；不参与控制和统计。
        "timings": [],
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
        "wins": max(0, int(stats.get("wins") or 0)),
        "fails": max(0, int(stats.get("fails") or 0)),
        "recoveries": max(0, int(stats.get("recoveries") or 0)),
        "tracked": 1 if int(stats.get("tracked") or 0) else 0,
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
    item["timings"] = timing_mod.normalize_timings(raw.get("timings"))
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


def _zero_stats() -> dict[str, Any]:
    return {"runs": 0, "wins": 0, "fails": 0, "recoveries": 0, "tracked": 0,
            "shinies": 0, "boss_shinies": 0, "first_run": ""}


def _clean_stats(raw: Any) -> dict[str, Any]:
    st = raw if isinstance(raw, dict) else {}
    return {
        "runs": max(0, int(st.get("runs") or 0)),
        "wins": max(0, int(st.get("wins") or 0)),
        "fails": max(0, int(st.get("fails") or 0)),
        "recoveries": max(0, int(st.get("recoveries") or 0)),
        "tracked": 1 if int(st.get("tracked") or 0) else 0,
        "shinies": max(0, int(st.get("shinies") or 0)),
        "boss_shinies": max(0, int(st.get("boss_shinies") or 0)),
        "first_run": str(st.get("first_run") or ""),
    }


def _migrate_species_totals(rows: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, str]]:
    """把旧版“每个预设一份 stats/shiny_mark”汇总成按宝可梦。

    旧复制会深拷贝 stats，完全相同的四条记录只算一次；不同预设的真实
    统计相加。迁移后只把汇总值放在该物种的第一个预设上，其余预设清零，
    这样旧版界面也不会重复求和；新版界面读取 species_stats/species_marks。
    """
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        sp = str(row.get("species") or "")
        if not sp:
            continue
        g = groups.setdefault(sp, {"stats": _zero_stats(), "seen": set(), "mark": ""})
        st = _clean_stats(row.get("stats"))
        key = (st["runs"], st["wins"], st["fails"], st["recoveries"], st["tracked"],
               st["shinies"], st["boss_shinies"], st["first_run"])
        if key not in g["seen"]:
            g["seen"].add(key)
            g["stats"]["runs"] += st["runs"]
            g["stats"]["wins"] += st["wins"]
            g["stats"]["fails"] += st["fails"]
            g["stats"]["recoveries"] += st["recoveries"]
            g["stats"]["tracked"] = max(g["stats"]["tracked"], st["tracked"])
            g["stats"]["shinies"] += st["shinies"]
            g["stats"]["boss_shinies"] += st["boss_shinies"]
            fr = st["first_run"]
            if fr and (not g["stats"]["first_run"] or fr < g["stats"]["first_run"]):
                g["stats"]["first_run"] = fr
        mark = str(row.get("shiny_mark") or "").strip()
        if mark and (not g["mark"] or mark < g["mark"]):
            g["mark"] = mark
    stats = {sp: g["stats"] for sp, g in groups.items()}
    marks = {sp: g["mark"] for sp, g in groups.items() if g["mark"]}
    done = set()
    for row in rows:
        sp = str(row.get("species") or "")
        if sp not in done:
            row["stats"] = dict(stats.get(sp, _zero_stats()))
            row["shiny_mark"] = marks.get(sp, "")
            done.add(sp)
        else:
            row["stats"] = _zero_stats()
            row["shiny_mark"] = ""
    return stats, marks


def _enrich_profiles(rows: list[dict[str, Any]], stats: dict[str, Any],
                     marks: dict[str, str]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        item = copy.deepcopy(row)
        sp = str(item.get("species") or "")
        # preset_stats = 这套预设自己的累计；stats = 物种总账（右上角继续显示总趟）。
        item["preset_stats"] = _clean_stats(item.get("stats"))
        item["stats"] = _clean_stats(stats.get(sp)) if sp in stats else _zero_stats()
        item["shiny_mark"] = str(marks.get(sp) or "")
        out.append(item)
    return out


def _is_blank_profile(row: dict[str, Any]) -> bool:
    """只判断配置是否空白；统计和已闪标记属于宝可梦，不属于预设配置。"""
    if str(row.get("seed") or "").strip():
        return False
    if int(row.get("rental") or 1) != 1:
        return False
    if str(row.get("notes") or "").strip():
        return False
    base = new_profile({
        "id": int(row.get("species") or 0),
        "zh": str(row.get("name") or ""),
        "en": str(row.get("en") or ""),
    })
    for key in ("nodes", "final", "settle", "retry", "shiny"):
        if row.get(key) != base.get(key):
            return False
    return True


class ProfileStore:
    def __init__(self, path: Path = PROFILE_FILE):
        self.path = Path(path)

    def _read(self) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, str], int]:
        if not self.path.exists():
            return [], {}, {}, 0
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return [], {}, {}, 0
        rows = data.get("profiles") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            return [], {}, {}, 0
        version = int(data.get("version") or 1) if isinstance(data, dict) else 1
        rows = [r for r in rows if isinstance(r, dict)]
        stats = data.get("species_stats") if isinstance(data, dict) else {}
        marks = data.get("species_marks") if isinstance(data, dict) else {}
        if not isinstance(stats, dict):
            stats = {}
        if not isinstance(marks, dict):
            marks = {}
        return rows, stats, marks, version

    def _write(self, rows: list[dict[str, Any]], stats: dict[str, Any],
               marks: dict[str, str]) -> list[dict[str, Any]]:
        clean = [normalize(r) for r in rows]
        # 每套预设保留自己的 stats；物种总账仍保存在 species_stats。
        # shiny_mark 继续按物种保存，只写在第一个预设上兼容旧版。
        seen = set()
        for row in clean:
            sp = str(row.get("species") or "")
            if sp not in seen:
                row["shiny_mark"] = str(marks.get(sp) or "")
                seen.add(sp)
            else:
                row["shiny_mark"] = ""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({
            "version": PROFILE_VERSION,
            "profiles": clean,
            "species_stats": {str(k): _clean_stats(v) for k, v in stats.items()},
            "species_marks": {str(k): str(v) for k, v in marks.items() if str(v or "").strip()},
        }, ensure_ascii=False, indent=2)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.path)
        return clean

    def _state(self) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, str]]:
        rows, stats, marks, version = self._read()
        if not rows:
            return [], {}, {}
        if version < 3:
            _migrate_none_defaults(rows)
        clean = [normalize(r) for r in rows]
        # 迁移 v1-v3 时按旧数据重新汇总物种总账；v4 的物种总账已经独立保存，
        # 升级到 v5 时要保留它，不能重新从已清空的其他预设求和。
        need_species_migration = version < 4 or not stats
        if need_species_migration:
            stats, marks = _migrate_species_totals(clean)
        if version < PROFILE_VERSION or need_species_migration:
            try:
                backup = self.path.parent / "backups"
                backup.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.path, backup / f"profiles-v{version}-{time.strftime('%Y%m%d-%H%M%S')}.json")
            except OSError:
                pass
            self._write(clean, stats, marks)
        return clean, stats, marks

    def load(self) -> list[dict[str, Any]]:
        rows, stats, marks = self._state()
        return _enrich_profiles(rows, stats, marks)

    def save_all(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        _, stats, marks = self._state()
        # load()/get 返回的视图里 stats 是物种总账；写盘时必须还原这套预设
        # 自己的 preset_stats，否则路线库导入会把所有预设都写成物种总数。
        fixed = []
        for row in rows:
            item = copy.deepcopy(row)
            if "preset_stats" in item:
                item["stats"] = item.get("preset_stats")
            fixed.append(item)
        clean = self._write(fixed, stats, marks)
        return _enrich_profiles(clean, stats, marks)

    def upsert(self, profile: dict[str, Any]) -> list[dict[str, Any]]:
        rows, stats, marks = self._state()
        item = normalize(profile)
        old = next((r for r in rows if r["id"] == item["id"]), None)
        if old is not None:
            # 统计/标记归宝可梦管理，保存配置时不能被旧快照覆盖。
            item["stats"] = old.get("stats") or _zero_stats()
            item["shiny_mark"] = str(old.get("shiny_mark") or "")
            # 时间轴由引擎/时间轴接口维护；配置保存不能拿旧快照覆盖它。
            item["timings"] = old.get("timings") or []
        else:
            item["stats"] = _zero_stats()
            item["shiny_mark"] = ""
        item["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        for i, row in enumerate(rows):
            if row["id"] == item["id"]:
                rows[i] = item
                break
        else:
            rows.append(item)
        clean = self._write(rows, stats, marks)
        return _enrich_profiles(clean, stats, marks)

    def set_timings(self, profile_id: str, timings: list[dict[str, Any]]) -> dict[str, Any] | None:
        """只更新时间轴；不碰配置、统计或其它字段。"""
        if not profile_id:
            return None
        rows, stats, marks = self._state()
        hit = None
        clean_timings = timing_mod.normalize_timings(timings)
        for row in rows:
            if row["id"] == profile_id:
                row["timings"] = clean_timings
                row["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
                hit = row
                break
        if hit is None:
            return None
        clean = self._write(rows, stats, marks)
        enriched = _enrich_profiles(clean, stats, marks)
        return next((r for r in enriched if r["id"] == profile_id), None)

    def delete(self, profile_id: str) -> list[dict[str, Any]]:
        rows, stats, marks = self._state()
        rows = [r for r in rows if r["id"] != profile_id]
        clean = self._write(rows, stats, marks)
        return _enrich_profiles(clean, stats, marks)

    def bump_stats(self, profile_id: str, runs: int = 0, shinies: int = 0,
                   boss_shinies: int = 0, wins: int = 0, fails: int = 0,
                   recoveries: int = 0) -> dict[str, Any] | None:
        """给某只神兽记一笔账；成功/失败/重开只累加到当前这套预设自己的账本。

        直接写盘：刷闪是几小时的长跑，程序被强杀时不能把计数丢掉。
        """
        if not profile_id:
            return None
        rows, stats, marks = self._state()
        hit = None
        for row in rows:
            if row["id"] != profile_id:
                continue
            sp = str(row.get("species") or "")
            st = _clean_stats(stats.get(sp))
            st["runs"] = max(0, int(st.get("runs") or 0) + int(runs))
            st["wins"] = max(0, int(st.get("wins") or 0) + int(wins))
            st["fails"] = max(0, int(st.get("fails") or 0) + int(fails))
            st["recoveries"] = max(0, int(st.get("recoveries") or 0) + int(recoveries))
            st["tracked"] = max(st["tracked"], 1 if (wins or fails or recoveries) else 0)
            st["shinies"] = max(0, int(st.get("shinies") or 0) + int(shinies))
            st["boss_shinies"] = max(0, int(st.get("boss_shinies") or 0) + int(boss_shinies))
            if runs and not st.get("first_run"):
                st["first_run"] = time.strftime("%Y-%m-%d")
            stats[sp] = st
            # 同一笔账也记到当前预设自己的累计里；其他预设不受影响。
            row_st = _clean_stats(row.get("stats"))
            row_st["runs"] = max(0, int(row_st.get("runs") or 0) + int(runs))
            row_st["wins"] = max(0, int(row_st.get("wins") or 0) + int(wins))
            row_st["fails"] = max(0, int(row_st.get("fails") or 0) + int(fails))
            row_st["recoveries"] = max(0, int(row_st.get("recoveries") or 0) + int(recoveries))
            row_st["tracked"] = max(row_st["tracked"], 1 if (wins or fails or recoveries) else 0)
            row_st["shinies"] = max(0, int(row_st.get("shinies") or 0) + int(shinies))
            row_st["boss_shinies"] = max(0, int(row_st.get("boss_shinies") or 0)
                                        + int(boss_shinies))
            if runs and not row_st.get("first_run"):
                row_st["first_run"] = time.strftime("%Y-%m-%d")
            row["stats"] = row_st
            row["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
            hit = row
            break
        if hit is None:
            return None
        clean = self._write(rows, stats, marks)
        enriched = _enrich_profiles(clean, stats, marks)
        return next((r for r in enriched if r["id"] == profile_id), None)

    def set_mark(self, profile_id: str, mark: str) -> dict[str, Any] | None:
        rows, stats, marks = self._state()
        hit = next((r for r in rows if r["id"] == profile_id), None)
        if hit is None:
            return None
        sp = str(hit.get("species") or "")
        value = str(mark or "").strip()[:19]
        if value:
            marks[sp] = value
        else:
            marks.pop(sp, None)
        hit["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        clean = self._write(rows, stats, marks)
        enriched = _enrich_profiles(clean, stats, marks)
        return next((r for r in enriched if r["id"] == profile_id), None)

    def rename(self, profile_id: str, preset_name: str) -> dict[str, Any] | None:
        rows, stats, marks = self._state()
        hit = next((r for r in rows if r["id"] == profile_id), None)
        if hit is None:
            return None
        hit["preset_name"] = str(preset_name or "").strip()[:60]
        hit["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        clean = self._write(rows, stats, marks)
        enriched = _enrich_profiles(clean, stats, marks)
        row = next((r for r in enriched if r["id"] == profile_id), None)
        return {"profile": row, "profiles": enriched} if row else None

    def replace(self, profile_id: str, patch: dict[str, Any]) -> list[dict[str, Any]]:
        rows, stats, marks = self._state()
        for i, row in enumerate(rows):
            if row["id"] == profile_id:
                merged = {**row, **patch, "id": profile_id}
                merged["stats"] = row.get("stats") or _zero_stats()
                merged["shiny_mark"] = row.get("shiny_mark") or ""
                rows[i] = normalize(merged)
                break
        clean = self._write(rows, stats, marks)
        return _enrich_profiles(clean, stats, marks)

    def paste(self, source: dict[str, Any], target_id: str, source_name: str = "") -> dict[str, Any]:
        """把 source 的配置粘贴到 target 宝可梦。

        目标当前预设是空白时覆盖它；否则新建「粘贴配置」。统计/已闪标记
        始终按宝可梦，不随配置复制。"""
        rows, stats, marks = self._state()
        idx = next((i for i, r in enumerate(rows) if r["id"] == target_id), None)
        if idx is None:
            return {"ok": False, "error": "找不到目标预设"}
        target = rows[idx]
        src = normalize(source)
        blank = _is_blank_profile(target)
        if blank:
            item = copy.deepcopy(target)
            overwritten = True
        else:
            item = new_profile({
                "id": int(target.get("species") or 0),
                "zh": str(target.get("name") or ""),
                "en": str(target.get("en") or ""),
            })
            item["enabled"] = False
            overwritten = False
        for key in ("seed", "rental", "nodes", "final", "settle", "retry", "shiny"):
            item[key] = copy.deepcopy(src.get(key))
        item["preset_name"] = "粘贴配置"
        item["route_id"] = ""
        item["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        label = str(source_name or src.get("name") or "").strip() or "未知宝可梦"
        item["notes"] = (
            f"此配置来自「{label}」。\n"
            "招式、用球和抓后设置按源配置复制，保存前请确认适合目标宝可梦。"
        )
        if not overwritten:
            item["stats"] = _zero_stats()
            item["shiny_mark"] = ""
        if overwritten:
            rows[idx] = item
        else:
            rows.append(item)
        clean = self._write(rows, stats, marks)
        return {
            "ok": True,
            "id": item["id"],
            "overwritten": overwritten,
            "profiles": _enrich_profiles(clean, stats, marks),
        }

    def ensure_species(self) -> list[dict[str, Any]]:
        """补齐 legendaries.json 里还没有方案的神兽，新条目默认停用，避免误跑。"""
        rows, stats, marks = self._state()
        have = {int(r["species"]) for r in rows}
        for species in species_table():
            if int(species["id"]) in have:
                continue
            item = new_profile(species)
            item["enabled"] = False
            rows.append(item)
        clean = self._write(rows, stats, marks)
        return sorted(_enrich_profiles(clean, stats, marks), key=lambda r: int(r["species"]))
