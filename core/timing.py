# -*- coding: utf-8 -*-
"""按 seed + 配置 + 实际路径学习极巨大冒险的时间轴。

这里只负责保存和计算，不参与按键/识别决策。时间轴只用来让界面进度条
更平滑、更接近实际节奏；它不是安全检查的一部分。
"""
from __future__ import annotations

import copy
import hashlib
import json
import statistics
import time
from typing import Any

SCHEMA = 1
# 时间学习不再截断历史样本：每次都把新的完整样本追加进去，并用全部历史重算中位数。
# 早先只保留最近 7 次，导致「已学习 N 次」一直停在 7 且看不到更早的具体时间。
MAX_SAMPLES = None
MAX_TIMINGS = 16         # 每个预设最多保留 16 条不同 seed/配置/路径

# 不影响路线耗时的可变字段，不能算进配置指纹。
_CFG_IGNORE = {
    "id", "name", "preset_name", "en", "enabled", "seed", "species",
    "stats", "shiny_mark", "notes", "updated", "route_id",
    "timings", "timing",
}


def normalize_seed(seed: Any) -> str:
    s = str(seed or "").strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    return s.upper()


def config_fingerprint(profile: dict[str, Any]) -> str:
    """稳定配置指纹：改统计/备注/预设名不会让时间轴失效。"""
    data = {k: v for k, v in (profile or {}).items() if k not in _CFG_IGNORE}
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _norm_ops(ops: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not isinstance(ops, list):
        return out
    for row in ops[:2000]:
        if isinstance(row, str):
            op_id = row.strip()
            label = op_id
        elif isinstance(row, dict):
            op_id = str(row.get("id") or "").strip()
            label = str(row.get("label") or op_id).strip()
        else:
            continue
        if not op_id:
            continue
        out.append({"id": op_id[:160], "label": label[:160]})
    return out


def path_fingerprint(ops: list[dict[str, Any]]) -> str:
    raw = "\n".join(str(o.get("id") or "") for o in ops)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    return float(statistics.median(values))


def _rebuild(item: dict[str, Any]) -> dict[str, Any] | None:
    ops = _norm_ops(item.get("ops"))
    if len(ops) < 2:
        return None
    samples: list[dict[str, Any]] = []
    raw_samples = item.get("samples") if isinstance(item.get("samples"), list) else []
    for raw in raw_samples:
        if not isinstance(raw, dict):
            continue
        times = raw.get("times") if isinstance(raw.get("times"), list) else []
        if len(times) != len(ops):
            continue
        try:
            ts = [max(0.0, float(x)) for x in times]
            total = max(ts[-1], float(raw.get("total") or ts[-1]))
        except (TypeError, ValueError):
            continue
        if any(ts[i] < ts[i - 1] - 0.05 for i in range(1, len(ts))):
            continue
        ts[-1] = max(ts[-1], total)
        samples.append({"total": total, "times": ts})
    if not samples:
        return None
    total_s = _median([s["total"] for s in samples])
    times = [_median([s["times"][i] for s in samples]) for i in range(len(ops))]
    # 起点必须是 0，终点必须等于中位总时长。
    times[0] = 0.0
    times[-1] = total_s
    for i in range(1, len(times)):
        times[i] = max(times[i], times[i - 1])
    checkpoints: list[dict[str, Any]] = []
    for i, op in enumerate(ops):
        at = times[i]
        pct = 100.0 if i == len(ops) - 1 else (at / total_s * 100.0 if total_s > 0 else 0.0)
        checkpoints.append({
            "id": op["id"],
            "label": op["label"],
            "at": round(at, 3),
            "pct": round(max(0.0, min(100.0, pct)), 2),
        })
    return {
        "schema": SCHEMA,
        "seed": normalize_seed(item.get("seed")),
        "config": str(item.get("config") or "")[:32],
        "path": path_fingerprint(ops),
        "ops": ops,
        "samples": samples,
        "total_s": round(total_s, 3),
        "checkpoints": checkpoints,
        "updated": str(item.get("updated") or time.strftime("%Y-%m-%d %H:%M:%S")),
    }


def normalize_timings(raw: Any) -> list[dict[str, Any]]:
    """把 profiles.json / 导出文件里的时间轴清洗成可用列表。"""
    try:
        out: list[dict[str, Any]] = []
        if not isinstance(raw, list):
            return out
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                clean = _rebuild(item)
            except Exception:  # noqa: BLE001
                continue
            if clean:
                out.append(clean)
        return out[-MAX_TIMINGS:]
    except Exception:  # noqa: BLE001
        # 损坏的时间轴绝不能影响方案读取/保存。
        return []


def add_sample(timings: list[dict[str, Any]], sample: dict[str, Any],
               seed: Any, config: str) -> list[dict[str, Any]]:
    """加入一次完整、非带走、非失败、非异常的正常样本。"""
    ops = _norm_ops(sample.get("ops"))
    times = sample.get("times") if isinstance(sample.get("times"), list) else []
    if len(ops) < 2 or len(times) != len(ops):
        return normalize_timings(timings)
    try:
        ts = [max(0.0, float(x)) for x in times]
        total = max(ts[-1], float(sample.get("total") or ts[-1]))
    except (TypeError, ValueError):
        return normalize_timings(timings)
    if any(ts[i] < ts[i - 1] - 0.05 for i in range(1, len(ts))):
        return normalize_timings(timings)
    ts[-1] = max(ts[-1], total)
    path = path_fingerprint(ops)
    rows = normalize_timings(timings)
    found = None
    for row in rows:
        if (row.get("seed") == normalize_seed(seed)
                and row.get("config") == config
                and row.get("path") == path
                and [o["id"] for o in row.get("ops", [])] == [o["id"] for o in ops]):
            found = row
            break
    raw = copy.deepcopy(found) if found else {
        "seed": normalize_seed(seed),
        "config": config,
        "ops": ops,
        "samples": [],
    }
    raw.setdefault("samples", []).append({"total": total, "times": ts})
    # 全部样本都保留；下次学习时和之前的所有具体用时一起重新计算。
    raw["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    rebuilt = _rebuild(raw)
    if rebuilt is None:
        return rows
    if found is not None:
        rows = [x for x in rows if x is not found]
    rows.append(rebuilt)
    rows.sort(key=lambda x: str(x.get("updated") or ""), reverse=True)
    return rows[:MAX_TIMINGS]


def select_plan(timings: Any, seed: Any, config: str) -> dict[str, Any] | None:
    """当前 seed/配置下，选样本最多的时间轴。路径是否一致由引擎逐操作校验。"""
    cands = [
        x for x in normalize_timings(timings)
        if x.get("seed") == normalize_seed(seed) and x.get("config") == config
    ]
    if not cands:
        return None
    cands.sort(key=lambda x: (len(x.get("samples") or []), str(x.get("updated") or "")), reverse=True)
    return copy.deepcopy(cands[0])


def plan_prefix_ok(plan: dict[str, Any] | None, ops: list[dict[str, Any]]) -> bool:
    """当前操作序列还是不是时间轴的前缀；一旦事件/路线不一样就失效。"""
    if not plan:
        return False
    p_ops = plan.get("ops") if isinstance(plan.get("ops"), list) else []
    if len(ops) > len(p_ops):
        return False
    for i, op in enumerate(ops):
        if str(p_ops[i].get("id") or "") != str(op.get("id") or ""):
            return False
    return True


def progress_pct(plan: dict[str, Any] | None, ops: list[dict[str, Any]],
                 now_elapsed: float, last_elapsed: float, finished: bool = False) -> float | None:
    """按上一检查点和下一预期检查点平滑插值；不匹配返回 None。

    - 已经到达的检查点采用时间轴百分比；
    - 到下一检查点之间按预计时间前进；
    - 如果这一小段比预计快，下一次会显示得更慢；慢了则更快。
    """
    if finished:
        return 100.0
    if not plan_prefix_ok(plan, ops):
        return None
    cps = plan.get("checkpoints") if isinstance(plan.get("checkpoints"), list) else []
    idx = len(ops) - 1
    if idx < 0 or idx >= len(cps):
        return None
    base = float(cps[idx].get("pct") or 0.0)
    if idx >= len(cps) - 1:
        return round(base, 1)
    nxt = cps[idx + 1]
    next_at = float(nxt.get("at") or 0.0)
    denom = next_at - float(last_elapsed or 0.0)
    if denom <= 0.05:
        frac = 0.98 if now_elapsed >= last_elapsed else 0.0
    else:
        frac = (float(now_elapsed) - float(last_elapsed)) / denom
        frac = max(0.0, min(0.98, frac))
    return round(base + frac * (float(nxt.get("pct") or 0.0) - base), 1)
