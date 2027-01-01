"""v0.4.14-v12：编辑/保存/粘贴另一只宝可梦的方案，不得替换运行中的方案或显示身份。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.profiles import ProfileStore, new_profile  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class ProfileEditIsolationTests(unittest.TestCase):
    def test_saving_or_pasting_reshiram_never_mutates_running_latios_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = ProfileStore(Path(td) / "profiles.json")
            latios = new_profile({"id": 381, "zh": "拉帝欧斯", "en": "Latios"})
            latios.update({"id": "sp381-running", "seed": "479DFFB2738C1B9B", "preset_name": "运行中"})
            reshiram = new_profile({"id": 643, "zh": "莱希拉姆", "en": "Reshiram"})
            reshiram.update({"id": "sp643-editing", "seed": "8A6D76BA105B7DA3", "preset_name": "岩石大队"})
            store.upsert(latios)
            store.upsert(reshiram)
            # 与Api.engine_start一致：运行线程拿到的是独立快照，不是store后续返回的dict。
            engine_profile = next(x for x in store.load() if x["id"] == "sp381-running")
            before = (engine_profile["seed"], engine_profile["preset_name"], engine_profile["species"])
            # 用户编辑并保存另一只：只应更新store里的莱希拉姆。
            edit = next(x for x in store.load() if x["id"] == "sp643-editing")
            edit["seed"] = "NEWSEED12345678"
            edit["nodes"][0]["route"] = 3
            store.upsert(edit)
            self.assertEqual((engine_profile["seed"], engine_profile["preset_name"], engine_profile["species"]), before)
            # 把源配置粘贴给莱希拉姆，也不能改运行快照。
            r = store.paste(engine_profile, "sp643-editing", "拉帝欧斯")
            self.assertTrue(r["ok"])
            self.assertEqual((engine_profile["seed"], engine_profile["preset_name"], engine_profile["species"]), before)
            saved = next(x for x in store.load() if x["id"] == "sp381-running")
            self.assertEqual(saved["seed"], "479DFFB2738C1B9B")
            self.assertEqual(engine_profile["name"], "拉帝欧斯")

    def test_runtime_identity_is_separate_and_paste_no_longer_switches_active(self) -> None:
        backend = (ROOT / "app.py").read_text(encoding="utf-8-sig")
        self.assertIn('"run_profile": run_profile', backend)
        js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function shownProfile(s)", js)
        self.assertIn("if ((state.engine || {}).running && rp && rp.id) return rp;", js)
        self.assertIn("const mon = shownProfile(s);", js)
        # 运行中不能通过选卡/配置设为当前/删除当前上阵来换任务身份。
        pick = js[js.index("function pickProfile(id)"):js.index("/* 手动标记「已刷到闪」")]
        self.assertIn("任务正在运行，不能切换当前上阵", pick)
        self.assertIn("return false;", pick)
        delete_part = js[js.index('$("#btnPresetDel").addEventListener'):js.index("/* 导入：支持单个 profile")]
        self.assertIn("任务正在运行，不能删除当前上阵的预设", delete_part)
        # 粘贴只切编辑页，不再改当前上阵和localStorage。
        paste = js[js.index("async function pasteCurrentConfig()"):js.index('if ($("#btnPresetDup"))')]
        self.assertNotIn("S.currentId =", paste)
        self.assertNotIn('setItem("gd_active"', paste)
        self.assertIn("S.editingId = saved.id;", paste)

    def test_route_set_target_never_claims_success_while_running(self) -> None:
        js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn('if (useCurrent && ((S.state || {}).engine || {}).running)', js)
        self.assertIn('data-route-do="use"${running ? " disabled" : ""}', js)
        self.assertIn("const picked = pickProfile(fresh[0].id);", js)
        self.assertIn("if (picked === false)", js)


if __name__ == "__main__":
    unittest.main()
