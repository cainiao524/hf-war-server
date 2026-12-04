"""敌人变种 effects grouped by race in the admin catalog (admin.load_catalog) and ordered in the panel."""

import json
import pathlib
import re
import shutil
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import admin  # noqa: E402
import server  # noqa: E402

EXPECTED = {
    "虫族": [1243, 1245, 1244, 1386, 1303, 1310, 1306, 1309, 1307, 1308, 1430, 1431, 1434, 1433],
    "机器人": [1202, 1203, 1248, 1249, 1355, 1357, 1359, 1360, 1361],
    "光能者": [1269, 1373, 1374, 1375, 1377, 1378, 1380, 1379, 1402, 1403, 1413, 1414],
    "通用/未归类": [1401, 1400],
}


class VariantRaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        defs = server.load_definitions(ROOT / "data", [])
        cls.cat = admin.load_catalog(ROOT / "data", defs)

    def test_every_variant_has_a_race_group(self):
        variants = [e for e in self.cat if e["group"].startswith("敌人变种")]
        self.assertEqual(len(variants), 37)
        self.assertTrue(all(e["group"] == "敌人变种 · " + e["race"] for e in variants))
        self.assertFalse(any(e["group"] == "敌人变种" for e in self.cat))

    def test_grouping_and_order(self):
        variants = sorted((e for e in self.cat if e.get("race")), key=lambda e: (e["groupSort"], e["sort"]))
        got: dict = {}
        for e in variants:
            got.setdefault(e["race"], []).append(e["id"])
        self.assertEqual(list(got), list(admin.VARIANT_RACES))
        self.assertEqual(got, EXPECTED)

    def test_other_groups_untouched(self):
        cat = {e["id"]: e for e in self.cat}
        if 1406 in cat:
            self.assertEqual(cat[1406]["group"], "寂域")
            self.assertNotIn("race", cat[1406])

    def test_race_words_rule(self):
        self.assertEqual(admin.variant_race(1, {"community_desc": "A strain of Terminids"}), "虫族")
        self.assertEqual(admin.variant_race(1, {"community_desc": "Cyborgs ... Automaton"}), "机器人")
        self.assertEqual(admin.variant_race(1, {"community_desc": "Terminids and Automatons"}), "通用/未归类")
        self.assertEqual(admin.variant_race(1, {}), "通用/未归类")


@unittest.skipIf(shutil.which("node") is None, "node not installed")
class PanelOrder(unittest.TestCase):
    def test_picker_sorts_by_group_sort_then_pair(self):
        js = (ROOT / "admin" / "app.js").read_text(encoding="utf-8")
        start = js.index("const gKey = ")
        end = js.index("function fillPickerFilters()")
        effects = [
            {"id": 1430, "group": "敌人变种 · 虫族", "groupSort": "敌人变种 0", "sort": 14300},
            {"id": 1202, "group": "敌人变种 · 机器人", "groupSort": "敌人变种 1", "sort": 12020},
            {"id": 1413, "group": "敌人变种 · 光能者", "groupSort": "敌人变种 2", "sort": 14130},
            {"id": 1401, "group": "敌人变种 · 通用/未归类", "groupSort": "敌人变种 3", "sort": 14000},
            {"id": 1433, "group": "敌人变种 · 虫族", "groupSort": "敌人变种 0", "sort": 14331},
            {"id": 1434, "group": "敌人变种 · 虫族", "groupSort": "敌人变种 0", "sort": 14330},
            {"id": 1406, "group": "寂域"},
        ]
        src = js[start:end] + f"""
const list = {json.dumps(effects, ensure_ascii=False)};
console.log(JSON.stringify([list.slice().sort(effectOrder).map((e) => e.id),
  list.filter((e) => groupMatches(e, VARIANT_ALL)).length, list.filter((e) => groupMatches(e, "寂域")).length]));"""
        order, variants, void = json.loads(subprocess.run(["node", "-e", src], capture_output=True, text=True, check=True).stdout)
        self.assertEqual([i for i in order if i != 1406], [1430, 1434, 1433, 1202, 1413, 1401])
        self.assertEqual((variants, void), (6, 1))

    def test_search_includes_group_and_no_cap(self):
        js = (ROOT / "admin" / "app.js").read_text(encoding="utf-8")
        assets = ROOT / "admin"
        locale = "\n".join((assets / name).read_text(encoding="utf-8") for name in ("messages.js", "i18n.js"))
        src = locale + "\n" + js[js.index("function groupName("):js.index("function fillPickerFilters()")]
        src += """
const effect = {id: 1304, zh: "阿尔法哨站", en: "OUTPOST ALPHA", group: "工厂与设施",
                community: "Alpha", aliases: "阿爾法哨站 | 阿尔法前哨站 | 120 毫米"};
setInterfaceLanguage("en");
console.log(JSON.stringify(["阿尔法哨站", "阿尔法前哨站", "阿爾法哨站", "alpha", "工厂与设施", "factories and facilities", "130", "120", "999"]
                           .map(q => effectMatches(effect, q))));"""
        got = json.loads(subprocess.run(["node", "-"], input=src, capture_output=True, encoding="utf-8", check=True).stdout)
        self.assertEqual(got, [True, True, True, True, True, True, True, True, False])
        self.assertIsNone(re.search(r"rows\.slice\(0,", js))


if __name__ == "__main__":
    unittest.main()
