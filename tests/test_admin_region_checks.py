"""Panel city-region checks (admin/app.js rChecks / enemyRace), run in node with small stubs."""

import json
import pathlib
import re
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _func(js: str, name: str) -> str:
    start = js.index(f"function {name}(")
    depth, i = 0, js.index("{", start)
    while True:
        ch = js[i]
        depth += ch == "{"
        depth -= ch == "}"
        i += 1
        if depth == 0:
            return js[start:i]


@unittest.skipIf(shutil.which("node") is None, "node not installed")
class RegionChecks(unittest.TestCase):
    def run_checks(self, planet: dict, draft: list, catalog: list | None = None) -> list:
        js = (ROOT / "admin" / "app.js").read_text(encoding="utf-8")
        own = re.search(r"^const OWN = .*?;$", js, re.M).group(0)
        resources = [(ROOT / "admin" / name).read_text(encoding="utf-8") for name in ("messages.js", "i18n.js")]
        src = "\n".join([*resources, own, "function ownerName(id) { return OWN[id]; }", "const SIZE_HP = { 0: 100000, 1: 200000, 2: 400000, 3: 600000 };",
                         f"const S = {{ regionCatalog: {json.dumps(catalog or [])} }};",
                         f"let rDraft = {json.dumps(draft)};",
                         "function planet() { return null; } function pname() { return ''; }",
                         _func(js, "regionTpl"), _func(js, "rConfigured"), _func(js, "enemyRace"), _func(js, "rChecks"),
                         f"console.log(JSON.stringify(rChecks({json.dumps(planet)})));"])
        out = subprocess.run(["node", "-"], input=src, capture_output=True, encoding="utf-8", check=True).stdout
        return json.loads(out)

    def texts(self, checks: list, level: str) -> str:
        return " | ".join(t for lv, t in checks if lv == level)

    def test_no_status_row_on_peaceful_planet_warns(self):
        c = self.run_checks({"index": 5, "owner": 1, "campaigns": [], "regions": []}, [{"settingsHash": 11}])
        self.assertIn("没有分区状态行", self.texts(c, "warn"))

    def test_no_status_row_on_enemy_planet_is_filled(self):
        c = self.run_checks({"index": 5, "owner": 2, "campaign": True, "campaigns": [{"race": 2}], "regions": []}, [{"settingsHash": 11}])
        self.assertIn("保存后服务器按战役补上", self.texts(c, "info"))
        self.assertNotIn("没有分区状态行（Status）", self.texts(c, "warn"))

    def test_super_earth_city_on_enemy_planet_warns(self):
        c = self.run_checks({"index": 5, "owner": 2, "campaigns": [], "regions": []},
                            [{"settingsHash": 11, "status": {"owner": 1, "isAvailable": True}}])
        self.assertIn("归属超级地球", self.texts(c, "warn"))

    def test_flags_1_warns_unless_automaton(self):
        bugs = self.run_checks({"index": 5, "owner": 2, "regions": [{"regionIndex": 0, "owner": 2, "isAvailable": True}]},
                               [{"settingsHash": 11, "flags": 1}])
        self.assertIn("flags=1", self.texts(bugs, "warn"))
        bots = self.run_checks({"index": 5, "owner": 3, "regions": [{"regionIndex": 0, "owner": 3, "isAvailable": True}]},
                               [{"settingsHash": 11, "flags": 1}])
        self.assertNotIn("flags=1", self.texts(bots, "warn"))
        tpl = self.run_checks({"index": 5, "owner": 4, "regions": [{"regionIndex": 0, "owner": 4, "isAvailable": True}]},
                              [{"settingsHash": 11}], catalog=[{"settingsHash": 11, "flags": 1, "planetIndex": 260}])
        self.assertIn("flags=1", self.texts(tpl, "warn"))

    def test_custom_status_defaults_to_enemy_owner(self):
        js = (ROOT / "admin" / "app.js").read_text(encoding="utf-8")
        self.assertIn("r.status = r.status || { owner: enemyRace(p) || 1,", js)


if __name__ == "__main__":
    unittest.main()
