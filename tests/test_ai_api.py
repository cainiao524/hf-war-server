"""Agent HTTP and MCP checks against isolated copies of the shipped war data."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_campaigns import Case, ROOT
import admin
import ai_api
import server
from tools import mcp_server


class AgentHttp(Case):
    TOKEN = "agent-api-isolated-test-token"

    def setUp(self):
        super().setUp()
        self.env = patch.dict(os.environ, {"HF_WAR_ADMIN_TOKEN": self.TOKEN})
        self.env.start()
        self.addCleanup(self.env.stop)
        admin.SERVER = server
        self.w = self.war({"base": "official", "planets": []})
        self.w.build_snapshot()
        self.a = admin.Admin(self.w)
        self.httpd = server.WarHTTPServer(("127.0.0.1", 0), self.w, server.RateLimiter(10000), self.a)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=lambda: self.httpd.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        super().tearDown()

    def http(self, path, body=None, token=TOKEN, origin=None, ai_token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Admin-Token"] = token
        if ai_token is not None:
            headers["X-AI-Token"] = ai_token
        if origin:
            headers["Origin"] = origin
        req = urllib.request.Request(self.url + path, headers=headers,
                                     data=None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8"))
        try:
            with self.opener.open(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def call(self, name, args=None):
        return self.http(ai_api.PREFIX + "/tools/" + name, args or {})

    def get_revision(self):
        code, result = self.call("get_config")
        self.assertEqual(code, 200, result)
        return result["revision"]

    def propose(self, *changes):
        return self.call("preview_changes", {"expectedRevision": self.get_revision(), "changes": list(changes)})

    def change(self, action, **args):
        return {"action": action, "arguments": args}

    def test_auth_discovery_openapi_and_schema(self):
        for route in ("tools", "openapi.json", "tools/get_overview"):
            body = {} if route.startswith("tools/") else None
            self.assertEqual(self.http(ai_api.PREFIX + "/" + route, body, token=None)[0], 401)
            self.assertEqual(self.http(ai_api.PREFIX + "/" + route, body, origin="https://other.invalid")[0], 403)
        code, tools = self.http(ai_api.PREFIX + "/tools")
        self.assertEqual(code, 200)
        code, spec = self.http(ai_api.PREFIX + "/openapi.json")
        self.assertEqual(code, 200)
        self.assertEqual(spec["security"], [{"AgentToken": []}, {"AdminToken": []}])
        self.assertEqual(len(tools["tools"]), 10)
        for item in tools["tools"]:
            op = spec["paths"][ai_api.PREFIX + "/tools/" + item["name"]]["post"]
            self.assertEqual(op["requestBody"]["content"]["application/json"]["schema"], item["inputSchema"])
            self.assertEqual(op["x-openai-isConsequential"], item["name"] == "commit_changes")

    def test_disabled_admin_and_public_snapshot(self):
        self.a.auth.digest = None
        self.assertEqual(self.http(ai_api.PREFIX + "/tools")[0], 404)
        self.assertEqual(self.http("/v1/snapshot", token=None)[0], 200)

    def test_scoped_keys_work_without_admin_and_cannot_use_panel_api(self):
        read_key, write_key = "agent-test-read-1234567", "agent-test-write-1234567"
        import hashlib
        with patch.dict(os.environ, {"HF_WAR_ADMIN_TOKEN": "", "HF_WAR_ADMIN_TOKEN_SHA256": "",
                                     "HF_WAR_AI_WRITE_TOKEN": write_key, "HF_WAR_AI_READ_TOKEN": "",
                                     "HF_WAR_AI_READ_TOKEN_SHA256": hashlib.sha256(read_key.encode()).hexdigest()}):
            self.httpd.admin = admin.Admin(self.w)
        prefix = ai_api.PREFIX
        self.assertEqual(self.http("/admin/api/state", token=None, ai_token=write_key)[0], 404)
        for key in (read_key, write_key):
            self.assertEqual(self.http(prefix + "/tools/get_overview", {}, token=None, ai_token=key)[0], 200)
        _, schema = self.http(prefix + "/openapi.json", token=None, ai_token=read_key)
        self.assertEqual(len(schema["paths"]), 8)
        _, catalog = self.http(prefix + "/tools", token=None, ai_token=read_key)
        self.assertEqual(len(catalog["tools"]), 8)
        for name in ("preview_changes", "commit_changes"):
            code, result = self.http(prefix + "/tools/" + name, {}, token=None, ai_token=read_key)
            self.assertEqual((code, result["code"]), (403, "read_only"))
        _, current = self.http(prefix + "/tools/get_config", {}, token=None, ai_token=write_key)
        code, prop = self.http(prefix + "/tools/preview_changes", {"expectedRevision": current["revision"],
            "changes": [self.change("settings", configFirst=True)]}, token=None, ai_token=write_key)
        self.assertEqual(code, 200, prop)
        self.assertEqual(self.http(prefix + "/tools/commit_changes", {"planId": prop["planId"]}, token=None, ai_token=write_key)[0], 200)
        self.httpd.admin.auth = self.a.auth
        # Even with panel auth enabled, neither AI credential can take over raw admin routes.
        self.assertEqual(self.http("/admin/api/settings", {"base": "frozen"}, token=write_key)[0], 401)
        self.assertEqual(self.http("/admin/api/state", token=None, ai_token=write_key)[0], 401)

    def test_search_pagination_types_and_names(self):
        code, first = self.call("search_planets", {"limit": 1})
        self.assertEqual(code, 200)
        self.assertEqual(first["nextOffset"], 1)
        _, second = self.call("search_planets", {"limit": 1, "offset": first["nextOffset"]})
        self.assertNotEqual(first["items"], second["items"])
        code, detail = self.call("get_planet", {"index": 97})
        self.assertEqual(code, 200)
        _, matches = self.call("search_planets", {"query": detail["planet"]["en"]})
        self.assertIn(97, [p["index"] for p in matches["items"]])
        _, traditional = self.call("search_planets", {"query": "天使探險"})
        self.assertEqual([(p["index"], p["names"]["en"]) for p in traditional["items"]], [(127, "ANGEL'S VENTURE")])
        _, by_sector = self.call("search_planets", {"query": "獵戶星區"})
        self.assertGreater(by_sector["total"], 0)
        _, bgm = self.call("search_effects", {"query": "虛無（特殊 BGM）"})
        self.assertEqual([e["id"] for e in bgm["items"]], [1408])
        _, traditional_effect = self.call("search_effects", {"query": "1級外層風暴"})
        self.assertEqual([e["id"] for e in traditional_effect["items"]], [1373])
        _, effects = self.call("search_effects", {"query": "1306", "type": 40})
        row = next(e for e in effects["items"] if e["id"] == 1306)
        self.assertIn(1309, row["pairedWith"])
        _, exact = self.call("search_planets", {"query": "#97"})
        self.assertEqual([p["index"] for p in exact["items"]], [97])
        for name in ("search_terrains", "search_regions", "get_orders", "get_overview"):
            self.assertEqual(self.call(name)[0], 200, name)
        self.assertEqual(self.call("get_planet", {"index": 99999})[0], 404)

    def test_invalid_inputs_never_write(self):
        original = self.config.read_bytes()
        for name, args in (("get_planet", {"index": True}), ("search_planets", {"limit": 0}),
                           ("get_config", {"unexpected": True}), ("unknown", {})):
            self.assertIn(self.call(name, args)[0], (400, 404))
        code, result = self.propose(self.change("settings", base="frozen"),
                                    self.change("update_planet", index=99999, owner=2))
        self.assertEqual(code, 400, result)
        code, result = self.propose(self.change("update_planet", index=97, effects=[], addEffects=[1306]))
        self.assertEqual(code, 400, result)
        code, result = self.propose(self.change("custom_planet", index=9000, settingsHash=721718208,
                                               position={"x": float("nan"), "y": 0}))
        self.assertEqual(code, 400, result)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse((self.data / "config-backups").exists())

    def test_preview_detached_commit_backup_and_repeat(self):
        original = self.config.read_bytes()
        runtime = self.state.read_bytes()
        ids, defenses = copy.deepcopy(self.w.campaign_ids), copy.deepcopy(self.w.defense_states)
        code, proposal = self.propose(self.change("update_planet", index=266, owner=1, effects=[1306], campaign={
            "campaign": True, "campaign_type": 4, "campaign_race": 2, "defense_source": 50,
            "defense_hours": 24, "defense_level": 10}))
        self.assertEqual(code, 200, proposal)
        self.assertTrue(proposal["changes"])
        self.assertTrue(proposal["validation"]["ok"])
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(self.state.read_bytes(), runtime)
        self.assertEqual(self.w.campaign_ids, ids)
        self.assertEqual(self.w.defense_states, defenses)
        self.assertFalse((self.data / "config-backups").exists())
        code, saved = self.call("commit_changes", {"planId": proposal["planId"]})
        self.assertEqual(code, 200, saved)
        self.assertFalse(saved["replayed"])
        backups = list((self.data / "config-backups").glob("*.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)
        _, planet = self.call("get_planet", {"index": 266})
        self.assertEqual(planet["planet"]["defense"]["sources"], [50])
        code, again = self.call("commit_changes", {"planId": proposal["planId"]})
        self.assertEqual(code, 200)
        self.assertTrue(again["replayed"])
        self.assertEqual(again["sequence"], saved["sequence"])
        self.assertEqual(len(list((self.data / "config-backups").glob("*.json"))), 1)

    def test_preview_and_commit_recon_and_story_campaigns(self):
        existing = next(c for c in self.w.build_snapshot()["status"]["campaigns"] if c["planetIndex"] == 211)
        changes = [
            self.change("update_planet", index=211, campaign={
                "campaign": True, "campaign_type": 1, "campaign_count": existing["count"]}),
            self.change("update_planet", index=170, campaign={
                "campaign": True, "campaign_type": 2, "campaign_count": 21}),
        ]
        code, proposal = self.propose(*changes)
        self.assertEqual(code, 200, proposal)
        self.assertTrue(proposal["validation"]["ok"])
        self.assertEqual(self.call("commit_changes", {"planId": proposal["planId"]})[0], 200)

        _, snapshot = self.http("/v1/snapshot", token=None)
        campaigns = {c["planetIndex"]: c for c in snapshot["status"]["campaigns"]}
        self.assertEqual(campaigns[211]["type"], 1)
        self.assertEqual(campaigns[211]["id"], existing["id"])
        self.assertEqual(campaigns[170]["type"], 2)
        self.assertEqual(campaigns[170]["count"], 21)
        code, invalid = self.propose(self.change("update_planet", index=170, campaign={
            "campaign": True, "campaign_type": 5}))
        self.assertEqual(code, 400, invalid)

    def test_partial_planet_update_keeps_owner_campaign_and_effects(self):
        self.http("/admin/api/planet", {"index": 3, "owner": 2, "effects": [1306, 1309],
                                       "campaign": {"campaign": True, "campaign_race": 2, "campaign_count": 9}})
        code, proposal = self.propose(self.change("update_planet", index=3, addEffects=[1430, 1431]))
        self.assertEqual(code, 200, proposal)
        self.assertEqual(self.call("commit_changes", {"planId": proposal["planId"]})[0], 200)
        _, detail = self.call("get_planet", {"index": 3})
        self.assertEqual(detail["planet"]["owner"], 2)
        self.assertEqual(detail["planet"]["effects"], [1306, 1309, 1430, 1431])
        self.assertEqual(detail["planet"]["campaignConfig"]["campaign_count"], 9)
        code, proposal = self.propose(self.change("update_planet", index=3, owner=None))
        self.assertEqual(code, 200)
        self.call("commit_changes", {"planId": proposal["planId"]})
        config = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertNotIn("owner", config["planets"][0])

    def test_global_resources_preview_commit_and_clear(self):
        reserve = {"id32": 1053905445, "currentValue": 200000000, "maxValue": 200000000,
                   "flags": 0, "changePerSecond": 0}
        original = dict(reserve, currentValue=98477561, changePerSecond=-115)
        other = dict(reserve, id32=42, currentValue=100)
        self.w.official["status"]["globalResources"] = [original, other]
        change = self.change("settings", globalResources=[reserve])
        code, proposal = self.propose(change)
        self.assertEqual(code, 200, proposal)
        self.assertEqual(self.w.build_snapshot()["status"]["globalResources"], [original, other])
        code, result = self.call("commit_changes", {"planId": proposal["planId"]})
        self.assertEqual(code, 200, result)
        self.assertEqual(self.w.build_snapshot()["status"]["globalResources"], [reserve, other])
        invalid = [dict(reserve, currentValue=reserve["maxValue"] + 1), reserve]
        self.assertEqual(self.propose(self.change("settings", globalResources=invalid))[0], 400)
        self.assertEqual(self.propose(self.change("settings", globalResources=[reserve, reserve]))[0], 400)
        self.assertEqual(self.http("/admin/api/settings", {"globalResources": []})[0], 200)
        self.assertEqual(self.w.build_snapshot()["status"]["globalResources"], [original, other])

    def test_panel_reserve_change_preserves_other_resource_overrides(self):
        other = {"id32": 42, "currentValue": 100, "maxValue": 100, "flags": 0, "changePerSecond": 0}
        self.assertEqual(self.http("/admin/api/settings", {"globalResources": [other]})[0], 200)
        reserve = {"currentValue": 98477561, "maxValue": 200000000, "changePerSecond": 0}
        row = dict(reserve, id32=1053905445, flags=0)
        self.assertEqual(self.http("/admin/api/settings", {"cyberstanReserve": reserve})[0], 200)
        self.assertEqual(self.http("/admin/api/state")[1]["cyberstanReserve"], row)
        self.assertEqual(self.w.build_snapshot()["status"]["globalResources"], [other, row])
        self.assertEqual(self.http("/admin/api/settings", {"cyberstanReserve": None})[0], 200)
        self.assertIsNone(self.http("/admin/api/state")[1]["cyberstanReserve"])
        self.assertEqual(self.w.build_snapshot()["status"]["globalResources"], [other])

    def test_edit_each_native_war_meter_and_clear_one_override(self):
        initial = {"id32": 194773219, "currentValue": 108793, "maxValue": 1000000,
                   "flags": 1, "changePerSecond": -10}
        self.w.official["status"]["globalResources"] = [initial]
        state = self.http("/admin/api/state")[1]["warMeters"]
        self.assertEqual(set(state), {"175685818", "194773219", "1053905445"})
        self.assertEqual(state["194773219"]["active"], initial)
        self.assertIsNone(state["194773219"]["override"])
        for ident, current, maximum in [(194773219, 450000, 1000000), (175685818, 1081049, 40000000),
                                         (1053905445, 200000000, 200000000)]:
            override = {"currentValue": current, "maxValue": maximum, "changePerSecond": 0}
            code, proposal = self.propose(self.change("settings", warMeter={"id32": ident, "override": override}))
            self.assertEqual(code, 200, proposal)
            self.assertEqual(self.call("commit_changes", {"planId": proposal["planId"]})[0], 200)
        cfg = self.call("get_config")[1]["config"]
        self.assertEqual(len(cfg["globalResources"]), 3)
        self.assertEqual(len(self.http("/v1/snapshot", token=None)[1]["status"]["globalResources"]), 3)
        self.assertEqual(self.http("/admin/api/settings", {"warMeter": {"id32": 999, "override": None}})[0], 400)
        self.assertEqual(self.http("/admin/api/settings", {"warMeter": {"id32": 194773219, "override": None}})[0], 200)
        state = self.http("/admin/api/state")[1]["warMeters"]
        self.assertEqual(state["194773219"]["active"], initial)
        self.assertIsNone(state["194773219"]["override"])
        self.assertEqual(state["175685818"]["active"]["currentValue"], 1081049)
        self.assertEqual(state["1053905445"]["active"]["currentValue"], 200000000)

    def test_revision_conflict_with_panel_and_direct_file_edit(self):
        code, proposal = self.propose(self.change("update_planet", index=97, owner=2))
        self.assertEqual(code, 200)
        self.assertEqual(self.http("/admin/api/settings", {"configFirst": True})[0], 200)
        panel_bytes = self.config.read_bytes()
        code, result = self.call("commit_changes", {"planId": proposal["planId"]})
        self.assertEqual((code, result["code"]), (409, "revision_conflict"))
        self.assertEqual(self.config.read_bytes(), panel_bytes)
        code, proposal = self.propose(self.change("settings", officialNews=False))
        self.assertEqual(code, 200)
        cfg = json.loads(panel_bytes)
        cfg["note"] = "external edit"
        self.config.write_text(json.dumps(cfg), encoding="utf-8")
        os.utime(self.config, (time.time() + 2, time.time() + 2))
        self.assertEqual(self.call("commit_changes", {"planId": proposal["planId"]})[0], 409)
        self.assertEqual(json.loads(self.config.read_bytes())["note"], "external edit")

    def test_untouched_effect_overrides_and_auto_pairs_are_not_materialized(self):
        self.http("/admin/api/settings", {"autoPairEffects": True})
        cfg = copy.deepcopy(self.w.config)
        cfg["planets"] = [{"index": 3, "owner": 2, "effects": [1306], "clearEffects": True, "removeEffects": [1190]}]
        self.a._write_config(cfg, "isolated test")
        _, detail = self.call("get_planet", {"index": 3})
        self.assertIn(1309, detail["planet"]["effects"])
        _, prop = self.propose(self.change("update_planet", index=3, owner=3))
        self.call("commit_changes", {"planId": prop["planId"]})
        _, current = self.call("get_config")
        entry = current["config"]["planets"][0]
        self.assertEqual(entry["effects"], [1306])
        self.assertTrue(entry["clearEffects"])
        self.assertEqual(entry["removeEffects"], [1190])
        _, prop = self.propose(self.change("update_planet", index=3, addEffects=[1430]))
        self.call("commit_changes", {"planId": prop["planId"]})
        _, current = self.call("get_config")
        self.assertEqual(current["config"]["planets"][0]["effects"], [1306, 1430])

    def test_concurrent_commits_only_one_wins(self):
        _, one = self.propose(self.change("settings", configFirst=True))
        _, two = self.propose(self.change("settings", officialNews=False))
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda p: self.call("commit_changes", {"planId": p["planId"]}), (one, two)))
        self.assertEqual(sorted(code for code, _ in replies), [200, 409])
        self.assertEqual(len(list((self.data / "config-backups").glob("*.json"))), 1)

    def test_expired_unknown_and_wrong_revision(self):
        _, proposal = self.propose(self.change("settings", configFirst=True))
        self.a.agent_api.plans[proposal["planId"]]["expires"] = 0
        self.assertEqual(self.call("commit_changes", {"planId": proposal["planId"]})[0], 410)
        self.assertEqual(self.call("commit_changes", {"planId": "unknown-plan-123456"})[0], 404)
        code, result = self.call("preview_changes", {"expectedRevision": "old", "changes": [self.change("settings", configFirst=True)]})
        self.assertEqual((code, result["code"]), (409, "revision_conflict"))

    def test_warnings_do_not_drop_unknown_duplicate_or_over_32_effects(self):
        effects = [999999] * 33 + [1306]
        code, proposal = self.propose(self.change("update_planet", index=3, effects=effects))
        self.assertEqual(code, 200, proposal)
        self.assertIn(999999, proposal["validation"]["undefined"])
        self.assertIn(3, proposal["validation"]["over32"])
        self.assertTrue(any("配对" in w for w in proposal["warnings"]))
        self.call("commit_changes", {"planId": proposal["planId"]})
        _, detail = self.call("get_planet", {"index": 3})
        self.assertEqual(detail["planet"]["effects"], effects)

    def test_custom_regions_orders_and_rollback_on_invalid_action(self):
        _, catalog = self.call("search_regions", {"limit": 1})
        region = catalog["items"][0]["settingsHash"]
        changes = [self.change("custom_planet", index=9000, settingsHash=721718208, position={"x": .3, "y": .2}),
                   self.change("planet_regions", index=9000, regions=[{"settingsHash": region}]),
                   self.change("update_planet", index=9000, owner=2, addEffects=[1430, 1431]),
                   self.change("orders", assignments=[{"title": "测试指令", "hours": 24, "medals": 10,
                       "tasks": [{"type": 11, "values": [1, 1, 9000], "valueTypes": [3, 11, 12]}]}],
                       news=[{"id": 800001, "message": "测试新闻"}])]
        code, proposal = self.propose(*changes)
        self.assertEqual(code, 200, proposal)
        self.assertEqual(self.call("get_planet", {"index": 9000})[0], 404)
        self.assertEqual(self.call("commit_changes", {"planId": proposal["planId"]})[0], 200)
        _, detail = self.call("get_planet", {"index": 9000})
        self.assertEqual(detail["planet"]["regionDefs"], 1)
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        assignment = cfg["assignments"][0]
        self.assertEqual(assignment["id32"], proposal["results"][-1]["assignments"][0]["id32"])
        # Configuration reads can be fed back into a proposal without losing fields.
        self.assertEqual(self.propose(self.change("orders", assignments=cfg["assignments"]))[0], 200)
        code, proposal = self.propose(self.change("reset_planet", index=9000), self.change("delete_custom_planet", index=9000))
        self.assertEqual(code, 200, proposal)
        self.call("commit_changes", {"planId": proposal["planId"]})
        self.assertEqual(self.call("get_planet", {"index": 9000})[0], 404)

    def test_default_reset_requires_admin_and_fresh_revision_and_backs_up_once(self):
        url = "/admin/api/page-defaults"
        self.assertEqual(self.http(url, {"page": "orders"}, token=None)[0], 401)
        self.assertEqual(self.http(url, {"page": "wrong"})[0], 400)
        self.assertEqual(self.http(url, {"page": "list", "apply": 1})[0], 400)
        self.assertEqual(self.http(url, {"page": "list", "apply": True})[0], 409)
        self.http("/admin/api/settings", {"configFirst": True, "gweScope": "used"})
        before = self.config.read_bytes()
        backups = list((self.data / "config-backups").glob("*.json"))
        code, preview = self.http(url, {"page": "orders"})
        self.assertEqual(code, 200)
        self.assertTrue(preview["changed"])
        self.assertEqual(before, self.config.read_bytes())
        self.assertEqual(backups, list((self.data / "config-backups").glob("*.json")))
        self.http("/admin/api/settings", {"officialNews": False})
        self.assertEqual(self.http(url, {"page": "orders", "apply": True, "expectedRevision": preview["revision"]})[0], 409)
        before = self.config.read_bytes()
        _, preview = self.http(url, {"page": "orders"})
        count = len(list((self.data / "config-backups").glob("*.json")))
        code, result = self.http(url, {"page": "orders", "apply": True, "expectedRevision": preview["revision"]})
        self.assertEqual(code, 200, result)
        self.assertTrue(result["changed"])
        backups = sorted((self.data / "config-backups").glob("*.json"))
        self.assertEqual(len(backups), count + 1)
        self.assertEqual(backups[-1].read_bytes(), before)
        cfg = json.loads(self.config.read_bytes())
        self.assertTrue(cfg["officialNews"]); self.assertFalse(cfg["configFirst"])
        self.assertEqual(cfg["gweScope"], "used")
        _, repeated = self.http(url, {"page": "orders", "apply": True, "expectedRevision": result["revision"]})
        self.assertFalse(repeated["changed"])
        self.assertEqual(backups, sorted((self.data / "config-backups").glob("*.json")))

    def test_custom_defaults_only_remove_new_planet_rows_not_existing_planet_or_orders(self):
        cfg = {"base": "official", "planets": [{"index": 97, "owner": 2}, {"index": 9000, "effects": [1430]}],
               "customPlanets": [{"index": 97, "mode": "override", "settingsHash": 721718208},
                                {"index": 9000, "mode": "new", "settingsHash": 721718208}],
               "news": [{"id": 12345, "message": "keep"}], "officialNews": False}
        self.a._write_config(cfg, "isolated defaults test")
        _, preview = self.http("/admin/api/page-defaults", {"page": "custom"})
        self.assertEqual(preview["affected"]["removedPlanets"], [9000])
        self.assertEqual(preview["affected"]["linkedPlanetEntries"], 1)
        self.http("/admin/api/page-defaults", {"page": "custom", "apply": True, "expectedRevision": preview["revision"]})
        saved = json.loads(self.config.read_bytes())
        self.assertEqual(saved, {**cfg, "planets": [cfg["planets"][0]], "customPlanets": []})
        self.assertEqual(self.call("get_planet", {"index": 9000})[0], 404)

    def test_qq_group_tool_allowlist_scopes_and_player_facing_results(self):
        read_key, write_key = "group-read-test-key-1234", "group-write-test-key-1234"
        with patch.dict(os.environ, {"HF_WAR_AI_READ_TOKEN": read_key, "HF_WAR_AI_WRITE_TOKEN": write_key}):
            self.httpd.admin = admin.Admin(self.w)
        private_note = "only in the panel"
        self.assertEqual(self.http("/admin/api/custom-planet", {"index": 97, "mode": "override", "note": private_note})[0], 200)
        qq = mcp_server.Client(self.url, read_key, qq_group=True)
        qq.opener = self.opener
        allowed = {"get_overview", "search_planets", "get_planet", "search_effects", "get_orders"}
        self.assertEqual({item["name"] for item in qq.tools()}, allowed)
        for name, args in (("get_overview", {}), ("search_planets", {"query": "Calypso"}),
                           ("get_planet", {"index": 97}), ("search_effects", {"query": "1430"})):
            reply = qq.call(name, args)
            self.assertFalse(reply["isError"], reply)
            text = reply["content"][0]["text"]
            self.assertNotIn(private_note, text)
            self.assertNotIn('"revision"', text)
            self.assertNotIn('"campaignConfig"', text)
        for name in ("get_config", "commit_changes", "preview_changes"):
            self.assertTrue(qq.call(name, {})["isError"], name)
        default = mcp_server.Client(self.url, self.TOKEN, header="X-Admin-Token")
        default.opener = self.opener
        self.assertIn("get_config", [t["name"] for t in default.tools()])
        with self.assertRaises(mcp_server.GroupTokenError):
            mcp_server.Client(self.url, self.TOKEN, header="X-Admin-Token", qq_group=True)
        bad = mcp_server.Client(self.url, write_key, qq_group=True)
        bad.opener = self.opener
        with self.assertRaises(mcp_server.GroupTokenError):
            bad.tools()
        with self.assertRaises(mcp_server.GroupTokenError):
            mcp_server.Client(self.url, read_key, allow_write=True, qq_group=True)

    def test_qq_orders_only_show_effective_snapshot(self):
        # Official news fills the snapshot; the panel still contains the non-published item.
        read_key = "group-orders-test-key-12345"
        with patch.dict(os.environ, {"HF_WAR_AI_READ_TOKEN": read_key}):
            self.httpd.admin = admin.Admin(self.w)
        self.w.official["news"] = [{"id": i, "published": 1, "type": 0, "message": f"official {i}"} for i in range(1, 17)]
        self.assertEqual(self.http("/admin/api/orders", {"news": [{"id": 2000, "message": "not in the snapshot"}]})[0], 200)
        self.assertEqual(self.call("get_orders")[1]["orders"]["news"][0]["id"], 2000)
        qq = mcp_server.Client(self.url, read_key, qq_group=True)
        qq.opener = self.opener
        current = json.loads(qq.call("get_orders", {})["content"][0]["text"])
        _, snap = self.http("/v1/snapshot", token=None)
        self.assertEqual(current["news"], snap["news"])
        self.assertEqual(current["assignments"], snap["assignments"])
        self.assertEqual([n["id"] for n in current["news"]], list(range(1, 17)))
        self.assertTrue(qq.call("get_orders", {"publicOnly": False})["isError"])

    def test_mcp_read_only_write_mode_and_transport(self):
        client = mcp_server.Client(self.url, self.TOKEN, header="X-Admin-Token")
        client.opener = self.opener
        self.assertEqual(len(client.tools()), 8)
        self.assertTrue(client.call("commit_changes", {"planId": "disabled"})["isError"])
        self.assertFalse(client.call("get_overview", {})["isError"])
        writer = mcp_server.Client(self.url, self.TOKEN, allow_write=True, header="X-Admin-Token")
        writer.opener = self.opener
        self.assertEqual(len(writer.tools()), 10)
        self.assertIsNone(mcp_server.rpc(client, {"jsonrpc": "2.0", "method": "notifications/initialized"}))
        for url in ("http://remote.example", "https://user:pass@example.com", "https://example.com/path"):
            with self.assertRaises(ValueError):
                mcp_server.Client(url, self.TOKEN)
        # Exercise the actual newline-delimited UTF-8 stdio entry point.
        env = {**os.environ, "HF_WAR_URL": self.url, "HF_WAR_ADMIN_TOKEN": self.TOKEN, "NO_PROXY": "127.0.0.1"}
        messages = ["not json", json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                          "params": {"protocolVersion": "2025-03-26"}}),
                    json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
                    json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                "params": {"name": "search_effects", "arguments": {"query": "虫族", "limit": 1}}})]
        result = subprocess.run([sys.executable, str(ROOT / "tools" / "mcp_server.py")],
                                input="\n".join(messages) + "\n", text=True, encoding="utf-8",
                                capture_output=True, timeout=15, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(replies), 4)
        self.assertEqual(replies[0]["error"]["code"], -32700)
        self.assertEqual(replies[1]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(len(replies[2]["result"]["tools"]), 8)
        self.assertFalse(replies[3]["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
