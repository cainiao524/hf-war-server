#!/usr/bin/env python3
"""War-level assignments (重要指令 / 次要命令 / 战略机遇 / 战略要务).

Run from the package folder:  python3 -m unittest discover -s tests -v
Uses a temporary data dir; nothing in data/ or the shipped config.json is touched.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import orders  # noqa: E402
import server  # noqa: E402
import validate as validate_mod  # noqa: E402
from test_campaigns import Case, STATUS  # noqa: E402

logging.disable(logging.CRITICAL)

PLANET = 3
OFFICIAL_ID = 2446177962
WAR = 80_000_000


def draft(kind="major", **kw):
    body = {
        "_kind": kind,
        "hours": 72,
        "tasks": [orders.task_liberate(PLANET)],
        "overrideBrief": "解放指定星球。",
        "medals": 40,
    }
    body.update(kw)
    return body


class TestOrderShapes(unittest.TestCase):
    def test_task_templates_match_official_layouts(self):
        self.assertEqual(orders.task_liberate(125),
                         {"type": 11, "values": [1, 1, 125], "valueTypes": [3, 11, 12]})
        self.assertEqual(orders.task_hold(125),
                         {"type": 13, "values": [1, 1, 125], "valueTypes": [3, 11, 12]})
        self.assertEqual(orders.task_defend(5, race=2, planet=50),
                         {"type": 12, "values": [5, 2, 1, 50], "valueTypes": [3, 1, 11, 12]})
        self.assertEqual(orders.task_defend(3),
                         {"type": 12, "values": [3, 0, 0, 0], "valueTypes": [3, 1, 11, 12]})
        self.assertEqual(
            orders.task_kill(1_000_000, race=2, weapon=0),
            {"type": 3, "values": [2, 1, 1_000_000, 0, 1, 0, 0, 0, 0, 0],
             "valueTypes": [1, 2, 3, 4, 6, 5, 8, 9, 11, 12]},
        )

    def test_kind_defaults_and_inferred_flags(self):
        self.assertFalse(orders.KINDS["major"]["inferred"])
        self.assertTrue(orders.KINDS["minor"]["inferred"])
        self.assertTrue(orders.KINDS["opportunity"]["inferred"])
        self.assertTrue(orders.KINDS["imperative"]["inferred"])
        publics = {k["id"]: k for k in orders.kinds_public()}
        self.assertEqual(publics["major"]["title_zh"], "重要指令")
        self.assertTrue(publics["minor"]["inferred"])
        self.assertFalse(publics["minor"]["briefing"])
        self.assertTrue(publics["major"]["briefing"])

    def test_normalize_titles_briefing_and_medals(self):
        planets = {PLANET}
        major = orders.normalize(draft("major"), WAR, planets)
        self.assertEqual(major["_kind"], "major")
        self.assertEqual(major["setting"]["overrideTitle"], "重要指令")
        self.assertEqual(major["setting"]["type"], 4)
        self.assertTrue(major["_briefing"])
        self.assertEqual(major["endsAt"], WAR + 72 * 3600)
        self.assertEqual(major["expiresIn"], 72 * 3600)
        reward = major["setting"]["reward"]
        self.assertEqual(reward, {"type": 1, "id32": orders.MEDAL_ID32, "amount": 40})
        self.assertEqual(major["setting"]["rewards"], [reward])
        self.assertEqual(major["setting"]["flags"], 0)

        minor = orders.normalize(draft("minor", hours=24, medals=15, title=""), WAR, planets)
        self.assertEqual(minor["setting"]["overrideTitle"], "次要命令")
        self.assertFalse(minor["_briefing"])

        opp = orders.normalize(draft("opportunity", hours=48, medals=20, lang="en"), WAR, planets)
        self.assertEqual(opp["setting"]["overrideTitle"], "STRATEGIC OPPORTUNITY")
        self.assertFalse(opp["_briefing"])

        imp = orders.normalize(draft("imperative", _lang="zh"), WAR, planets)
        self.assertEqual(imp["setting"]["overrideTitle"], "战略要务")

        hold = orders.normalize(draft("major", tasks=[orders.task_hold(PLANET)], flags=None), WAR, planets)
        self.assertEqual(hold["setting"]["flags"], 1)
        self.assertIn("Super Earth control", hold["setting"]["taskDescription"])

        kill = orders.normalize(draft("major", tasks=[orders.task_kill(100, race=3)], medals=0), WAR, planets)
        self.assertEqual(kill["setting"]["flags"], 2)
        self.assertEqual(kill["setting"]["rewards"], [])
        self.assertNotIn("reward", kill["setting"])

    def test_expires_in_counts_down_from_ends_at(self):
        item = orders.normalize(draft(hours=10, startTime=WAR), WAR, {PLANET})
        self.assertEqual(item["endsAt"], WAR + 10 * 3600)
        later = WAR + 3600
        left = orders.remaining(item, later)
        self.assertEqual(left, 9 * 3600)
        pub = orders.public_assignment(item, later)
        self.assertEqual(pub["expiresIn"], 9 * 3600)
        self.assertIsNone(orders.public_assignment(item, item["endsAt"]))
        self.assertIsNone(orders.public_assignment(item, item["endsAt"] + 1))

    def test_public_assignment_strips_config_only_fields(self):
        item = orders.normalize(draft(_newsId=9001, _lang="zh"), WAR, {PLANET})
        pub = orders.public_assignment(item, WAR)
        self.assertTrue(set(pub).issubset(orders.PUBLIC_TOP))
        for key in orders.META_KEYS:
            self.assertNotIn(key, pub)
            self.assertNotIn(key, pub["setting"])
        self.assertEqual(set(pub["setting"]), set(orders.PUBLIC_SETTING))
        notes = orders.validate_public(pub, {PLANET})
        self.assertFalse(any(n.startswith("error:") for n in notes), notes)

    def test_rejects_bad_inputs(self):
        planets = {PLANET}
        with self.assertRaisesRegex(ValueError, "至少要有一个任务"):
            orders.normalize({"_kind": "major", "hours": 3, "tasks": []}, WAR, planets)
        with self.assertRaisesRegex(ValueError, f"最多 {orders.MAX_TASKS}"):
            orders.normalize(draft(tasks=[orders.task_liberate(PLANET)] * (orders.MAX_TASKS + 1)), WAR, planets)
        with self.assertRaisesRegex(ValueError, "setting.type 必须是 4"):
            orders.normalize(draft(type=0), WAR, planets)
        with self.assertRaisesRegex(ValueError, "不在本次战况中"):
            orders.normalize(draft(tasks=[orders.task_liberate(99999)]), WAR, planets)
        with self.assertRaisesRegex(ValueError, "已经到期"):
            orders.normalize(draft(endsAt=WAR, startTime=WAR - 10), WAR, planets)
        with self.assertRaisesRegex(ValueError, "1 到 720"):
            orders.normalize(draft(hours=0), WAR, planets)
        with self.assertRaisesRegex(ValueError, "id32 .*重复"):
            orders.normalize(draft(id32=42), WAR, planets, existing_ids={42})
        with self.assertRaisesRegex(ValueError, "新闻 type 必须是 0"):
            orders.normalize_news({"id": 1, "published": 1, "type": 1, "tagIds": [], "message": "x"}, WAR)

    def test_briefing_default_and_news_suggestion(self):
        major = orders.normalize(draft("major"), WAR, {PLANET})
        ev = orders.briefing_event(major, WAR)
        self.assertIsNotNone(ev)
        self.assertEqual(ev["assignmentId32"], major["id32"])
        self.assertEqual(ev["title"], "重要指令")
        self.assertEqual(ev["introMediaId32"], 0)
        self.assertEqual(ev["expireTime"], major["endsAt"])
        minor = orders.normalize(draft("minor"), WAR, {PLANET})
        self.assertIsNone(orders.briefing_event(minor, WAR))
        news = orders.suggest_news(major, WAR, 9001)
        self.assertEqual(news["id"], 9001)
        self.assertIn("新重要指令", news["message"])
        self.assertEqual(news["type"], 0)
        self.assertEqual(orders.next_news_id([{"id": 9001}]), 9002)

    def test_text_clipped_to_hellforge_limits(self):
        title = "指" * 200
        item = orders.normalize(draft(overrideTitle=title, overrideBrief="报" * 2000), WAR, {PLANET})
        self.assertLessEqual(len(item["setting"]["overrideTitle"].encode("utf-8")), orders.TITLE_BYTES)
        self.assertLessEqual(len(item["setting"]["overrideBrief"].encode("utf-8")), orders.BRIEF_BYTES)


class TestOrderSnapshot(Case):
    def _put_official(self, expires_in=86_400, title="MAJOR ORDER"):
        status = copy.deepcopy(STATUS)
        status["globalEvents"] = list(status.get("globalEvents") or []) + [{
            "eventId": 42, "id32": 99, "portraitId32": 0, "title": title,
            "titleId32": 0, "message": "official brief", "messageId32": 0,
            "race": 1, "flag": 1, "assignmentId32": OFFICIAL_ID,
            "effectIds": [], "planetIndices": [], "expireTime": STATUS["time"] + expires_in,
        }]
        (self.data / "official" / "status.json").write_text(json.dumps(status), encoding="utf-8")
        assignment = {
            "id32": OFFICIAL_ID, "startTime": STATUS["time"], "progress": [0],
            "expiresIn": expires_in,
            "setting": {
                "type": 4, "overrideTitle": title, "overrideBrief": "official brief",
                "taskDescription": "", "tasks": [orders.task_liberate(PLANET)],
                "rewards": [{"type": 1, "id32": orders.MEDAL_ID32, "amount": 45}],
                "reward": {"type": 1, "id32": orders.MEDAL_ID32, "amount": 45},
                "flags": 0,
            },
        }
        (self.data / "official" / "assignments.json").write_text(json.dumps([assignment]), encoding="utf-8")
        (self.data / "official" / "news.json").write_text(
            json.dumps([{"id": 1, "published": 100, "type": 0, "tagIds": [], "message": "old official news"}]),
            encoding="utf-8",
        )

    def test_major_order_enters_snapshot_and_global_events(self):
        item = orders.normalize(draft("major", id32=2000000001, hours=48), WAR, {PLANET})
        # Recompute against actual war time by writing hours and letting build use endsAt after normalize in config.
        cfg = {"base": "official", "planets": [], "officialAssignments": False, "officialNews": False,
               "assignments": [item], "news": []}
        # endsAt is in WAR-space; snapshot war time is official status time + elapsed.
        # Re-normalize at build time? public_assignment uses endsAt vs current war_time.
        # Fix endsAt to be relative after first build of an empty war.
        war, snap0 = self.build({"base": "official", "planets": [], "officialAssignments": False, "assignments": []})
        t = snap0["status"]["time"]
        item = orders.normalize(draft("major", id32=2000000001, hours=48, startTime=t, overrideBrief="简报正文"), t, {PLANET})
        news = orders.suggest_news(item, t, 9001)
        item["_newsId"] = 9001
        _, snap = self.build({"base": "official", "planets": [], "officialAssignments": False, "officialNews": False,
                              "assignments": [item], "news": [news]})
        self.assertEqual(len(snap["assignments"]), 1)
        pub = snap["assignments"][0]
        self.assertEqual(pub["id32"], 2000000001)
        self.assertEqual(pub["setting"]["overrideTitle"], "重要指令")
        self.assertTrue(abs(pub["expiresIn"] - 48 * 3600) <= 2)
        self.assertNotIn("endsAt", pub)
        self.assertNotIn("_kind", pub)
        evs = [e for e in snap["status"]["globalEvents"] or [] if e.get("assignmentId32") == 2000000001]
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]["message"], "简报正文")
        self.assertEqual(snap["news"][-1]["id"], 9001)
        notes = validate_mod.assignment_checks(copy.deepcopy(snap))
        self.assertFalse(any(n.startswith("error:") for n in notes), notes)

    def test_minor_and_opportunity_have_no_briefing_by_default(self):
        war, snap0 = self.build({"base": "official", "planets": [], "officialAssignments": False, "assignments": []})
        t = snap0["status"]["time"]
        before = len(snap0["status"].get("globalEvents") or [])
        minor = orders.normalize(draft("minor", id32=2000000002, hours=24, startTime=t), t, {PLANET})
        opp = orders.normalize(draft("opportunity", id32=2000000003, hours=24, startTime=t), t, {PLANET})
        _, snap = self.build({"base": "official", "planets": [], "officialAssignments": False, "officialNews": False,
                              "assignments": [minor, opp], "news": []})
        titles = {a["setting"]["overrideTitle"] for a in snap["assignments"]}
        self.assertEqual(titles, {"次要命令", "战略机遇"})
        evs = [e for e in snap["status"]["globalEvents"] or [] if e.get("assignmentId32") in (2000000002, 2000000003)]
        self.assertEqual(evs, [])
        self.assertEqual(len(snap["status"].get("globalEvents") or []), before)

    def test_custom_expires_in_counts_down_with_war_clock(self):
        _, snap0 = self.build({"base": "official", "planets": [], "officialAssignments": False, "assignments": []})
        t = snap0["status"]["time"]
        item = orders.normalize(draft("major", id32=2000000004, hours=2, startTime=t), t, {PLANET})
        cfg = {"base": "official", "planets": [], "officialAssignments": False, "officialNews": False,
               "assignments": [item], "news": []}
        war, snap = self.build(cfg)
        left0 = snap["assignments"][0]["expiresIn"]
        self.assertTrue(abs(left0 - 7200) <= 2, left0)
        real = time.time
        try:
            time.time = lambda: real() + 90  # type: ignore[method-assign]
            snap2 = war.build_snapshot()
        finally:
            time.time = real  # type: ignore[method-assign]
        left1 = snap2["assignments"][0]["expiresIn"]
        self.assertTrue(80 <= left0 - left1 <= 100, (left0, left1))

    def test_hide_official_assignments_and_their_briefings(self):
        self._put_official()
        cfg = {"base": "official", "planets": [], "officialAssignments": True, "officialNews": True,
               "assignments": [], "news": []}
        _, snap_on = self.build(cfg)
        self.assertTrue(any(a["id32"] == OFFICIAL_ID for a in snap_on["assignments"]))
        self.assertTrue(any(e.get("assignmentId32") == OFFICIAL_ID for e in snap_on["status"]["globalEvents"] or []))
        self.assertTrue(any(n["id"] == 1 for n in snap_on["news"]))
        cfg["officialAssignments"] = False
        cfg["officialNews"] = False
        _, snap_off = self.build(cfg)
        self.assertFalse(any(a["id32"] == OFFICIAL_ID for a in snap_off["assignments"]))
        self.assertFalse(any(e.get("assignmentId32") == OFFICIAL_ID for e in snap_off["status"].get("globalEvents") or []))
        self.assertFalse(any(n.get("id") == 1 for n in snap_off["news"]))

    def test_config_first_and_cap_of_16(self):
        self._put_official()
        _, snap0 = self.build({"base": "official", "planets": [], "officialAssignments": False, "assignments": []})
        t = snap0["status"]["time"]
        custom = [orders.normalize(draft("major", id32=2100000000 + i, hours=24, startTime=t), t, {PLANET})
                  for i in range(16)]
        cfg = {"base": "official", "planets": [], "officialAssignments": True, "officialNews": False,
               "configFirst": False, "assignments": custom, "news": []}
        _, snap = self.build(cfg)
        self.assertEqual(len(snap["assignments"]), 16)
        self.assertEqual(snap["assignments"][0]["id32"], OFFICIAL_ID, "official first when configFirst is off")
        self.assertEqual(snap["assignments"][-1]["id32"], 2100000014)
        # 16 custom + official exceeds the cap: configFirst keeps all custom and drops official.
        cfg["configFirst"] = True
        _, snap2 = self.build(cfg)
        self.assertEqual(len(snap2["assignments"]), 16)
        self.assertEqual(snap2["assignments"][0]["id32"], 2100000000)
        self.assertNotIn(OFFICIAL_ID, {a["id32"] for a in snap2["assignments"]})
        # 15 custom leaves a slot at the end for the official item.
        cfg["assignments"] = custom[:15]
        _, snap3 = self.build(cfg)
        self.assertEqual(snap3["assignments"][0]["id32"], 2100000000)
        self.assertEqual(snap3["assignments"][-1]["id32"], OFFICIAL_ID)

    def test_expired_custom_is_omitted_from_snapshot(self):
        _, snap0 = self.build({"base": "official", "planets": [], "officialAssignments": False, "assignments": []})
        t = snap0["status"]["time"]
        # Bypass normalize's "already expired" check by writing endsAt in the past into config directly.
        raw = orders.normalize(draft("major", id32=2000000005, hours=1, startTime=t - 10), t - 10, {PLANET})
        raw["endsAt"] = t - 1
        raw["expiresIn"] = -1
        _, snap = self.build({"base": "official", "planets": [], "officialAssignments": False,
                              "assignments": [raw], "news": []})
        self.assertEqual(snap["assignments"], [])

    def test_assignment_checks_flag_meta_and_duplicates(self):
        _, snap = self.build({"base": "official", "planets": [], "officialAssignments": False, "assignments": []})
        t = snap["status"]["time"]
        item = orders.normalize(draft("major", id32=2000000006, hours=3, startTime=t), t, {PLANET})
        pub = orders.public_assignment(item, t)
        snap["assignments"] = [pub]
        self.assertFalse(any(n.startswith("error:") for n in validate_mod.assignment_checks(copy.deepcopy(snap))))
        dirty = copy.deepcopy(pub)
        dirty["endsAt"] = item["endsAt"]
        dirty["_kind"] = "major"
        snap["assignments"] = [dirty]
        notes = validate_mod.assignment_checks(copy.deepcopy(snap))
        self.assertTrue(any("config-only fields" in n for n in notes), notes)
        snap["assignments"] = [pub, copy.deepcopy(pub)]
        notes = validate_mod.assignment_checks(copy.deepcopy(snap))
        self.assertTrue(any("duplicate assignment id32" in n for n in notes), notes)
        snap["assignments"] = [pub] * (orders.MAX_ASSIGNMENTS + 1)
        # unique ids so the cap error is visible among duplicates
        many = []
        for i in range(orders.MAX_ASSIGNMENTS + 1):
            row = copy.deepcopy(pub)
            row["id32"] = 2200000000 + i
            many.append(row)
        snap["assignments"] = many
        notes = validate_mod.assignment_checks(copy.deepcopy(snap))
        self.assertTrue(any(f"limit {orders.MAX_ASSIGNMENTS}" in n for n in notes), notes)


class TestOrdersAdminHttp(Case):
    TOKEN = "test-token-orders-012345"

    def setUp(self) -> None:
        super().setUp()
        os.environ["HF_WAR_ADMIN_TOKEN"] = self.TOKEN
        import admin
        admin.SERVER = server
        self.war = self.war({"base": "official", "planets": [], "assignments": [], "news": []})
        self.httpd = server.WarHTTPServer(("127.0.0.1", 0), self.war, server.RateLimiter(10000), admin.Admin(self.war))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        os.environ.pop("HF_WAR_ADMIN_TOKEN", None)
        super().tearDown()

    def call(self, method: str, path: str, body=None, token=TOKEN):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/admin/api{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode())
        if token:
            req.add_header("X-Admin-Token", token)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null")

    def test_auth_required_for_orders(self):
        self.assertEqual(self.call("POST", "/orders", {"assignments": []}, token=None)[0], 401)

    def test_state_exposes_kinds_and_settings(self):
        code, st = self.call("GET", "/state")
        self.assertEqual(code, 200)
        kinds = {k["id"]: k for k in st["orders"]["kinds"]}
        self.assertEqual(set(kinds), {"major", "minor", "opportunity", "imperative"})
        self.assertTrue(kinds["minor"]["inferred"])
        self.assertFalse(kinds["major"]["inferred"])
        self.assertEqual(st["settings"]["officialAssignments"], True)
        self.assertEqual(st["settings"]["configFirst"], False)
        self.assertEqual(st["orders"]["max"], 16)
        self.assertEqual(st["orders"]["medalId32"], orders.MEDAL_ID32)

    def test_post_orders_saves_and_snapshot_uses_them(self):
        payload = {
            "assignments": [draft("major", hours=24, medals=35, overrideBrief="测试简报",
                                  _briefing=True, tasks=[orders.task_liberate(PLANET)])],
            "news": [{"id": 9001, "published": 1, "type": 0, "tagIds": [], "message": "<i=3>新重要指令</i>"}],
        }
        code, r = self.call("POST", "/orders", payload)
        self.assertEqual(code, 200, r)
        self.assertTrue(r["ok"])
        saved = r["assignments"][0]
        self.assertEqual(saved["setting"]["overrideTitle"], "重要指令")
        self.assertEqual(saved["setting"]["reward"]["amount"], 35)
        cfg = json.loads(self.config.read_text())
        self.assertEqual(cfg["assignments"][0]["id32"], saved["id32"])
        self.assertIn("endsAt", cfg["assignments"][0])
        snap = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/v1/snapshot").read())
        self.assertEqual(snap["assignments"][-1]["id32"], saved["id32"])
        self.assertNotIn("endsAt", snap["assignments"][-1])
        self.assertTrue(any(e.get("assignmentId32") == saved["id32"] for e in snap["status"]["globalEvents"]))
        self.assertTrue(any(n["id"] == 9001 for n in snap["news"]))

    def test_rejects_too_many_and_unknown_planet_and_personal_type(self):
        code, r = self.call("POST", "/orders", {"assignments": [draft(tasks=[orders.task_liberate(99999)])]})
        self.assertEqual(code, 400)
        self.assertIn("不在本次战况中", r["error"])
        code, r = self.call("POST", "/orders", {"assignments": [draft(type=0)]})
        self.assertEqual(code, 400)
        self.assertIn("必须是 4", r["error"])
        many = [draft(id32=2300000001 + i, hours=24) for i in range(orders.MAX_ASSIGNMENTS + 1)]
        code, r = self.call("POST", "/orders", {"assignments": many})
        self.assertEqual(code, 400)
        self.assertIn("最多 16", r["error"])

    def test_import_without_assignments_preserves_list(self):
        self.call("POST", "/orders", {"assignments": [draft("minor", hours=12, medals=10)]})
        before = json.loads(self.config.read_text())["assignments"]
        self.assertEqual(len(before), 1)
        code, r = self.call("PUT", "/config", {"base": "official", "planets": []})
        self.assertEqual(code, 200, r)
        after = json.loads(self.config.read_text())["assignments"]
        self.assertEqual(after[0]["id32"], before[0]["id32"])
        self.assertEqual(after[0]["_kind"], "minor")
        code, r = self.call("PUT", "/config", {"base": "official", "planets": [], "assignments": [draft(type=0)]})
        self.assertEqual(code, 400)
        self.assertIn("必须是 4", r["error"])

    def test_settings_toggles(self):
        code, r = self.call("POST", "/settings", {"officialAssignments": False, "officialNews": False, "configFirst": True})
        self.assertEqual(code, 200, r)
        cfg = json.loads(self.config.read_text())
        self.assertEqual((cfg["officialAssignments"], cfg["officialNews"], cfg["configFirst"]), (False, False, True))
        code, r = self.call("POST", "/settings", {"configFirst": "yes"})
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
