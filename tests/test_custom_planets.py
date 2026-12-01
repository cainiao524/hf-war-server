#!/usr/bin/env python3
"""customPlanets: new planet indices, overrides (terrain / position), consistency, admin API."""

from __future__ import annotations

import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import customplanets  # noqa: E402
import server  # noqa: E402
import test_campaigns as tc  # noqa: E402
import validate  # noqa: E402

UVP_ALPHA = 721718208


def rows(snap: dict) -> tuple[dict, dict]:
    return ({p["index"]: p for p in snap["warInfo"]["planetInfos"]},
            {p["index"]: p for p in snap["status"]["planetStatus"]})


class CustomPlanetBuild(tc.Case):
    def test_new_planet_in_both_arrays_with_campaign_and_effects(self):
        cfg = {"base": "official",
               "customPlanets": [{"index": 274, "mode": "new", "settingsHash": UVP_ALPHA, "hidden": True,
                                  "owner": 4, "sector": 7, "maxHealth": 1500000}],
               "planets": [{"index": 274, "campaign": True, "campaign_type": 0, "campaign_race": 4,
                            "campaign_count": 12, "effects": [1409, 1412]}]}
        war, snap = self.build(cfg)
        infos, status = rows(snap)
        self.assertIn(274, infos)
        self.assertIn(274, status)
        self.assertEqual(infos[274]["settingsHash"], UVP_ALPHA)
        self.assertIs(type(infos[274]["settingsHash"]), int)
        self.assertIs(type(infos[274]["maxHealth"]), int)
        self.assertEqual(infos[274]["position"], {"x": 0, "y": 0})
        self.assertEqual(infos[274]["position"], status[274]["position"])
        self.assertEqual(status[274]["owner"], 4)
        self.assertEqual(status[274]["health"], 1500000)
        self.assertEqual(infos[274]["sector"], 7)
        camps = [c for c in snap["status"]["campaigns"] if c["planetIndex"] == 274]
        self.assertEqual(len(camps), 1)
        self.assertEqual((camps[0]["race"], camps[0]["count"], camps[0]["type"]), (4, 12, 0))
        effs = [e["galacticEffectId"] for e in snap["status"]["planetActiveEffects"] if e["index"] == 274]
        self.assertEqual(effs, [1409, 1412])
        self.assertEqual(len(infos), len(status))
        errors = [n for n in validate.planet_checks(snap) + validate.campaign_checks(snap) if n.startswith("error")]
        self.assertEqual(errors, [])

    def test_new_index_colliding_with_base_is_skipped(self):
        war, snap = self.build({"base": "official", "customPlanets": [{"index": 5, "settingsHash": UVP_ALPHA}]})
        infos, _ = rows(snap)
        self.assertNotEqual(infos[5]["settingsHash"], UVP_ALPHA)
        self.assertTrue(any("覆盖" in n for n in war.campaign_notes.get(5, [])))
        self.assertEqual(sum(1 for p in snap["warInfo"]["planetInfos"] if p["index"] == 5), 1)

    def test_override_terrain_and_position_of_existing(self):
        before = {p["index"]: p for p in tc.WARINFO["planetInfos"]}
        cfg = {"base": "official", "customPlanets": [
            {"index": 264, "mode": "override", "position": {"x": -0.33, "y": 0.21}, "waypoints": [113, 65, 9999]},
            {"index": 100, "mode": "override", "settingsHash": UVP_ALPHA}]}
        war, snap = self.build(cfg)
        infos, status = rows(snap)
        self.assertEqual(infos[264]["position"], {"x": -0.33, "y": 0.21})
        self.assertEqual(status[264]["position"], {"x": -0.33, "y": 0.21})
        self.assertEqual(infos[264]["waypoints"], [113, 65])
        self.assertEqual(infos[264]["settingsHash"], before[264]["settingsHash"])
        self.assertEqual(infos[100]["settingsHash"], UVP_ALPHA)
        self.assertEqual(infos[100]["position"], before[100]["position"])
        self.assertEqual(len(infos), len(before))

    def test_override_without_position_keeps_base_rows(self):
        st = {p["index"]: p for p in tc.STATUS["planetStatus"]}
        war, snap = self.build({"base": "official", "customPlanets": [{"index": 64, "mode": "override", "sector": 3}]})
        _, status = rows(snap)
        self.assertEqual(status[64]["position"], st[64]["position"])

    def test_unreachable_and_removable(self):
        cfg = {"base": "official",
               "customPlanets": [{"index": 275, "settingsHash": 1893896155, "unreachable": True}]}
        _w, snap = self.build(cfg)
        self.assertIn(1190, [e["galacticEffectId"] for e in snap["status"]["planetActiveEffects"] if e["index"] == 275])
        cfg["planets"] = [{"index": 275, "removeEffects": [1190]}]
        _w, snap = self.build(cfg)
        self.assertNotIn(1190, [e["galacticEffectId"] for e in snap["status"]["planetActiveEffects"] if e["index"] == 275])

    def test_copy_regions_enables_city_campaign(self):
        cfg = {"base": "official",
               "customPlanets": [{"index": 276, "settingsHash": UVP_ALPHA, "copyRegionsFrom": 0}],
               "planets": [{"index": 276, "owner": 3, "campaign": True, "campaign_type": 3, "campaign_race": 3}]}
        _w, snap = self.build(cfg)
        defs = [r for r in snap["warInfo"]["planetRegions"] if r["planetIndex"] == 276]
        self.assertEqual(len(defs), 7)
        camps = [c for c in snap["status"]["campaigns"] if c["planetIndex"] == 276]
        self.assertTrue(camps)

    def test_campaign_id_persists_across_restart(self):
        cfg = {"base": "official",
               "customPlanets": [{"index": 274, "settingsHash": UVP_ALPHA}],
               "planets": [{"index": 274, "owner": 2, "campaign": True, "campaign_race": 2}]}
        war, snap = self.build(cfg)
        cid = [c["id"] for c in snap["status"]["campaigns"] if c["planetIndex"] == 274]
        war2 = server.WarState(self.data, self.config, self.state)
        snap2 = war2.build_snapshot()
        self.assertEqual(cid, [c["id"] for c in snap2["status"]["campaigns"] if c["planetIndex"] == 274])

    def test_invalid_entries_are_ignored_not_fatal(self):
        cfg = {"base": "official", "customPlanets": [
            {"index": 280, "mode": "new"},                       # no settingsHash
            {"index": 281, "settingsHash": "x"},
            {"index": 282, "settingsHash": UVP_ALPHA, "position": {"x": 3, "y": 0}},
            "bad"]}
        _w, snap = self.build(cfg)
        infos, _ = rows(snap)
        self.assertFalse({280, 281, 282} & set(infos))

    def test_normalize_rules(self):
        base = {0, 1, 264}
        with self.assertRaises(ValueError):
            customplanets.normalize({"index": 264, "settingsHash": 1}, base)
        with self.assertRaises(ValueError):
            customplanets.normalize({"index": 500, "mode": "override"}, base)
        with self.assertRaises(ValueError):
            customplanets.normalize({"index": 500, "settingsHash": 1, "waypoints": [500]}, base)
        with self.assertRaises(ValueError):
            customplanets.normalize({"index": 500, "settingsHash": 1, "owner": True}, base)
        e = customplanets.normalize({"index": 264, "mode": "override", "position": {"x": 0.5, "y": -0.25}}, base)
        self.assertEqual(e["position"], {"x": 0.5, "y": -0.25})

    def test_mission_start_accepts_custom_index(self):
        war, _snap = self.build({"base": "official", "customPlanets": [{"index": 274, "settingsHash": UVP_ALPHA}]})
        code, payload, _ = war.start_mission({"installId": "t", "planetIndex": 274, "difficulty": 5, "race": 4})
        self.assertEqual(code, 200)
        self.assertIn("ticket", payload)

    def test_example_config_builds(self):
        cfg = json.loads((ROOT / "config.examples" / "custom-uvp.json").read_text(encoding="utf-8"))
        _w, snap = self.build(cfg)
        infos, status = rows(snap)
        for i in (264, 265, 274):
            self.assertEqual(infos[i]["position"], status[i]["position"])
        self.assertNotEqual(infos[264]["position"], {"x": 0, "y": 0})
        self.assertNotEqual(infos[265]["position"], {"x": 0, "y": 0})
        others = [p["position"] for i, p in infos.items() if i not in (264, 265, 274)]
        for i in (264, 265):
            pos = infos[i]["position"]
            self.assertTrue(all(((pos["x"] - o["x"]) ** 2 + (pos["y"] - o["y"]) ** 2) ** 0.5 > 0.05 for o in others))


class CustomPlanetAdmin(tc.Case):
    TOKEN = "test-token-0123456789abcdef"

    def setUp(self) -> None:
        super().setUp()
        os.environ["HF_WAR_ADMIN_TOKEN"] = self.TOKEN
        import admin
        admin.SERVER = server
        self.w = self.war({"base": "official", "planets": []})
        self.httpd = server.WarHTTPServer(("127.0.0.1", 0), self.w, server.RateLimiter(10000), admin.Admin(self.w))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        os.environ.pop("HF_WAR_ADMIN_TOKEN", None)
        super().tearDown()

    def call(self, method: str, path: str, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/admin/api{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode())
        req.add_header("X-Admin-Token", self.TOKEN)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null")

    def test_create_edit_campaign_move_delete(self):
        code, r = self.call("POST", "/custom-planet", {"index": 274, "mode": "new", "settingsHash": UVP_ALPHA,
                                                        "hidden": True, "label": "UVP 测试"})
        self.assertEqual(code, 200, r)
        code, st = self.call("GET", "/state")
        p = next(q for q in st["planets"] if q["index"] == 274)
        self.assertTrue(p["atOrigin"])
        self.assertEqual(p["zh"], "UVP 测试")
        self.assertTrue(st["terrainPresets"])
        hidden = {t["settingsHash"]: t for t in st["hiddenTerrains"]}
        self.assertIn(UVP_ALPHA, hidden)
        self.assertTrue(p["terrainHidden"])
        self.assertFalse(next(q for q in st["planets"] if q["index"] == 0)["terrainHidden"])
        # city regions per terrain: known for base planets (WarInfo.planetRegions), unknown for hidden rows
        se = next(q for q in st["planets"] if q["index"] == 0)
        self.assertEqual(st["terrainRegions"][str(se["settingsHash"])]["count"], 7)
        self.assertEqual(sum(st["terrainRegions"][str(se["settingsHash"])]["sizes"].values()), 7)
        self.assertNotIn(str(UVP_ALPHA), st["terrainRegions"])
        no_regions = [v for v in st["terrainRegions"].values() if v["count"] == 0]
        self.assertTrue(no_regions)
        # planet editor works on the new index (campaign + variant effects)
        code, r = self.call("POST", "/planet", {"index": 274, "owner": 2, "effects": [1243, 1245],
                                                 "campaign": {"campaign": True, "campaign_type": 0, "campaign_race": 2}})
        self.assertEqual(code, 200, r)
        snap = self.w.build_snapshot()
        self.assertTrue([c for c in snap["status"]["campaigns"] if c["planetIndex"] == 274])
        # collision without override mode is refused
        code, r = self.call("POST", "/custom-planet", {"index": 5, "settingsHash": UVP_ALPHA})
        self.assertEqual(code, 400)
        # map drag: an existing planet gets an override entry; the custom one keeps its entry
        code, r = self.call("POST", "/positions", {"positions": [{"index": 265, "x": 0.35, "y": -0.19},
                                                                 {"index": 274, "x": 0.1, "y": 0.9}]})
        self.assertEqual(code, 200, r)
        cfg = self.w.config["customPlanets"]
        e265 = next(e for e in cfg if e["index"] == 265)
        self.assertEqual((e265["mode"], e265["position"]), ("override", {"x": 0.35, "y": -0.19}))
        e274 = next(e for e in cfg if e["index"] == 274)
        self.assertNotIn("hidden", e274)
        infos, status = rows(self.w.build_snapshot())
        self.assertEqual(infos[274]["position"], status[274]["position"])
        self.assertEqual(infos[274]["position"], {"x": 0.1, "y": 0.9})
        code, r = self.call("POST", "/positions", {"positions": [{"index": 265, "x": 2, "y": 0}]})
        self.assertEqual(code, 400)
        # delete the new planet: its planet settings go with it
        code, r = self.call("POST", "/custom-planet/delete", {"index": 274})
        self.assertEqual(code, 200, r)
        infos, _ = rows(self.w.build_snapshot())
        self.assertNotIn(274, infos)
        self.assertFalse([e for e in self.w.config.get("planets") or [] if e.get("index") == 274])

    def test_edit_update_rename_467(self):
        """自创星球创建后要能改：同号编辑（带或不带 oldIndex）、改号、撞号拒绝、PUT、删除。"""
        base = {"index": 467, "mode": "new", "settingsHash": UVP_ALPHA, "hidden": True, "label": "测试"}
        code, r = self.call("POST", "/custom-planet", {**base, "create": True})
        self.assertEqual(code, 200, r)
        # the 新建 form can't overwrite it
        code, r = self.call("POST", "/custom-planet", {**base, "create": True})
        self.assertEqual(code, 400)
        # edit every field, keeping the number (what the panel sends: oldIndex == index)
        edit = {"index": 467, "mode": "new", "settingsHash": UVP_ALPHA, "label": "改过", "position": {"x": 0.5, "y": -0.4},
                "sector": 12, "waypoints": [0], "initialOwner": 2, "owner": 2, "maxHealth": 2000000, "health": 1500000,
                "regenPerSecond": 5.5, "unreachable": True, "oldIndex": 467}
        code, r = self.call("POST", "/custom-planet", edit)
        self.assertEqual(code, 200, r)
        e = next(x for x in self.w.config["customPlanets"] if x["index"] == 467)
        self.assertEqual((e["label"], e["position"], e["owner"], e["health"], e["sector"]), ("改过", {"x": 0.5, "y": -0.4}, 2, 1500000, 12))
        self.assertNotIn("hidden", e)
        infos, status = rows(self.w.build_snapshot())
        self.assertEqual(infos[467]["position"], status[467]["position"])
        self.assertEqual(status[467]["owner"], 2)
        # plain update without oldIndex/create (older clients, scripts) and via PUT
        code, r = self.call("POST", "/custom-planet", {**base, "label": "无 oldIndex"})
        self.assertEqual(code, 200, r)
        code, r = self.call("PUT", "/custom-planet", {**base, "label": "PUT", "hidden": False})
        self.assertEqual(code, 200, r)
        self.assertEqual(next(x for x in self.w.config["customPlanets"] if x["index"] == 467)["label"], "PUT")
        # second entry pointing at 467; campaign settings on 467
        code, r = self.call("POST", "/custom-planet", {"index": 468, "mode": "new", "settingsHash": UVP_ALPHA, "waypoints": [467], "create": True})
        self.assertEqual(code, 200, r)
        code, r = self.call("POST", "/planet", {"index": 467, "effects": [1243]})
        self.assertEqual(code, 200, r)
        # rename onto a taken custom number / base number is refused
        code, r = self.call("POST", "/custom-planet", {**base, "index": 468, "oldIndex": 467})
        self.assertEqual(code, 400)
        code, r = self.call("POST", "/custom-planet", {**base, "index": 5, "oldIndex": 467})
        self.assertEqual(code, 400)
        # rename to a free number: settings and references follow
        code, r = self.call("POST", "/custom-planet", {**base, "index": 470, "oldIndex": 467})
        self.assertEqual(code, 200, r)
        idx = {x["index"] for x in self.w.config["customPlanets"]}
        self.assertEqual(idx & {467, 468, 470}, {468, 470})
        self.assertEqual(next(x for x in self.w.config["customPlanets"] if x["index"] == 468)["waypoints"], [470])
        self.assertTrue([x for x in self.w.config["planets"] if x.get("index") == 470])
        self.assertFalse([x for x in self.w.config["planets"] if x.get("index") == 467])
        # stale oldIndex (already renamed) is a clear error, not a silent duplicate
        code, r = self.call("POST", "/custom-planet", {**base, "oldIndex": 467})
        self.assertEqual(code, 400)
        self.assertIn("刷新", r["error"])
        # override entries are editable too
        code, r = self.call("POST", "/custom-planet", {"index": 264, "mode": "override", "position": {"x": -0.3, "y": 0.2}, "create": True})
        self.assertEqual(code, 200, r)
        code, r = self.call("POST", "/custom-planet", {"index": 264, "mode": "override", "position": {"x": -0.33, "y": 0.21}, "oldIndex": 264})
        self.assertEqual(code, 200, r)
        code, r = self.call("POST", "/custom-planet/delete", {"index": 470})
        self.assertEqual(code, 200, r)
        self.assertNotIn(470, {x["index"] for x in self.w.config["customPlanets"]})

    def test_import_validates_custom_planets(self):
        code, r = self.call("PUT", "/config", {"base": "official", "customPlanets": [{"index": 5, "settingsHash": 1}]})
        self.assertEqual(code, 400)
        code, r = self.call("PUT", "/config", {"base": "official", "customPlanets": [{"index": 274, "settingsHash": 1}]})
        self.assertEqual(code, 200, r)


if __name__ == "__main__":
    unittest.main()


class TerrainCatalog(unittest.TestCase):
    """data/terrains.json: every hidden planet_data row (tools/build_terrains.py)."""

    def setUp(self):
        self.t = customplanets.load_terrains(ROOT / "data")

    def test_all_hidden_rows_present_and_unique(self):
        hashes = [t["settingsHash"] for t in self.t["hidden"]]
        self.assertEqual(len(hashes), 165)
        self.assertEqual(len(set(hashes)), 165)
        self.assertEqual(len(self.t["indexed"]), 273)
        self.assertEqual(len(hashes) + len(self.t["indexed"]), 438)
        for p in customplanets.TERRAIN_PRESETS:   # the old 9 presets are all in, marked featured
            t = next(x for x in self.t["hidden"] if x["settingsHash"] == p["settingsHash"])
            self.assertEqual(t["kind"], "featured")
            self.assertEqual(t["debug"], p["debug"])
            self.assertEqual(t["setup"], p["setup"])
        self.assertEqual(self.t["hashBuild"], "25480438")

    def test_hidden_rows_are_not_on_the_war_map_and_indexed_rows_match_official(self):
        info = json.loads((ROOT / "data" / "official" / "warinfo.json").read_text(encoding="utf-8"))
        live = {p["index"]: p["settingsHash"] for p in info["planetInfos"]}
        hidden = {t["settingsHash"] for t in self.t["hidden"]}
        self.assertFalse(hidden & set(live.values()))
        for i, h in live.items():
            self.assertEqual(self.t["indexed"][i]["settingsHash"], h, i)

    def test_names_only_from_unique_debug_names(self):
        by = {t["settingsHash"]: t for t in self.t["hidden"]}
        self.assertEqual(by[3843221315]["name"], "VOID SOURCE PLANET")
        self.assertEqual(by[1893896155]["name"], "UNDISCLOSED LOCATION")
        for h in (487135181, 2442303658, 3894638699, 3900315277):   # planet_bug_hiveworld x4
            self.assertNotIn("name", by[h])
        self.assertNotIn("name", by[1776828403])   # datamined's planet_homeworld_superearth is an indexed row

    @unittest.skipUnless(Path("/workspace/repos/HD2-Host-Operations/src/catalog_data.c").is_file()
                         and Path("/workspace/repos/hd2-datamined/docs/tables/PLANET-INDEX-26088801.md").is_file(),
                         "source repos only on the packaging box")
    def test_generated_file_matches_sources(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import build_terrains
        fresh = build_terrains.build(Path("/workspace/repos/HD2-Host-Operations"), Path("/workspace/repos/hd2-datamined"))
        on_disk = json.loads((ROOT / "data" / "terrains.json").read_text(encoding="utf-8"))
        self.assertEqual(fresh, on_disk)

    def test_fallback_without_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            t = customplanets.load_terrains(d)
        self.assertEqual(len(t["hidden"]), len(customplanets.TERRAIN_PRESETS))
