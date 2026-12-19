# -*- coding: utf-8 -*-
"""跨重启耗时学习：稳定指纹、阶段换算、历史迁移与持续累计。"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import timing


def _ops_times(stage1=45.0, stage2=45.0, stage3=50.0, final=40.0, prep=15.0):
    ops = [
        ("start", 0.0), ("prep.room", 5.0), ("prep.rental", 10.0),
        ("b1.route.1", prep), ("b1.battle", prep + stage1 * 0.5),
        ("b1.capture", prep + stage1),
        ("b2.route.1", prep + stage1), ("b2.battle", prep + stage1 + stage2 * 0.5),
        ("b2.capture", prep + stage1 + stage2),
        ("b3.route.1", prep + stage1 + stage2),
        ("b3.battle", prep + stage1 + stage2 + stage3 * 0.5),
        ("b3.capture", prep + stage1 + stage2 + stage3),
        ("final.battle", prep + stage1 + stage2 + stage3),
        ("final.capture", prep + stage1 + stage2 + stage3 + final * 0.5),
        ("finish.leave", prep + stage1 + stage2 + stage3 + final),
    ]
    return ([{"id": k, "label": k} for k, _ in ops], [t for _, t in ops])


class TimingHistoryTests(unittest.TestCase):
    def test_config_fingerprint_ignores_stats_and_other_mutable_view_fields(self):
        p = {
            "id": "sp250-757e16", "name": "凤王", "seed": "ABC",
            "enabled": True, "nodes": [{"route": 1, "move": 2}],
            "stats": {"runs": 0}, "preset_stats": {"runs": 70, "shinies": 0},
            "notes": "a", "updated": "old", "timings": [],
        }
        h = timing.config_fingerprint(p)
        q = copy.deepcopy(p)
        q["stats"] = {"runs": 86}
        q["preset_stats"] = {"runs": 86, "shinies": 2, "boss_shinies": 1}
        q["name"] = "改名"; q["enabled"] = False; q["notes"] = "b"; q["updated"] = "new"
        q["timings"] = [{"irrelevant": True}]
        self.assertEqual(timing.config_fingerprint(q), h)
        q["nodes"][0]["move"] = 3
        self.assertNotEqual(timing.config_fingerprint(q), h, "真正改变招式策略仍要区分")

    def test_stage_durations_cover_full_trip_and_leave_events_inside_stages(self):
        ops, times = _ops_times(stage1=45, stage2=50, stage3=60, final=70, prep=12)
        d = timing.stage_durations(ops, times)
        self.assertEqual(d, {"prep": 12.0, "stage1": 45.0, "stage2": 50.0,
                             "stage3": 60.0, "final": 70.0})
        self.assertAlmostEqual(sum(d.values()), times[-1])
        bad = [{"id": "start", "label": "开始"}, {"id": "finish.leave", "label": "结束"}]
        self.assertIsNone(timing.stage_durations(bad, [0.0, 100.0]))

    def test_stage_samples_persist_json_roundtrip_and_use_median(self):
        ops, times = _ops_times(stage1=45, stage2=50, stage3=60, final=70, prep=12)
        rows = []
        for factor in (1.0, 1.02, 0.98, 4.0):
            rows = timing.add_stage_sample(rows, ops, [x * factor for x in times])
        self.assertEqual(len(rows), 1)
        persisted = json.loads(json.dumps(rows, ensure_ascii=False))
        model = timing.stage_model(persisted)
        self.assertIsNotNone(model)
        self.assertEqual(model["samples"], 4)
        # 最后一次是明显异常慢样本，中位数不能被它带偏。
        self.assertAlmostEqual(model["stages"]["stage1"], 45 * 1.0, delta=0.6)
        self.assertLess(model["total_s"], times[-1] * 1.5)

    def test_legacy_path_samples_migrate_even_when_seed_and_config_do_not_match(self):
        ops, times = _ops_times(stage1=40, stage2=44, stage3=48, final=50, prep=10)
        sample = {"ops": ops, "times": times, "total": times[-1]}
        rows = timing.add_sample([], sample, "OLDSEED", "old-config-with-preset-stats")
        self.assertIsNone(timing.select_plan(rows, "NEWSEED", "new-stable-config"))
        model = timing.stage_model(rows)
        self.assertIsNotNone(model, "旧路径样本必须可换算为阶段历史")
        self.assertEqual(model["samples"], 1)
        # 下一趟的正常样本追加后仍然保留旧样本数量；序列化后继续可读。
        rows2 = timing.add_stage_sample(rows, ops, [x * 1.1 for x in times])
        model2 = timing.stage_model(json.loads(json.dumps(rows2, ensure_ascii=False)))
        self.assertEqual(model2["samples"], 2)
        self.assertGreater(model2["total_s"], model["total_s"])
        # 再次更新精确路线时必须保留阶段汇总记录。
        rows3 = timing.add_sample(rows2, {"ops": ops, "times": [x * 1.1 for x in times],
                                         "total": times[-1] * 1.1}, "OLDSEED",
                                  "old-config-with-preset-stats")
        self.assertEqual(len([r for r in rows3 if r.get("kind") == timing.STAGE_MODEL_KIND]), 1)
        self.assertEqual(timing.stage_model(rows3)["samples"], 2)

    def test_stage_model_progress_works_on_novel_event_path(self):
        model = {"stages": {"prep": 10, "stage1": 20, "stage2": 30, "stage3": 40, "final": 50},
                 "total_s": 150, "samples": 5}
        # 新路径有额外随机事件 ID，但仍是同一阶段，不能因此退回粗估。
        ops = [{"id": "start"}, {"id": "b1.route.1"}, {"id": "b1.event.树果"},
               {"id": "b2.route.2"}]
        self.assertAlmostEqual(timing.stage_progress_pct(model, ops[:1], [0], 5.0), 3.3, delta=0.2)
        self.assertAlmostEqual(timing.stage_progress_pct(model, ops[:2], [0, 10], 15.0), 10.0, delta=0.2)
        self.assertAlmostEqual(timing.stage_progress_pct(model, ops, [0, 10, 15, 50], 60.0), 26.7, delta=0.2)
        self.assertEqual(timing.stage_progress_pct(model, ops, [0, 10, 15, 50], 999.0, True), 100.0)

    def test_stage_model_limits_history_and_survives_corrupt_rows(self):
        ops, times = _ops_times()
        row = {"kind": timing.STAGE_MODEL_KIND, "version": 1, "updated": "x",
               "samples": [{"stages": {k: 10.0 for k in timing.STAGE_KEYS}, "total": 50.0}] * 99}
        rows = timing.normalize_timings([row, {"broken": True}, dict(row, kind="garbage")])
        kept = [r for r in rows if r.get("kind") == timing.STAGE_MODEL_KIND]
        self.assertEqual(len(kept), 1)
        self.assertEqual(len(kept[0]["samples"]), timing.MAX_STAGE_SAMPLES)
        self.assertEqual(timing.stage_model(rows)["samples"], timing.MAX_STAGE_SAMPLES)


if __name__ == "__main__":
    unittest.main(verbosity=2)
