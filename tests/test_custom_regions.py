#!/usr/bin/env python3
"""Custom city regions: customPlanets[].regions (WarInfo + Status planetRegions), admin /planet-regions."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import customplanets  # noqa: E402
import test_campaigns as tc  # noqa: E402
import validate  # noqa: E402
from test_custom_planets import CustomPlanetAdmin, UVP_ALPHA  # noqa: E402

EAGLEOPOLIS = 4196558004      # #0 region 0, MegaCity (regionSize 3), maxHealth 600000
TRANSCENDENCE = 3380242454    # #260 region 0, MegaCity, flags 1, maxHealth 2000000
FOUNDRY_NAME = "FOUNDRY"


def regions_of(snap: dict, idx: int) -> tuple[list, list]:
    return ([r for r in snap["warInfo"]["planetRegions"] if r["planetIndex"] == idx],
            [r for r in snap["status"].get("planetRegions") or [] if r["planetIndex"] == idx])


class RegionBuild(tc.Case):
    def test_new_planet_regions_from_templates_with_status(self):
        cfg = {"base": "official", "customPlanets": [{"index": 274, "settingsHash": UVP_ALPHA, "regions": [
            {"settingsHash": EAGLEOPOLIS, "label": "我的巨城", "status": {"owner": 4, "health": 300000, "isAvailable": True}},
            {"settingsHash": TRANSCENDENCE},
            {"settingsHash": 123456789, "regionSize": 1},
        ]}]}
        _w, snap = self.build(cfg)
        defs, rows = regions_of(snap, 274)
        self.assertEqual([d["regionIndex"] for d in defs], [0, 1, 2])
        self.assertEqual(defs[0], {"planetIndex": 274, "regionIndex": 0, "settingsHash": EAGLEOPOLIS, "maxHealth": 600000,
                                   "regionSize": 3, "flags": 0, "damageMultiplier": 1.5})
        self.assertEqual((defs[1]["maxHealth"], defs[1]["flags"], defs[1]["regionSize"]), (2000000, 1, 3))
        self.assertEqual((defs[2]["regionSize"], defs[2]["maxHealth"]), (1, 200000))
        for d in defs:   # integers stay integers, label never reaches the game
            self.assertNotIn("label", d)
            for k in ("planetIndex", "regionIndex", "settingsHash", "maxHealth", "regionSize", "flags"):
                self.assertIs(type(d[k]), int, k)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["owner"], 4)
        self.assertEqual(rows[0]["health"], 300000)
        self.assertIn("regerPerSecond", rows[0])   # official Status spelling
        self.assertEqual([n for n in validate.planet_checks(snap) if "egion" in n], [])
        notes = " ".join(_w.campaign_notes.get(274, []))
        self.assertIn("123456789", notes)

    def test_override_replaces_base_regions_and_status(self):
        base_defs = None
        _w, snap0 = self.build({"base": "official"})
        base_defs, _ = regions_of(snap0, 0)
        self.assertEqual(len(base_defs), 7)
        _w, snap = self.build({"base": "official", "customPlanets": [
            {"index": 0, "mode": "override", "regions": [{"settingsHash": TRANSCENDENCE}]}]})
        defs, rows = regions_of(snap, 0)
        self.assertEqual(len(defs), 1)
        self.assertEqual(rows, [])
        _w, snap = self.build({"base": "official", "customPlanets": [{"index": 0, "mode": "override", "regions": []}]})
        self.assertEqual(regions_of(snap, 0), ([], []))

    def test_adding_a_region_keeps_live_status_of_unchanged_slots(self):
        _w, snap0 = self.build({"base": "official"})
        live = snap0["status"].get("planetRegions") or []
        if not live:
            self.skipTest("fixture Status has no region rows")
        pi = live[0]["planetIndex"]
        defs0, rows0 = regions_of(snap0, pi)
        specs = [{"settingsHash": d["settingsHash"]} for d in sorted(defs0, key=lambda d: d["regionIndex"])]
        specs.append({"settingsHash": EAGLEOPOLIS, "status": {"owner": 1, "health": 1}})
        _w, snap = self.build({"base": "official", "customPlanets": [{"index": pi, "mode": "override", "regions": specs}]})
        defs, rows = regions_of(snap, pi)
        self.assertEqual(len(defs), len(defs0) + 1)
        self.assertEqual(len(rows), len(rows0) + 1)
        for r in rows0:
            self.assertIn(r, rows)
        # a slot whose template changed loses its old live row
        specs2 = [{"settingsHash": EAGLEOPOLIS}] * len(defs0)
        _w, snap = self.build({"base": "official", "customPlanets": [{"index": pi, "mode": "override", "regions": specs2}]})
        self.assertEqual(regions_of(snap, pi)[1], [])

    def test_city_campaign_on_custom_regions(self):
        cfg = {"base": "official",
               "customPlanets": [{"index": 4, "mode": "override", "regions": [{"settingsHash": EAGLEOPOLIS}, {"settingsHash": TRANSCENDENCE}]}],
               "planets": [{"index": 4, "owner": 3, "campaign": True, "campaign_type": 3, "campaign_race": 3}]}
        _w, snap = self.build(cfg)
        defs, rows = regions_of(snap, 4)
        self.assertEqual(len(defs), 2)
        self.assertEqual(sorted(r["regionIndex"] for r in rows), [0, 1])   # initialised by the city campaign
        self.assertTrue(all(r["owner"] == 3 and r["isAvailable"] for r in rows))
        camp = [c for c in snap["status"]["campaigns"] if c["planetIndex"] == 4]
        self.assertEqual(camp[0]["type"], 3)

    def test_auto_liberation_fills_missing_region_status(self):
        # owner set to an enemy without campaign keys (legacy auto-liberation): cities get Status rows
        cfg = {"base": "official", "customPlanets": [{"index": 274, "settingsHash": UVP_ALPHA, "owner": 2, "regions": [
            {"settingsHash": EAGLEOPOLIS}, {"settingsHash": TRANSCENDENCE}]}],
            "planets": [{"index": 274, "owner": 2}]}
        w, snap = self.build(cfg)
        _defs, rows = regions_of(snap, 274)
        self.assertEqual([(r["regionIndex"], r["owner"], r["health"], r["isAvailable"], r["availabilityFactor"]) for r in rows],
                         [(0, 2, 300000, True, 1), (1, 2, 1000000, True, 1)])
        self.assertTrue(any(c["planetIndex"] == 274 and c["type"] == 0 for c in snap["status"]["campaigns"]))
        self.assertTrue(any("自动解放：补了 2 个" in n for n in w.campaign_notes.get(274, [])))
        self.assertEqual([n for n in validate.planet_checks(snap) if "egion" in n], [])

    def test_auto_liberation_keeps_explicit_region_status(self):
        cfg = {"base": "official", "customPlanets": [{"index": 274, "settingsHash": UVP_ALPHA, "owner": 3, "regions": [
            {"settingsHash": EAGLEOPOLIS, "status": {"owner": 1, "health": 5000, "isAvailable": False}},
            {"settingsHash": TRANSCENDENCE}]}],
            "planets": [{"index": 274, "owner": 3}]}
        _w, snap = self.build(cfg)
        _defs, rows = regions_of(snap, 274)
        self.assertEqual([(r["regionIndex"], r["owner"], r["health"], r["isAvailable"]) for r in rows],
                         [(0, 1, 5000, False), (1, 3, 1000000, True)])

    def test_auto_liberation_on_official_planet_without_rows(self):
        # #125 has 3 WarInfo regions and no Status rows in the official base (Super Earth held)
        _w, snap0 = self.build({"base": "official"})
        defs, rows0 = regions_of(snap0, 125)
        self.assertEqual((len(defs), rows0), (3, []))
        _w, snap = self.build({"base": "official", "planets": [{"index": 125, "owner": 4}]})
        _defs, rows = regions_of(snap, 125)
        self.assertEqual(sorted((r["regionIndex"], r["owner"], r["isAvailable"]) for r in rows), [(0, 4, True), (1, 4, True), (2, 4, True)])

    def test_auto_liberation_leaves_native_rows(self):
        _w, snap0 = self.build({"base": "official"})
        _d, before = regions_of(snap0, 7)
        _w, snap = self.build({"base": "official", "planets": [{"index": 7, "owner": 4}]})
        _d, after = regions_of(snap, 7)
        self.assertEqual(sorted(map(repr, before)), sorted(map(repr, after)))

    def test_regions_win_over_copy(self):
        cfg = {"base": "official", "customPlanets": [{"index": 274, "settingsHash": UVP_ALPHA, "copyRegionsFrom": 0,
                                                      "regions": [{"settingsHash": EAGLEOPOLIS}]}]}
        w, snap = self.build(cfg)
        self.assertEqual(len(regions_of(snap, 274)[0]), 1)
        self.assertTrue(any("copyRegionsFrom" in n for n in w.campaign_notes.get(274, [])))

    def test_normalize_regions_rules(self):
        ok = customplanets.normalize_regions([{"settingsHash": 1, "regionSize": 0, "maxHealth": 5, "status": {"health": 5}}])
        self.assertEqual(ok[0]["status"], {"health": 5})
        for bad in ([{"settingsHash": 0}], [{"settingsHash": 1.5}], [{"settingsHash": 1, "regionSize": 4}],
                    [{"settingsHash": 1, "maxHealth": 1}], [{"settingsHash": 1, "status": {"owner": 5}}],
                    [{"settingsHash": 1, "maxHealth": 10, "status": {"health": 11}}],
                    [{"settingsHash": 1, "status": {"availabilityFactor": 2}}], [{"settingsHash": 1, "x": 1}],
                    [{"settingsHash": 1, "status": {"isAvailable": 1}}], [{"settingsHash": 1}] * 33, "x"):
            with self.assertRaises(ValueError, msg=bad):
                customplanets.normalize_regions(bad)

    def test_validate_flags_bad_regions(self):
        _w, snap = self.build({"base": "official"})
        snap["status"].setdefault("planetRegions", []).append({"planetIndex": 5, "regionIndex": 9, "owner": 1, "health": 1})
        self.assertTrue(any("no WarInfo definition" in n for n in validate.planet_checks(snap)))


class RegionAdmin(CustomPlanetAdmin):
    def test_create_edit_campaign_move_delete(self):   # covered in test_custom_planets
        pass

    def test_import_validates_custom_planets(self):     # covered in test_custom_planets
        pass

    def test_region_editor_flow(self):
        code, st = self.call("GET", "/state")
        cat = st["regionCatalog"]
        self.assertEqual(len(cat), 211)
        self.assertTrue(any(c["name"] == FOUNDRY_NAME for c in cat))
        e = next(c for c in cat if c["settingsHash"] == EAGLEOPOLIS)
        self.assertEqual((e["planetIndex"], e["regionSize"], e["sizeZh"]), (0, 3, "巨型城市"))
        # base planet without an entry: an override entry is created
        code, r = self.call("POST", "/planet-regions", {"index": 4, "regions": [
            {"settingsHash": EAGLEOPOLIS, "label": "新城", "status": {"owner": 1, "health": 600000}}]})
        self.assertEqual(code, 200, r)
        entry = next(x for x in self.w.config["customPlanets"] if x["index"] == 4)
        self.assertEqual(entry["mode"], "override")
        code, st = self.call("GET", "/state")
        p4 = next(q for q in st["planets"] if q["index"] == 4)
        self.assertEqual(p4["regionDefs"], 1)
        self.assertEqual(p4["officialRegions"][0]["name"], "EAGLEOPOLIS")
        self.assertEqual(p4["regions"][0]["owner"], 1)
        # invalid input is refused with a Chinese message
        code, r = self.call("POST", "/planet-regions", {"index": 4, "regions": [{"settingsHash": 1, "regionSize": 9}]})
        self.assertEqual(code, 400)
        self.assertIn("regionSize", r["error"])
        code, r = self.call("POST", "/planet-regions", {"index": 9999, "regions": []})
        self.assertEqual(code, 400)
        # null removes the regions; an override left empty is removed entirely
        code, r = self.call("POST", "/planet-regions", {"index": 4, "regions": None})
        self.assertEqual(code, 200, r)
        self.assertFalse(any(x["index"] == 4 for x in self.w.config.get("customPlanets") or []))
        # custom planet keeps its entry and its other fields
        code, r = self.call("POST", "/custom-planet", {"index": 274, "mode": "new", "settingsHash": UVP_ALPHA, "copyRegionsFrom": 0})
        self.assertEqual(code, 200, r)
        code, r = self.call("POST", "/planet-regions", {"index": 274, "regions": [{"settingsHash": TRANSCENDENCE}]})
        self.assertEqual(code, 200, r)
        entry = next(x for x in self.w.config["customPlanets"] if x["index"] == 274)
        self.assertEqual(entry["settingsHash"], UVP_ALPHA)
        self.assertNotIn("copyRegionsFrom", entry)
        self.assertEqual(len(entry["regions"]), 1)


if __name__ == "__main__":
    unittest.main()
