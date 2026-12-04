#!/usr/bin/env python3
"""Campaign tests: hf-war-server's CPV port vs CPV's own rewrite_status (tests/cpv_reference.py).

Run from the package folder:  python3 -m unittest discover -s tests -v
Fixtures: tests/fixtures/official-status.json + official-warinfo.json (official war 801, layout 727)
and tests/fixtures/cpv-plan.json (the user's CPV plan). Every test builds in a temporary data dir;
nothing in data/ or config.json is touched.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import campaigns as camp  # noqa: E402
import cpv_reference as cpv  # noqa: E402
import server  # noqa: E402

logging.disable(logging.CRITICAL)
FIX = HERE / "fixtures"
STATUS = json.loads((FIX / "official-status.json").read_text(encoding="utf-8"))
WARINFO = json.loads((FIX / "official-warinfo.json").read_text(encoding="utf-8"))
PLAN = json.loads((FIX / "cpv-plan.json").read_text(encoding="utf-8"))
GWE = json.loads((ROOT / "data" / "official" / "galactic-war-effects.json").read_text(encoding="utf-8"))
GWE = GWE if isinstance(GWE, list) else GWE["effects"]
EFFECT_TYPES = {r["id"]: r.get("effectType") for r in GWE}
ALLOWED = set(EFFECT_TYPES)


def make_data_dir(tmp: Path) -> Path:
    data = tmp / "data"
    (data / "official").mkdir(parents=True)
    shutil.copy(ROOT / "data" / "war-data.json", data / "war-data.json")
    shutil.copy(ROOT / "data" / "official" / "galactic-war-effects.json", data / "official" / "galactic-war-effects.json")
    for name in ("effects-catalog-zh.csv", "game-names.json", "planet-names.json", "planet-region-names.json", "terrains.json"):
        if (ROOT / "data" / name).is_file():
            shutil.copy(ROOT / "data" / name, data / name)
    (data / "official" / "status.json").write_text(json.dumps(STATUS), encoding="utf-8")
    (data / "official" / "warinfo.json").write_text(json.dumps(WARINFO), encoding="utf-8")
    (data / "official" / "assignments.json").write_text("[]", encoding="utf-8")
    (data / "official" / "news.json").write_text("[]", encoding="utf-8")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (data / "official" / "meta.json").write_text(json.dumps({"fetchedUtc": now, "warTime": STATUS["time"]}), encoding="utf-8")
    return data


def plan_to_config(plan: dict) -> dict:
    """CPV plan targets -> config.json planet entries (owner 0 = unchanged = left out)."""
    planets = []
    for t in plan["targets"]:
        if t.get("enabled", True) is False:
            continue
        entry = {"index": t["planet"], "effects": list(t.get("effects") or [])}
        if t.get("owner"):
            entry["owner"] = t["owner"]
        for key in camp.ALL_CAMPAIGN_KEYS:
            if key in t:
                entry[key] = t[key]
        planets.append(entry)
    # CPV rewrite_status always auto-pairs; parity tests opt in. Manual panel effects default off.
    return {"base": "official", "autoPairEffects": True, "planets": planets}


def cpv_run(plan: dict, war_time: int, campaign_ids=None, defense_states=None):
    document = copy.deepcopy(STATUS)
    document["time"] = war_time
    server.WarState._prune_expired(document, war_time)
    ids = {} if campaign_ids is None else campaign_ids
    states = {} if defense_states is None else defense_states
    recovery: dict = {}
    skips: list = []
    out, _changes = cpv.rewrite_status(document, plan, ALLOWED, ids, EFFECT_TYPES, copy.deepcopy(WARINFO),
                                       states, skips, recovery)
    return out, recovery, skips


def canon(status: dict) -> dict:
    """The parts CPV writes, in an order-independent form."""
    def rows(name, key):
        return sorted((json.dumps(r, sort_keys=True) for r in status.get(name) or []), key=lambda x: (key(json.loads(x)), x))
    return {
        "campaigns": rows("campaigns", lambda r: (r["planetIndex"], r["id"])),
        "planetEvents": rows("planetEvents", lambda r: r["id"]),
        "jointOperations": rows("jointOperations", lambda r: r["id"]),
        "planetAttacks": sorted(Counter((a["source"], a["target"]) for a in status.get("planetAttacks") or []).items()),
        "planetRegions": rows("planetRegions", lambda r: (r["planetIndex"], r["regionIndex"])),
        "planetStatus": rows("planetStatus", lambda r: r["index"]),
        "planetActiveEffects": sorted({(r["index"], r["galacticEffectId"]) for r in status.get("planetActiveEffects") or []}),
    }


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hfwar-test-"))
        self.data = make_data_dir(self.tmp)
        self.config = self.tmp / "config.json"
        self.state = self.data / "state.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def war(self, cfg: dict) -> server.WarState:
        self.config.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        return server.WarState(self.data, self.config, self.state)

    def build(self, cfg: dict) -> tuple[server.WarState, dict]:
        war = self.war(cfg)
        snap = war.build_snapshot()
        server.validate_snapshot(snap)
        self.assertEqual(len(snap["galacticWarEffects"]), 315)
        return war, snap

    def assert_same_as_cpv(self, plan: dict, snap: dict) -> dict:
        out, recovery, _skips = cpv_run(plan, snap["status"]["time"])
        ours, theirs = canon(snap["status"]), canon(out)
        for key in ours:
            self.assertEqual(ours[key], theirs[key], f"{key} differs from CPV")
        return recovery

    @staticmethod
    def plan(*targets: dict) -> dict:
        return {"schema": 2, "targets": list(targets)}

    @staticmethod
    def campaigns_on(snap: dict, pid: int) -> list[dict]:
        return [c for c in snap["status"]["campaigns"] if c["planetIndex"] == pid]


class TestCpvParity(Case):
    def test_full_user_plan_matches_cpv(self):
        war, snap = self.build(plan_to_config(PLAN))
        recovery = self.assert_same_as_cpv(PLAN, snap)
        # The notes the panel shows are CPV's fallbacks.
        for pid, reason in recovery.get("campaign_fallbacks", {}).items():
            self.assertIn(reason, war.campaign_notes.get(pid, []))

    def test_standard_liberation(self):
        t = dict(planet=3, owner=2, campaign=True, campaign_type=0, campaign_race=2, campaign_count=20, effects=[])
        _war, snap = self.build(plan_to_config(self.plan(t)))
        self.assert_same_as_cpv(self.plan(t), snap)
        [c] = self.campaigns_on(snap, 3)
        self.assertEqual((c["type"], c["race"], c["count"]), (0, 2, 20))
        self.assertEqual(next(p for p in snap["status"]["planetStatus"] if p["index"] == 3)["owner"], 2)

    def test_standard_inferred_race(self):
        # campaign_race 0 on an Automaton planet: CPV infers 3 from the owner.
        own = {p["index"]: p["owner"] for p in STATUS["planetStatus"]}
        pid = next(i for i, o in own.items() if o == 3 and not any(c["planetIndex"] == i for c in STATUS["campaigns"])
                   and not any(r["planetIndex"] == i for r in WARINFO["planetRegions"]))
        t = dict(planet=pid, campaign=True, campaign_type=0, campaign_race=0, effects=[])
        _war, snap = self.build(plan_to_config(self.plan(t)))
        self.assert_same_as_cpv(self.plan(t), snap)
        [c] = self.campaigns_on(snap, pid)
        self.assertEqual((c["type"], c["race"], c["count"]), (0, 3, 20))

    def test_region_campaign(self):
        t = dict(planet=260, campaign=True, campaign_type=3, campaign_race=3, initialize_regions=True, open_regions=True, effects=[])
        _war, snap = self.build(plan_to_config(self.plan(t)))
        self.assert_same_as_cpv(self.plan(t), snap)
        [c] = self.campaigns_on(snap, 260)
        self.assertEqual((c["type"], c["race"]), (3, 3))
        regions = [r for r in snap["status"]["planetRegions"] if r["planetIndex"] == 260]
        defs = [r for r in WARINFO["planetRegions"] if r["planetIndex"] == 260]
        self.assertEqual(len(regions), len(defs))
        self.assertTrue(all(r["owner"] == 3 and r["isAvailable"] is True and r["health"] > 0 for r in regions))

    def test_region_campaign_without_regions_falls_back(self):
        t = dict(planet=3, owner=2, campaign=True, campaign_type=3, campaign_race=2, effects=[])
        war, snap = self.build(plan_to_config(self.plan(t)))
        recovery = self.assert_same_as_cpv(self.plan(t), snap)
        self.assertEqual(self.campaigns_on(snap, 3)[0]["type"], 0)
        self.assertIn(3, recovery["campaign_fallbacks"])
        self.assertIn("分区不可用，改用常规解放", war.campaign_notes[3])

    def test_defense(self):
        t = dict(planet=266, owner=1, campaign=True, campaign_type=4, campaign_race=2, defense_source=50,
                 defense_hours=48, defense_level=20, defense_count=38, effects=[])
        war, snap = self.build(plan_to_config(self.plan(t)))
        self.assert_same_as_cpv(self.plan(t), snap)
        st = snap["status"]
        [c] = self.campaigns_on(snap, 266)
        self.assertEqual((c["type"], c["race"], c["count"]), (4, 2, 38))
        [e] = [e for e in st["planetEvents"] if e["planetIndex"] == 266]
        self.assertEqual((e["eventType"], e["race"], e["maxHealth"], e["health"], e["campaignId"]), (1, 2, 1_000_000, 990_000, c["id"]))
        self.assertEqual(e["expireTime"] - e["startTime"], 48 * 3600)
        self.assertIn({"id": e["id"], "planetIndex": 266, "hqNodeIndex": 2}, st["jointOperations"])
        self.assertIn({"source": 50, "target": 266}, st["planetAttacks"])
        # Stable: rebuild and a fresh process reuse campaign id, event id, start and expiry.
        time.sleep(1.1)
        again = war.build_snapshot()
        war2 = server.WarState(self.data, self.config, self.state)
        third = war2.build_snapshot()
        for s2 in (again, third):
            [c2] = self.campaigns_on(s2, 266)
            [e2] = [x for x in s2["status"]["planetEvents"] if x["planetIndex"] == 266]
            self.assertEqual((c2["id"], e2["id"], e2["startTime"], e2["expireTime"]), (c["id"], e["id"], e["startTime"], e["expireTime"]))
        saved = json.loads(self.state.read_text())
        self.assertEqual(saved["campaign_ids"]["266"], c["id"])
        self.assertEqual(saved["defense_states"]["266"]["id"], e["id"])

    def test_defense_wrong_source_falls_back_like_cpv(self):
        # Planet 3 is Super Earth, so it cannot attack as Terminids: CPV turns it into a liberation.
        t = dict(planet=266, owner=1, campaign=True, campaign_type=4, campaign_race=2, defense_source=3, effects=[])
        war, snap = self.build(plan_to_config(self.plan(t)))
        recovery = self.assert_same_as_cpv(self.plan(t), snap)
        self.assertIn(266, recovery["campaign_fallbacks"])
        [c] = self.campaigns_on(snap, 266)
        self.assertEqual((c["type"], c["race"]), (0, 2))
        self.assertTrue(any("改用常规解放" in n for n in war.campaign_notes[266]))

    def test_force_open_and_pairs(self):
        t = dict(planet=0, owner=4, campaign=True, campaign_type=0, campaign_race=4, force_open=True, effects=[1306, 113])
        _war, snap = self.build(plan_to_config(self.plan(t)))
        self.assert_same_as_cpv(self.plan(t), snap)
        effects = {r["galacticEffectId"] for r in snap["status"]["planetActiveEffects"] if r["index"] == 0}
        self.assertTrue({1306, 1309} <= effects)


class TestServerRules(Case):
    def test_defense_expiry_and_restart(self):
        t = dict(index=266, owner=1, campaign=True, campaign_type=4, campaign_race=2, defense_source=50)
        war, snap = self.build({"base": "official", "planets": [t]})
        now = snap["status"]["time"]
        war.defense_states[266]["expire"] = now - 5
        war.defense_states[266]["start"] = now - 5 - 48 * 3600
        expired = war.build_snapshot()
        server.validate_snapshot(expired)
        st = expired["status"]
        self.assertFalse(any(e["planetIndex"] == 266 for e in st["planetEvents"]))
        self.assertFalse(any(c["planetIndex"] == 266 for c in st["campaigns"]))
        self.assertFalse(any(j["planetIndex"] == 266 for j in st["jointOperations"]))
        self.assertNotIn({"source": 50, "target": 266}, st["planetAttacks"])
        self.assertTrue(any("防守已到期" in n for n in war.campaign_notes[266]))
        seq = war.sequence
        self.assertTrue(war.restart_defense(266))
        self.assertEqual(war.sequence, seq + 1)
        fresh = war.build_snapshot()
        [e] = [e for e in fresh["status"]["planetEvents"] if e["planetIndex"] == 266]
        self.assertGreater(e["expireTime"], fresh["status"]["time"])

    def test_legacy_owner_change_uses_enemy_race_and_count(self):
        _war, snap = self.build({"base": "official", "planets": [{"index": 3, "owner": 2}, {"index": 4, "owner": 3, "campaign_count": 7}]})
        [c3] = self.campaigns_on(snap, 3)
        [c4] = self.campaigns_on(snap, 4)
        self.assertEqual((c3["type"], c3["race"], c3["count"]), (0, 2, 20))
        self.assertEqual((c4["type"], c4["race"], c4["count"]), (0, 3, 7))
        self.assertNotEqual(c3["id"], c4["id"])

    def test_legacy_ids_are_stable(self):
        war, snap = self.build({"base": "official", "planets": [{"index": 3, "owner": 2}]})
        cid = self.campaigns_on(snap, 3)[0]["id"]
        war2 = server.WarState(self.data, self.config, self.state)
        self.assertEqual(self.campaigns_on(war2.build_snapshot(), 3)[0]["id"], cid)

    def test_liberation_race_super_earth_style(self):
        _war, snap = self.build({"base": "official", "liberationRace": "superEarth", "planets": [
            {"index": 3, "owner": 2},
            {"index": 266, "owner": 1, "campaign": True, "campaign_type": 4, "campaign_race": 2, "defense_source": 50}]})
        self.assertEqual(self.campaigns_on(snap, 3)[0]["race"], 1)
        self.assertEqual(self.campaigns_on(snap, 266)[0]["race"], 2)  # defense keeps the attacker

    def test_campaign_false_with_enemy_owner_adds_nothing(self):
        _war, snap = self.build({"base": "official", "planets": [{"index": 3, "owner": 2, "campaign": False}]})
        self.assertEqual(self.campaigns_on(snap, 3), [])

    def test_default_does_not_auto_pair(self):
        war, snap = self.build({"base": "official", "planets": [{"index": 3, "effects": [1306]}]})
        effects = {r["galacticEffectId"] for r in snap["status"]["planetActiveEffects"] if r["index"] == 3}
        self.assertIn(1306, effects)
        self.assertNotIn(1309, effects)
        self.assertTrue(any("配对" in n for n in war.campaign_notes.get(3, [])), war.campaign_notes.get(3))

    def test_auto_pair_when_toggled(self):
        _, snap = self.build({"base": "official", "autoPairEffects": True, "planets": [{"index": 3, "effects": [1306]}]})
        effects = {r["galacticEffectId"] for r in snap["status"]["planetActiveEffects"] if r["index"] == 3}
        self.assertEqual(effects & {1306, 1309}, {1306, 1309})

    def test_no_old_hf_risk_markers(self):
        # The old build-25480438 "at risk" list was removed; those IDs only get the generic notes.
        self.assertFalse(hasattr(server, "UNVERIFIED_25480438"))
        notes = camp.effect_risk_notes([1408, 1430, 1431, 1433, 1434, 1426], {}, {})
        self.assertFalse(any("25480438" in n or "旧版" in n for n in notes), notes)
        war, _snap = self.build({"base": "official", "planets": [{"index": 3, "effects": [1408, 1430, 1431]}]})
        self.assertFalse(any("25480438" in n or "旧版" in n for n in war.campaign_notes.get(3, [])))

    def test_mission_suppress_and_missing_pair_still_warn(self):
        for eid in (1190, 1228, 1229, 1230, 1241, 1252, 1352, 1418):
            self.assertIn(eid, server.MISSION_SUPPRESSING)
        notes = camp.effect_risk_notes([1418, 1306], {1418: {}, 1306: {}}, EFFECT_TYPES)
        self.assertTrue(any("不出任务" in n for n in notes), notes)
        self.assertTrue(any("配对" in n for n in notes), notes)

    def test_keeps_unknown_duplicates_and_over_32(self):
        many = [e for e in sorted(EFFECT_TYPES) if not any(e in p for p in camp.EFFECT_PAIRS)][:35]
        many.extend([999001, 999001, 1418])
        war, snap = self.build({"base": "official", "planets": [{"index": 3, "clearEffects": True, "effects": many}]})
        effects = [r["galacticEffectId"] for r in snap["status"]["planetActiveEffects"] if r["index"] == 3]
        self.assertEqual(effects, many)
        notes = war.campaign_notes.get(3, [])
        self.assertTrue(any("32" in n or "条效果" in n for n in notes), notes)
        self.assertTrue(any("999001" in n for n in notes), notes)
        self.assertTrue(any("不出任务" in n or "1418" in n for n in notes), notes)
        extra = __import__("validate").extra_checks(copy.deepcopy(snap))
        self.assertFalse(any(n.startswith("error:") for n in extra), extra)
        self.assertTrue(any(n.startswith("warning:") and "999001" in n for n in extra), extra)
        self.assertTrue(any(n.startswith("warning:") and "32" in n for n in extra), extra)

    def test_invalid_campaign_is_ignored_not_fatal(self):
        war, snap = self.build({"base": "official", "planets": [
            {"index": 3, "campaign": True, "campaign_type": 4, "campaign_race": 2, "defense_source": 3}]})
        self.assertEqual(self.campaigns_on(snap, 3), [])
        self.assertTrue(any("请选择另一颗敌方星球" in n for n in war.campaign_notes[3]))

    def test_normalize_matches_cpv_messages(self):
        cases = [
            dict(campaign=True, campaign_type=4, campaign_race=2, defense_source=50),            # owner 2 base? owner given 2
            dict(campaign=True, campaign_type=4, campaign_race=0, owner=1, defense_source=50),
            dict(campaign=True, campaign_type=4, campaign_race=2, owner=1, defense_source=-1),
            dict(campaign=False, initialize_regions=True, campaign_race=2),
            dict(campaign=True, campaign_count=0),
            dict(campaign=True, defense_hours=169),
            dict(campaign="yes"),
            dict(campaign=True, campaign_race=5),
        ]
        for extra in cases:
            raw_cpv = dict(planet=10, effects=[], **extra)
            if "owner" not in raw_cpv and extra.get("campaign_type") == 4:
                raw_cpv["owner"] = 2
            ours = {"index": 10, **{k: v for k, v in raw_cpv.items() if k != "planet"}}
            with self.assertRaises(ValueError) as a:
                cpv.normalize_targets({"schema": 2, "targets": [raw_cpv]})
            with self.assertRaises(ValueError) as b:
                camp.normalize_entry(ours, base_owner=1)
            self.assertEqual(str(a.exception), str(b.exception), extra)
        good = dict(planet=10, effects=[1306], campaign=True, campaign_type=4, campaign_race=2, owner=1, defense_source=50)
        [ref] = cpv.normalize_targets({"schema": 2, "targets": [good]})
        mine = camp.normalize_entry({"index": 10, **{k: v for k, v in good.items() if k != "planet"}})
        self.assertEqual(ref, mine)
        # Owner left out of config.json (= base owner Super Earth) is accepted for a defense.
        camp.normalize_entry({"index": 266, "campaign": True, "campaign_type": 4, "campaign_race": 2, "defense_source": 50}, base_owner=1)


class TestBackwardCompat(Case):
    def test_old_state_and_config_load(self):
        self.state.write_text(json.dumps({"sequence": 7, "time_origin_war": 84024080,
                                          "time_origin_utc": "2026-10-14T00:00:00Z", "last_time": {}}), encoding="utf-8")
        cfg = json.loads((HERE / "fixtures" / "shipped-config.json").read_text(encoding="utf-8"))
        war, snap = self.build(cfg)
        self.assertEqual(snap["sequence"], 7)
        self.assertEqual(len(snap["status"]["campaigns"]), len(STATUS["campaigns"]))
        saved = json.loads(self.state.read_text())
        self.assertNotIn("campaign_ids", saved)  # nothing to remember -> old format unchanged

    def test_same_snapshot_as_previous_release_for_shipped_config(self):
        old = ROOT.parent / "hf-war-server.bak-1303"
        if not (old / "server.py").is_file():
            self.skipTest("no previous tree beside the package")
        cfg = json.loads((HERE / "fixtures" / "shipped-config.json").read_text(encoding="utf-8"))
        _war, snap = self.build(cfg)
        import importlib.util
        spec = importlib.util.spec_from_file_location("old_server", old / "server.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        state2 = self.tmp / "old-state.json"
        snap_old = mod.WarState(self.data, self.config, state2).build_snapshot()
        snap_old["status"]["time"] = snap["status"]["time"]
        for key in ("generatedUtc",):
            snap_old.pop(key, None); snap.pop(key, None)
        self.assertEqual(json.dumps(snap_old["status"], sort_keys=True), json.dumps(snap["status"], sort_keys=True))
        self.assertEqual(snap_old["galacticWarEffects"], snap["galacticWarEffects"])


class TestAdminHttp(Case):
    TOKEN = "test-token-0123456789abcdef"

    def setUp(self) -> None:
        super().setUp()
        os.environ["HF_WAR_ADMIN_TOKEN"] = self.TOKEN
        import admin
        admin.SERVER = server
        self.war = self.war({"base": "official", "planets": []})
        self.httpd = server.WarHTTPServer(("127.0.0.1", 0), self.war, server.RateLimiter(10000), admin.Admin(self.war))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        os.environ.pop("HF_WAR_ADMIN_TOKEN", None)
        super().tearDown()

    def test_catalog_has_no_risk_flag_and_1406_group(self):
        import admin
        cat = {e["id"]: e for e in admin.load_catalog(ROOT / "data", self.war.definitions)}
        self.assertTrue(all("risk" not in e for e in cat.values()))
        if 1406 in cat:
            self.assertEqual(cat[1406]["group"], "寂域")
            self.assertEqual(cat[1406]["zh"], "寂域内部星球")

    def call(self, method: str, path: str, body=None, token=TOKEN, origin=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/admin/api{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode())
        if token:
            req.add_header("X-Admin-Token", token)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        if origin:
            req.add_header("Origin", origin)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null")

    def test_auth_still_required(self):
        self.assertEqual(self.call("GET", "/state", token=None)[0], 401)
        self.assertEqual(self.call("GET", "/state", origin="https://evil.example")[0], 403)

    def test_save_defense_and_state(self):
        code, r = self.call("POST", "/planet", {"index": 266, "owner": None, "effects": [], "campaign": {
            "campaign": True, "campaign_type": 4, "campaign_race": 2, "campaign_count": 20,
            "defense_source": 50, "defense_hours": 24, "defense_level": 10, "defense_count": 30}})
        self.assertEqual(code, 200, r)
        cfg = json.loads(self.config.read_text())
        [entry] = cfg["planets"]
        self.assertEqual((entry["campaign_type"], entry["defense_source"], entry["defense_hours"]), (4, 50, 24))
        self.assertTrue(list((self.data / "config-backups").glob("config-*.json")))
        code, st = self.call("GET", "/state")
        p = next(x for x in st["planets"] if x["index"] == 266)
        self.assertEqual(p["campaignType"], 4)
        self.assertEqual(p["defense"]["maxHealth"], 500000)
        self.assertEqual(p["defense"]["sources"], [50])
        self.assertTrue(p["defenseState"])
        self.assertIn([1306, 1309], st["pairs"])
        code, r = self.call("POST", "/campaign/restart", {"index": 266})
        self.assertEqual((code, r["restarted"]), (200, True))

    def test_validation_messages(self):
        bad = [
            ({"campaign": True, "campaign_type": 4, "campaign_race": 2, "defense_source": 266}, "请选择另一颗敌方星球"),
            ({"campaign": True, "campaign_type": 4, "campaign_race": 3, "defense_source": 50}, "不符"),
            ({"campaign": True, "campaign_count": 5000}, "作战数量无效"),
            ({"campaign": True, "bogus": 1}, "未知的战役字段"),
        ]
        for camp_body, needle in bad:
            code, r = self.call("POST", "/planet", {"index": 266, "owner": None, "effects": [], "campaign": camp_body})
            self.assertEqual(code, 400, camp_body)
            self.assertIn(needle, r["error"])
        code, r = self.call("POST", "/planet", {"index": 3, "owner": 2, "effects": [],
                                                "campaign": {"campaign": True, "campaign_type": 3, "campaign_race": 2}})
        self.assertEqual(code, 200)
        self.assertTrue(any("没有原生分区定义" in w for w in r["warnings"]))

    def test_disable_campaign_and_keep_when_absent(self):
        self.call("POST", "/planet", {"index": 3, "owner": 2, "effects": [], "campaign": {"campaign": True, "campaign_race": 2, "campaign_count": 9}})
        self.call("POST", "/planet", {"index": 3, "owner": 2, "effects": [1306]})  # old client: keeps campaign keys
        entry = json.loads(self.config.read_text())["planets"][0]
        self.assertEqual(entry["campaign_count"], 9)
        self.call("POST", "/planet", {"index": 3, "owner": 2, "effects": [], "campaign": None})
        entry = json.loads(self.config.read_text())["planets"][0]
        self.assertFalse(any(k in entry for k in camp.ALL_CAMPAIGN_KEYS))

    def test_import_rejects_invalid_campaign(self):
        code, r = self.call("PUT", "/config", {"base": "official", "planets": [{"index": 3, "campaign": True, "campaign_type": 4}]})
        self.assertEqual(code, 400)
        self.assertIn("星球 #3", r["error"])

    def test_planet_accepts_unknown_over32_and_duplicates(self):
        ids = list(range(90001, 90040)) + [90001, 1418, 1306]
        code, r = self.call("POST", "/planet", {"index": 3, "owner": 2, "effects": ids})
        self.assertEqual(code, 200, r)
        self.assertTrue(r.get("warnings"), r)
        joined = "；".join(r["warnings"])
        self.assertIn("90001", joined)
        self.assertTrue("32" in joined or "条效果" in joined)
        self.assertTrue("配对" in joined or "1309" in joined)
        self.assertIn("1418", joined)
        cfg = json.loads(self.config.read_text())
        [entry] = cfg["planets"]
        # official base effects on 3 are not these custom ids, so they are stored in effects
        self.assertEqual(entry["effects"].count(90001), 2)
        self.assertIn(1418, entry["effects"])
        self.assertIn(1306, entry["effects"])
        self.assertNotIn(1309, entry.get("effects") or [])
        snap = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/v1/snapshot").read())
        got = [row["galacticEffectId"] for row in snap["status"]["planetActiveEffects"] if row["index"] == 3]
        for eid in ids:
            self.assertIn(eid, got)
        self.assertEqual(got.count(90001), 2)
        code, r = self.call("POST", "/settings", {"autoPairEffects": True})
        self.assertEqual(code, 200, r)
        self.assertTrue(json.loads(self.config.read_text())["autoPairEffects"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
