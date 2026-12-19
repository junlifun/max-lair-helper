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
MAX_SAMPLES = 7          # 每个路线只保留最近 7 次正常样本，超过时删除最早的
MAX_TIMINGS = 16         # 每个预设最多保留 16 条不同 seed/配置/路径
STAGE_KEYS = ("prep", "stage1", "stage2", "stage3", "final")
STAGE_LABELS = {
    "prep": "阶段1前准备",
    "stage1": "阶段1",
    "stage2": "阶段2",
    "stage3": "阶段3",
    "final": "最终段",
}
STAGE_MODEL_KIND = "stage-totals-v2"
MAX_STAGE_SAMPLES = 40    # 跨 seed/路线/事件共享的最近 40 次正常样本

# 不影响路线耗时的可变字段，不能算进配置指纹。
_CFG_IGNORE = {
    "id", "name", "preset_name", "en", "enabled", "seed", "species",
    "stats", "preset_stats", "shiny_mark", "notes", "updated", "route_id",
    "timings", "timing", "timing_stats",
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
    for raw in (item.get("samples") if isinstance(item.get("samples"), list) else [])[-MAX_SAMPLES:]:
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


def _op_group(op_id: Any) -> int:
    """把操作 ID 归到开始..结束的五个时段：0准备 1阶段1 2阶段2 3阶段3 4最终段 5结束。"""
    s = str(op_id or "").strip().lower()
    if s.startswith("finish."):
        return 5
    if s.startswith("final") or s.startswith("boss"):
        return 4
    for n in (1, 2, 3):
        if s.startswith(f"b{n}"):
            return n
    return 0


def stage_durations(ops: Any, times: Any) -> dict[str, float] | None:
    """由一次完整样本的操作时间换算五个时段耗时；缺少阶段边界就返回 None。"""
    clean = _norm_ops(ops)
    if len(clean) < 2 or not isinstance(times, (list, tuple)) or len(times) != len(clean):
        return None
    try:
        ts = [max(0.0, float(x)) for x in times]
    except (TypeError, ValueError):
        return None
    if any(ts[i] < ts[i - 1] - 0.05 for i in range(1, len(ts))):
        return None
    groups = [_op_group(o.get("id")) for o in clean]
    if not groups or groups[0] != 0 or groups[-1] != 5:
        return None
    starts: dict[int, float] = {}
    for i, g in enumerate(groups):
        if 0 <= g < 5 and g not in starts:
            starts[g] = ts[i]
    if any(k not in starts for k in range(5)):
        return None
    total = ts[-1]
    if total <= 0.5:
        return None
    starts[0] = ts[0]
    out: dict[str, float] = {}
    for i, key in enumerate(STAGE_KEYS):
        start = starts[i]
        end = starts[i + 1] if i < 4 else total
        dur = float(end - start)
        if dur < -0.05:
            return None
        out[key] = round(max(0.0, dur), 3)
    # 用相邻边界相减应恰好覆盖整趟；数据损坏/时间跳变则弃用。
    if abs(sum(out.values()) - total) > max(1.0, total * 0.02):
        return None
    return out


def _rebuild_stage_item(item: dict[str, Any]) -> dict[str, Any] | None:
    """清洗跨路线的阶段耗时样本，不绑定 seed/配置/精确操作路径。"""
    samples: list[dict[str, Any]] = []
    raw_samples = item.get("samples") if isinstance(item.get("samples"), list) else []
    for raw in raw_samples[-MAX_STAGE_SAMPLES:]:
        if not isinstance(raw, dict) or not isinstance(raw.get("stages"), dict):
            continue
        try:
            stages = {k: max(0.0, float(raw["stages"][k])) for k in STAGE_KEYS}
            total = sum(stages.values())
        except (KeyError, TypeError, ValueError):
            continue
        if total <= 0.5:
            continue
        samples.append({"stages": {k: round(stages[k], 3) for k in STAGE_KEYS},
                        "total": round(total, 3)})
    if not samples:
        return None
    return {
        "kind": STAGE_MODEL_KIND,
        "version": 1,
        "samples": samples,
        "updated": str(item.get("updated") or time.strftime("%Y-%m-%d %H:%M:%S")),
    }


def normalize_timings(raw: Any) -> list[dict[str, Any]]:
    """把 profiles.json / 导出文件里的旧路径时间轴和新阶段累计记录清洗成可用列表。"""
    try:
        legacy: list[dict[str, Any]] = []
        stage_item: dict[str, Any] | None = None
        if not isinstance(raw, list):
            return []
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                if item.get("kind") == STAGE_MODEL_KIND:
                    clean_stage = _rebuild_stage_item(item)
                    if clean_stage:
                        stage_item = clean_stage
                    continue
                clean = _rebuild(item)
            except Exception:  # noqa: BLE001
                continue
            if clean:
                legacy.append(clean)
        out = legacy[-MAX_TIMINGS:]
        if stage_item:
            out.insert(0, stage_item)
        return out
    except Exception:  # noqa: BLE001
        # 损坏的时间轴绝不能影响方案读取/保存。
        return []


def _legacy_stage_samples(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        if row.get("kind") == STAGE_MODEL_KIND:
            continue
        ops = row.get("ops") or []
        for sample in row.get("samples") or []:
            durations = stage_durations(ops, sample.get("times") or [])
            if durations:
                out.append({"stages": durations, "total": round(sum(durations.values()), 3)})
    return out[-MAX_STAGE_SAMPLES:]


def stage_model(timings: Any) -> dict[str, Any] | None:
    """返回跨重启可用的阶段中位数模型；旧路径样本在无新聚合记录时自动换算。"""
    rows = normalize_timings(timings)
    stored = next((r for r in rows if r.get("kind") == STAGE_MODEL_KIND), None)
    samples = list(stored.get("samples") or []) if stored else _legacy_stage_samples(rows)
    if not samples:
        return None
    stages = {k: round(_median([float(s["stages"][k]) for s in samples]), 3) for k in STAGE_KEYS}
    total = round(sum(stages.values()), 3)
    if total <= 0.5:
        return None
    return {
        "stages": stages,
        "total_s": total,
        "samples": len(samples),
        "updated": str((stored or {}).get("updated") or ""),
    }


def add_stage_sample(timings: Any, ops: Any, times: Any) -> list[dict[str, Any]]:
    """追加一趟正常样本到跨路径阶段统计（上限 40，中位数自动抗单次异常）。"""
    rows = normalize_timings(timings)
    durations = stage_durations(ops, times)
    if not durations:
        return rows
    stored = next((r for r in rows if r.get("kind") == STAGE_MODEL_KIND), None)
    legacy = [r for r in rows if r.get("kind") != STAGE_MODEL_KIND]
    # 第一次写新格式时把旧路径样本也迁入，之后以聚合记录为准，防止新老重复计数。
    samples = list(stored.get("samples") or []) if stored else _legacy_stage_samples(legacy)
    samples.append({"stages": durations, "total": round(sum(durations.values()), 3)})
    item = {
        "kind": STAGE_MODEL_KIND,
        "version": 1,
        "samples": samples[-MAX_STAGE_SAMPLES:],
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    return [item] + legacy[:MAX_TIMINGS]


def stage_progress_pct(model: dict[str, Any], ops: Any, times: Any, now_elapsed: float,
                       finished: bool = False) -> float | None:
    """用历史阶段中位数给当前路径推进度；不要求随机事件/具体路线一致。"""
    if finished:
        return 100.0
    if not isinstance(model, dict):
        return None
    stages = model.get("stages") if isinstance(model.get("stages"), dict) else {}
    try:
        durs = [max(0.0, float(stages.get(k) or 0.0)) for k in STAGE_KEYS]
    except (TypeError, ValueError):
        return None
    total = sum(durs)
    if total <= 0.5:
        return None
    clean = _norm_ops(ops)
    if not clean or not isinstance(times, (list, tuple)) or len(times) != len(clean):
        return None
    groups = [_op_group(o.get("id")) for o in clean]
    g = groups[-1]
    if g >= 5:
        return 100.0
    # 当前阶段第一项操作的相对时间 = 本阶段起点；start 固定为 0。
    first = next((i for i, x in enumerate(groups) if x == g), 0)
    try:
        start_at = 0.0 if g == 0 else max(0.0, float(times[first]))
    except (IndexError, TypeError, ValueError):
        return None
    before = sum(durs[:g])
    frac = max(0.0, min(0.98, (float(now_elapsed) - start_at) / max(0.05, durs[g])))
    return round(min(99.0, (before + frac * durs[g]) / total * 100.0), 1)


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
    all_rows = normalize_timings(timings)
    stage_rows = [x for x in all_rows if x.get("kind") == STAGE_MODEL_KIND][:1]
    rows = [x for x in all_rows if x.get("kind") != STAGE_MODEL_KIND]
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
    raw["samples"] = raw["samples"][-MAX_SAMPLES:]
    raw["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    rebuilt = _rebuild(raw)
    if rebuilt is None:
        return rows
    if found is not None:
        rows = [x for x in rows if x is not found]
    rows.append(rebuilt)
    rows.sort(key=lambda x: str(x.get("updated") or ""), reverse=True)
    return stage_rows + rows[:MAX_TIMINGS]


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
