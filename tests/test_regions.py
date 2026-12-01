"""Official WarInfo region catalog used by the admin city list."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from admin import REGION_SIZE_ZH, load_region_names  # noqa: E402


class RegionCatalogTests(unittest.TestCase):
    def test_super_earth_seven_named_megacities(self):
        names = load_region_names(ROOT / "data")
        warinfo = json.loads((ROOT / "data" / "official" / "warinfo.json").read_text(encoding="utf-8"))
        rows = [r for r in warinfo["planetRegions"] if r["planetIndex"] == 0]
        self.assertEqual(len(rows), 7)
        expected = {
            0: "EAGLEOPOLIS",
            1: "ADMINISTRATIVE CENTER 02",
            2: "REMEMBRANCE",
            3: "YORK SUPREME",
            4: "PORT MERCY",
            5: "PROSPERITY CITY",
            6: "EQUALITY-ON-SEA",
        }
        for r in rows:
            self.assertEqual(r["regionSize"], 3)
            self.assertEqual(REGION_SIZE_ZH[3], "巨型城市")
            self.assertEqual(names[r["settingsHash"]]["en"], expected[r["regionIndex"]])

    def test_catalog_covers_all_but_one_official_hash(self):
        names = load_region_names(ROOT / "data")
        warinfo = json.loads((ROOT / "data" / "official" / "warinfo.json").read_text(encoding="utf-8"))
        missing = [r for r in warinfo["planetRegions"] if r["settingsHash"] not in names]
        self.assertEqual(len(warinfo["planetRegions"]), 211)
        self.assertEqual([(r["planetIndex"], r["regionIndex"], r["settingsHash"]) for r in missing],
                         [(141, 0, 483548446)])

    def test_cyberstan_has_eight_defs(self):
        warinfo = json.loads((ROOT / "data" / "official" / "warinfo.json").read_text(encoding="utf-8"))
        self.assertEqual(sum(1 for r in warinfo["planetRegions"] if r["planetIndex"] == 260), 8)


if __name__ == "__main__":
    unittest.main(verbosity=2)
