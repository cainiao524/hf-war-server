"""Web admin for the HellForge war server: /admin (page) and /admin/api/* (JSON, token required).

Security model
- Disabled unless HF_WAR_ADMIN_TOKEN (>= 16 chars) or HF_WAR_ADMIN_TOKEN_SHA256 (hex) is set. No default.
- Panel API calls need X-Admin-Token. /admin/api/ai/* can independently accept scoped X-AI-Token
  credentials (read or edit); those keys never authenticate to the panel. No cookies are used, so a
  cross-site page cannot make an authenticated request (CSRF-safe); a cross-origin Origin header is
  refused as well.
- Failed tokens: 10 per IP per 15 minutes, then 429 for that IP.
- Writes config.json (backup first, atomic replace when the directory allows it) and lets the
  server's hot reload raise the sequence. /v1/snapshot and the mission endpoints stay public.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import hmac
import json
import logging
import os
import threading
import time
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import campaigns as camp
import customplanets
import orders

LOG = logging.getLogger("hf-war.admin")
HERE = Path(__file__).resolve().parent
STATIC = HERE / "admin"
OWNERS = {1: "超级地球", 2: "虫族", 3: "机器人", 4: "光能者"}
FAIL_LIMIT, FAIL_WINDOW = 10, 900
MAX_BACKUPS = 20
SERVER: Any = None  # the server module, set by server.py (works when it runs as __main__)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


class AdminAuth:
    def __init__(self, key: str = "HF_WAR_ADMIN_TOKEN") -> None:
        token = os.environ.get(key, "")
        digest = os.environ.get(key + "_SHA256", "").strip().lower()
        self.digest: bytes | None = None
        if token:
            if len(token) < 16:
                LOG.error("%s is shorter than 16 characters; this credential is disabled.", key)
            else:
                self.digest = hashlib.sha256(token.encode("utf-8")).digest()
        elif digest:
            try:
                raw = bytes.fromhex(digest)
                if len(raw) == 32:
                    self.digest = raw
                else:
                    LOG.error("%s_SHA256 is not 64 hex characters; this credential is disabled.", key)
            except ValueError:
                LOG.error("%s_SHA256 is not hex; this credential is disabled.", key)
        self.fails: dict[str, deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.digest is not None

    def locked_out(self, ip: str) -> bool:
        now = time.time()
        with self.lock:
            q = self.fails[ip]
            while q and now - q[0] > FAIL_WINDOW:
                q.popleft()
            return len(q) >= FAIL_LIMIT

    def matches(self, supplied: str | None) -> bool:
        return bool(self.digest and supplied and hmac.compare_digest(hashlib.sha256(supplied.encode("utf-8")).digest(), self.digest))

    def rejected(self, ip: str) -> None:
        with self.lock:
            self.fails[ip].append(time.time())
        LOG.warning("Admin: rejected token from %s", ip)


# 敌人变种 sub-groups by race, in this order. A variant's race comes from the race words in its
# catalog text (community name / description, English name); when that finds none or more than one
# race, VARIANT_RACE_OVERRIDES decides (each with its static source); anything else is 通用/未归类.
VARIANT_GROUP = "敌人变种"
VARIANT_RACES = ("虫族", "机器人", "光能者", "通用/未归类")
VARIANT_RACE_WORDS = (("terminid", "虫族"), ("automaton", "机器人"), ("cyborg", "机器人"), ("illuminate", "光能者"))
VARIANT_RACE_OVERRIDES = {
    # host-ops recommended_combos.json bot_surges「机器人激增套装」= 1355, 1357, 1359; 1355's catalog name is 机器人重甲敌军激增
    1355: "机器人", 1357: "机器人",
    # host-ops mission group 19「光能者 · 平息異界風暴」(Quell Exostorm, an Illuminate operation)
    1373: "光能者", 1374: "光能者", 1375: "光能者",
    # SEAF allies: HellForge OpenWar.cs deals them to any enemy's planets (not one race)
    1400: "通用/未归类", 1401: "通用/未归类",
}


def variant_race(eid: int, row: dict) -> str:
    if eid in VARIANT_RACE_OVERRIDES:
        return VARIANT_RACE_OVERRIDES[eid]
    text = " ".join(row.get(k) or "" for k in ("community_name", "community_desc", "name_en")).lower()
    found = {race for word, race in VARIANT_RACE_WORDS if word in text}
    return next(iter(found)) if len(found) == 1 else "通用/未归类"


def _int_or(v: object, default: int) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def localized_names(row: dict, zh: str = "", en: str = "") -> dict:
    return {lang: value for lang, value in (
        ("zh-CN", row.get("zh-CN") or zh),
        ("zh-TW", row.get("zh-TW")),
        ("en", row.get("en") or en),
    ) if value}


def load_catalog(data_dir: Path, definitions: dict[int, dict], game_names: dict | None = None) -> list[dict]:
    names: dict[int, dict] = {}
    path = data_dir / "effects-catalog-zh.csv"
    if path.is_file():
        with path.open(encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                try:
                    names[int(r["id"])] = r
                except (KeyError, ValueError):
                    continue
    titles = (game_names or {}).get("effects", {})
    labels = (game_names or {}).get("effectLabels", {})
    shared = Counter(t["en"].casefold() for t in titles.values())
    out = []
    for eid, d in definitions.items():
        r = names.get(eid, {})
        group = r.get("group") or ("自定义" if eid >= 90000 else "未分组")
        extra: dict = {}
        if group == VARIANT_GROUP:
            race = variant_race(eid, r)
            group = f"{VARIANT_GROUP} · {race}"
            partner = _int_or(r.get("partner_id"), eid)
            # a pair stays together, map tag (type 40) before its presence / icon (type 71)
            extra = {"race": race, "groupSort": f"{VARIANT_GROUP} {VARIANT_RACES.index(race)}",
                     "sort": min(eid, partner) * 10 + (0 if d.get("effectType") == 40 else 1)}
        zh, en = r.get("name_zh") or f"效果 #{eid}", r.get("name_en") or ""
        same_title = str(d.get("nameHash")) == r.get("nameHash")
        title = localized_names(titles.get(str(eid), {}) if same_title else {})
        # A shared game title such as WEAPONS EXPERIMENTATION does not
        # identify the specific reward. Keep the catalogue's detailed label.
        tw = title.get("zh-TW") if title and shared[title["en"].casefold()] == 1 else None
        out.append({
            "id": eid,
            "type": d.get("effectType"),
            "valueTypes": d.get("valueTypes"),
            "values": d.get("values"),
            "group": group,
            **extra,
            "zh": zh,
            "en": en,
            "names": localized_names({"zh-TW": tw} | (labels.get(str(eid), {}) if same_title else {}), zh, en),
            "gameTitle": title,
            "community": r.get("community_name") or "",
            "aliases": r.get("aliases") or "",
            "custom": eid >= 90000,
        })
    out.sort(key=lambda e: e["id"])
    return out


def load_planet_names(data_dir: Path) -> dict[int, dict]:
    path = data_dir / "planet-names.json"
    if not path.is_file():
        return {}
    body = json.loads(path.read_text(encoding="utf-8"))
    return {p["index"]: p for p in body.get("planets", []) if _is_int(p.get("index"))}


# Official WarInfo regionSize → labels used by the community API (Settlement/Town/City/MegaCity).
REGION_SIZE_EN = {0: "Settlement", 1: "Town", 2: "City", 3: "MegaCity"}
REGION_SIZE_ZH = {0: "聚落", 1: "小镇", 2: "城市", 3: "巨型城市"}


def load_region_names(data_dir: Path) -> dict[int, dict]:
    """settingsHash → {en, size} from data/planet-region-names.json (community names)."""
    path = data_dir / "planet-region-names.json"
    if not path.is_file():
        return {}
    body = json.loads(path.read_text(encoding="utf-8"))
    out: dict[int, dict] = {}
    for key, row in (body.get("names") or {}).items():
        try:
            hid = int(key)
        except (TypeError, ValueError):
            continue
        if isinstance(row, dict):
            out[hid] = row
    return out


class Admin:
    def __init__(self, war: Any) -> None:
        self.war = war
        self.auth = AdminAuth()
        self.planet_names = load_planet_names(war.data_dir)
        self.region_names = load_region_names(war.data_dir)
        names_file = war.data_dir / "game-names.json"
        self.game_names = json.loads(names_file.read_text(encoding="utf-8")) if names_file.is_file() else {}
        self.terrains = customplanets.load_terrains(war.data_dir)
        for terrain in self.terrains["hidden"]:
            match = self.game_names.get("terrains", {}).get(str(terrain["settingsHash"]), {})
            terrain["names"] = localized_names(match, terrain.get("zh", ""), terrain.get("name", ""))
        for index, terrain in self.terrains["indexed"].items():
            legacy = self.planet_names.get(index, {})
            match = self.game_names.get("planets", {}).get(str(index), {})
            terrain["names"] = localized_names(match, legacy.get("zh", ""), legacy.get("en", ""))
        self.write_lock = threading.RLock()
        from ai_api import AgentAPI
        self.agent_api = AgentAPI(self)
        if self.auth.enabled:
            LOG.info("Admin panel enabled at /admin (token required; keep it behind HTTPS).")
        else:
            LOG.info("Admin panel disabled (set HF_WAR_ADMIN_TOKEN, at least 16 characters, to enable).")

    # ---------- HTTP entry ----------

    def handle(self, h: Any, method: str) -> None:
        path = urlparse(h.path).path.rstrip("/") or "/"
        if method in ("POST", "PUT"):
            h.close_connection = True  # a refused request may leave its body unread
        is_agent = path.startswith("/admin/api/ai/")
        if not self.auth.enabled and not (is_agent and self.agent_api.enabled):
            h._send_json(404, {"error": "agent API disabled" if is_agent else "admin disabled: set HF_WAR_ADMIN_TOKEN (>= 16 chars) and restart"})
            return
        if method in ("GET", "HEAD") and path in ("/admin", "/admin/index.html"):
            return self._static(h, "index.html", "text/html; charset=utf-8")
        if method in ("GET", "HEAD") and path in ("/admin/app.js", "/admin/i18n.js", "/admin/messages.js"):
            return self._static(h, path.rsplit("/", 1)[1], "application/javascript; charset=utf-8")
        if method in ("GET", "HEAD") and path == "/admin/app.css":
            return self._static(h, "app.css", "text/css; charset=utf-8")
        if not path.startswith("/admin/api/"):
            h._send_json(404, {"error": "not found"})
            return
        ip = h._ip()
        if self.auth.locked_out(ip):
            h._send_json(429, {"error": "too many failed logins; wait 15 minutes"})
            return
        origin = h.headers.get("Origin")
        if origin:
            host = h.headers.get("X-Forwarded-Host") or h.headers.get("Host") or ""
            if urlparse(origin).netloc != host:
                h._send_json(403, {"error": "cross-origin request refused"})
                return
        role = self.agent_api.role(h.headers) if is_agent else ("write" if self.auth.matches(h.headers.get("X-Admin-Token")) else None)
        if role is None:
            self.auth.rejected(ip)
            h._send_json(401, {"error": "bad or missing agent credential" if is_agent else "bad or missing X-Admin-Token"})
            return
        route = (method, path[len("/admin/api"):])
        try:
            body = h._read_json() if method in ("POST", "PUT") else None
            if method in ("POST", "PUT") and body is None:
                return
            if is_agent and method in ("GET", "HEAD"):
                code, payload = self.agent_api.discovery(route[1][len("/ai/"):], role)
                return h._send_json(code, payload)
            # Keep reads, validation and writes in one transaction. The AI API also uses
            # this lock, so a panel save cannot race a preview revision check. Network I/O
            # stays outside the locks used by the public snapshot and mission endpoints.
            with self.write_lock, self.war._lock:
                self.war.refresh_sources()
                if is_agent:
                    code, payload = self.agent_api.invoke(method, route[1][len("/ai/"):], body, role)
                else:
                    code, payload = self._dispatch(route, body)
            h._send_json(code, payload)
        except Exception as error:  # noqa: BLE001 - never leak a stack trace to the client
            LOG.exception("Admin request failed")
            h._send_json(500, {"error": f"server error: {type(error).__name__}"})

    def _dispatch(self, route: tuple[str, str], body: Any) -> tuple[int, dict]:
        if route == ("GET", "/state"):
            return 200, self.state()
        if route == ("GET", "/config"):
            return 200, copy.deepcopy(self.war.config)
        if route == ("GET", "/preview"):
            return 200, self.preview()
        if route == ("POST", "/planet"):
            code, payload = self.set_planet(body)
        elif route == ("POST", "/planet/reset"):
            code, payload = self.reset_planet(body)
        elif route == ("POST", "/campaign/restart"):
            code, payload = self.restart_defense(body)
        elif route == ("PUT", "/config"):
            code, payload = self.import_config(body)
        elif route == ("POST", "/settings"):
            code, payload = self.settings(body)
        elif route in (("POST", "/custom-planet"), ("PUT", "/custom-planet")):
            code, payload = self.set_custom_planet(body)
        elif route == ("POST", "/custom-planet/delete"):
            code, payload = self.delete_custom_planet(body)
        elif route == ("POST", "/positions"):
            code, payload = self.set_positions(body)
        elif route == ("POST", "/planet-regions"):
            code, payload = self.set_planet_regions(body)
        elif route == ("POST", "/orders"):
            code, payload = self.set_orders(body)
        elif route == ("POST", "/page-defaults"):
            code, payload = self.page_defaults(body)
        else:
            code, payload = 404, {"error": "not found"}
        return code, payload

    def _static(self, h: Any, name: str, ctype: str) -> None:
        path = STATIC / name
        if not path.is_file():
            h._send_json(404, {"error": f"missing admin/{name}"})
            return
        h._extra_headers = {
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        }
        h._send(200, path.read_bytes(), ctype)

    # ---------- reads ----------

    def _base_effects(self, base: str) -> tuple[dict[int, list[int]], dict[int, int], list]:
        info, status, _a, _n, _f = self.war._base_bodies(base)
        # Custom planets count as base planets in the panel (new indices, overridden fields, 1190).
        _notes, applied = customplanets.apply(info, status, self.war.config.get("customPlanets"))
        for idx, extra in customplanets.effect_additions(self.war.config.get("customPlanets")).items():
            if idx in applied:
                status.setdefault("planetActiveEffects", []).extend({"index": idx, "galacticEffectId": e} for e in extra)
        effects: dict[int, list[int]] = defaultdict(list)
        for row in status.get("planetActiveEffects") or []:
            if isinstance(row, dict) and _is_int(row.get("index")) and _is_int(row.get("galacticEffectId")):
                i, e = row["index"], row["galacticEffectId"]
                if e in self.war.definitions and e not in effects[i]:
                    effects[i].append(e)
        owners = {p["index"]: p.get("owner") for p in status.get("planetStatus") or [] if isinstance(p, dict)}
        return effects, owners, info.get("planetInfos") or []

    def _terrain_regions(self, base: str) -> dict[int, dict]:
        """settingsHash -> planet regions of the base-war planet that uses it (WarInfo.planetRegions).
        Regions are server-side war data keyed by planet index, not part of the client terrain row,
        so hidden rows (no index in any war file) have no entry = unknown."""
        info, _s, _a, _n, _f = self.war._base_bodies(base)
        by_index = {p.get("index"): p.get("settingsHash") for p in info.get("planetInfos") or []
                    if isinstance(p, dict) and _is_int(p.get("settingsHash"))}
        out: dict[int, dict] = {h: {"planet": i, "count": 0, "sizes": {}} for i, h in by_index.items()}
        has_regions = isinstance(info.get("planetRegions"), list)
        for r in info.get("planetRegions") or []:
            if not isinstance(r, dict) or r.get("planetIndex") not in by_index:
                continue
            row = out[by_index[r["planetIndex"]]]
            row["count"] += 1
            key = REGION_SIZE_ZH.get(r.get("regionSize"), str(r.get("regionSize")))
            row["sizes"][key] = row["sizes"].get(key, 0) + 1
        return out if has_regions else {}

    def _base_indices(self) -> set[int]:
        info, _s, _a, _n, _f = self.war._base_bodies(self.war.base_name())
        return {p.get("index") for p in info.get("planetInfos") or [] if isinstance(p, dict)}

    def state(self) -> dict:
        snap = self.war.build_snapshot()
        base = self.war.base_name()
        base_eff, base_owner, infos = self._base_effects(base)
        cur_eff: dict[int, list[int]] = defaultdict(list)
        for row in snap["status"]["planetActiveEffects"]:
            cur_eff[row["index"]].append(row["galacticEffectId"])
        cur_owner = {p["index"]: p.get("owner") for p in snap["status"]["planetStatus"]}
        st = snap["status"]
        camp_rows: dict[int, list[dict]] = defaultdict(list)
        for c in st.get("campaigns") or []:
            if isinstance(c, dict):
                camp_rows[c.get("planetIndex")].append({k: c.get(k) for k in ("id", "type", "race", "count")})
        campaigns = set(camp_rows)
        defenses = {e.get("planetIndex"): e for e in st.get("planetEvents") or [] if isinstance(e, dict) and e.get("eventType") == 1}
        attackers: dict[int, list[int]] = defaultdict(list)
        for a in st.get("planetAttacks") or []:
            if isinstance(a, dict):
                attackers[a.get("target")].append(a.get("source"))
        region_defs: dict[int, int] = defaultdict(int)
        official_regions: dict[int, list[dict]] = defaultdict(list)
        if camp.region_definitions(snap["warInfo"], st) is not None:
            for r in snap["warInfo"].get("planetRegions") or []:
                if not isinstance(r, dict) or not _is_int(r.get("planetIndex")):
                    continue
                pi = r["planetIndex"]
                region_defs[pi] += 1
                hid = r.get("settingsHash")
                named = self.region_names.get(hid, {}) if _is_int(hid) else {}
                size = r.get("regionSize")
                official_regions[pi].append({
                    "regionIndex": r.get("regionIndex"),
                    "settingsHash": hid,
                    "regionSize": size,
                    "size": named.get("size") or REGION_SIZE_EN.get(size, ""),
                    "sizeZh": REGION_SIZE_ZH.get(size, ""),
                    "name": named.get("en") or "",
                    "names": localized_names(self.game_names.get("regions", {}).get(str(hid), {}), en=named.get("en") or ""),
                    "maxHealth": r.get("maxHealth"),
                    "flags": r.get("flags"),
                    "damageMultiplier": r.get("damageMultiplier"),
                })
        region_rows: dict[int, list[dict]] = defaultdict(list)
        for r in st.get("planetRegions") or []:
            if isinstance(r, dict):
                region_rows[r.get("planetIndex")].append({k: r.get(k) for k in ("regionIndex", "owner", "health", "isAvailable", "availabilityFactor")})
        entries = {e.get("index"): e for e in self.war.config.get("planets") or [] if isinstance(e, dict)}
        configured = set(entries)
        war_time = st["time"]
        custom_by_index = {e.get("index"): e for e in self.war.config.get("customPlanets") or []
                           if isinstance(e, dict) and _is_int(e.get("index"))}
        terrain_by_hash = {t["settingsHash"]: t for t in self.terrains["hidden"]}
        hidden_hashes = set(terrain_by_hash)
        terrain_by_hash.update({v.get("settingsHash"): v for v in self.terrains["indexed"].values()})
        planets = []
        for p in infos:
            i = p.get("index")
            names = self.planet_names.get(i, {})
            pos = p.get("position") or {}
            cust = custom_by_index.get(i)
            planets.append({
                "index": i,
                "zh": names.get("zh", "") or ((cust or {}).get("label") or ""),
                "en": names.get("en", f"#{i}"),
                "names": localized_names(self.game_names.get("planets", {}).get(str(i), {}),
                                         names.get("zh") or (cust or {}).get("label", ""),
                                         names.get("en") or (cust or {}).get("label") or f"#{i}"),
                "settingsHash": p.get("settingsHash"),
                "sectorId": p.get("sector"),
                "custom": cust,
                "atOrigin": i != 0 and pos.get("x") == 0 and pos.get("y") == 0,
                "sector": names.get("sector", ""),
                "sectorNames": localized_names(self.game_names.get("sectors", {}).get(names.get("sector"), {}),
                                               en=names.get("sector", "")),
                "biome": names.get("biome", ""),
                "terrain": (terrain_by_hash.get(p.get("settingsHash")) or {}).get("setup", ""),
                "terrainHidden": p.get("settingsHash") in hidden_hashes,
                "x": pos.get("x"), "y": pos.get("y"),
                "disabled": bool(p.get("disabled")),
                "baseOwner": base_owner.get(i),
                "owner": cur_owner.get(i),
                "baseEffects": base_eff.get(i, []),
                "effects": cur_eff.get(i, []),
                "campaign": i in campaigns,
                "campaigns": camp_rows.get(i, []),
                "campaignType": camp_rows[i][0]["type"] if camp_rows.get(i) else None,
                "defense": ({k: defenses[i].get(k) for k in ("id", "race", "health", "maxHealth", "startTime", "expireTime")}
                            | {"sources": attackers.get(i, []), "left": max(0, int(defenses[i].get("expireTime") or 0) - war_time)})
                           if i in defenses else None,
                "campaignConfig": ({k: entries[i][k] for k in camp.ALL_CAMPAIGN_KEYS if k in entries[i]} or None) if i in entries else None,
                "campaignNotes": self.war.campaign_notes.get(i, []),
                "defenseState": i in self.war.defense_states,
                "regionDefs": region_defs.get(i, 0),
                "officialRegions": official_regions.get(i, []),
                "regions": region_rows.get(i, []),
                "waypoints": [w for w in p.get("waypoints") or [] if _is_int(w)],
                "configured": i in configured,
            })
        war_meters = self._war_meters(st)
        return {
            "base": base,
            "configBase": self.war.config.get("base", "official"),
            "officialFetchedUtc": (self.war.official or {}).get("fetchedIso"),
            "sequence": snap["sequence"],
            "warTime": snap["status"]["time"],
            "settings": {k: self.war.config.get(k, d) for k, d in
                         (("gweScope", "all"), ("officialAssignments", True), ("officialNews", True),
                          ("configFirst", False), ("autoPairEffects", False), ("liberationRace", "enemy"))},
            "cyberstanReserve": war_meters[SERVER.CYBERSTAN_RESERVE_ID]["override"],
            "warMeters": war_meters,
            "orders": self._orders_state(snap),
            "maxPerPlanet": 32,
            "pairs": camp.valid_pairs({d: v.get("effectType") for d, v in self.war.definitions.items()}),
            "campaignTypes": camp.CAMPAIGN_TYPES,
            "liberationRace": self.war._liberation_race_style(),
            "owners": OWNERS,
            "effects": load_catalog(self.war.data_dir, self.war.definitions, self.game_names),
            "gameTerms": self.game_names.get("terms", {}),
            "gameNameBuild": self.game_names.get("gameBuild"),
            "planets": planets,
            "customPlanets": copy.deepcopy(self.war.config.get("customPlanets") or []),
            "customNotes": {str(k): v for k, v in self.war.campaign_notes.items()
                            if k in custom_by_index or k == -1},
            "baseIndices": sorted(i for i in self._base_indices() if _is_int(i)),
            "terrainPresets": customplanets.TERRAIN_PRESETS,
            "terrainPresetSource": customplanets.PRESET_SOURCE,
            "hiddenTerrains": self.terrains["hidden"],
            "terrainSource": self.terrains["scope"],
            "terrainNameBuild": self.terrains.get("nameBuild"),
            "terrainRegions": {str(h): v for h, v in self._terrain_regions(base).items()},
            "regionCatalog": self._region_catalog(base),
        }

    def preview(self) -> dict:
        validate_snapshot, SnapshotError = SERVER.validate_snapshot, SERVER.SnapshotError
        snap = self.war.build_snapshot()
        problems: list[str] = []
        try:
            validate_snapshot(snap)
        except SnapshotError as error:
            problems.append(str(error))
        defined = {e["id"] for e in snap["galacticWarEffects"]}
        used = {r["galacticEffectId"] for r in snap["status"]["planetActiveEffects"]}
        per: dict[int, int] = defaultdict(int)
        for r in snap["status"]["planetActiveEffects"]:
            per[r["index"]] += 1
        return {
            "ok": not problems,
            "problems": problems,
            "undefined": sorted(used - defined),
            "over32": sorted(i for i, n in per.items() if n > 32),
            "counts": {
                "sequence": snap["sequence"], "time": snap["status"]["time"],
                "gwe": len(snap["galacticWarEffects"]), "planetActiveEffects": len(snap["status"]["planetActiveEffects"]),
                "assignments": len(snap["assignments"]), "news": len(snap["news"]),
            },
            "snapshot": snap,
        }

    # ---------- writes ----------

    def _write_config(self, body: dict, why: str) -> dict:
        path: Path = self.war.config_path
        with self.write_lock:
            backups = self.war.data_dir / "config-backups"
            backups.mkdir(parents=True, exist_ok=True)
            if path.is_file():
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                (backups / f"config-{stamp}.json").write_bytes(path.read_bytes())
                old = sorted(backups.glob("config-*.json"))
                for extra in old[:-MAX_BACKUPS]:
                    extra.unlink(missing_ok=True)
            text = json.dumps(body, ensure_ascii=False, indent=2) + "\n"
            tmp = path.with_name(path.name + ".tmp")
            try:
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, path)
            except OSError:
                # Directory not writable (systemd ReadWritePaths on the file only, or a Docker file mount).
                tmp.unlink(missing_ok=True)
                with path.open("w", encoding="utf-8") as fh:
                    fh.write(text)
            LOG.info("Admin: config.json written (%s).", why)
            self.war.config_mtime = None
            self.war.reload_config()
            snap = self.war.build_snapshot()
        return {"ok": True, "sequence": snap["sequence"]}

    def _validate_effects(self, effects: Any) -> tuple[list[int] | None, str | None]:
        """Accept any integer IDs, in the given order, including duplicates and unknown IDs.

        The only hard rejection is a non-list or a non-integer entry. Risks are warnings
        computed later by campaigns.effect_risk_notes / set_planet.
        """
        if not isinstance(effects, list):
            return None, "effects must be a list"
        out: list[int] = []
        for e in effects:
            if not _is_int(e):
                return None, f"invalid effect id {e!r}"
            out.append(e)
        return out, None

    def set_planet(self, body: dict, *, effect_config: dict | None = None, keep_owner: bool = False) -> tuple[int, dict]:
        index = body.get("index")
        base_eff, base_owner, _infos = self._base_effects(self.war.base_name())
        if not _is_int(index) or index not in base_owner:
            return 400, {"error": "unknown planet index"}
        desired, err = self._validate_effects(body.get("effects"))
        if err:
            return 400, {"error": err}
        owner = body.get("owner")
        if owner is not None and (not _is_int(owner) or owner not in OWNERS):
            return 400, {"error": "owner must be 1, 2, 3, 4 or null"}
        base_list = base_eff.get(index, [])
        entry_old = next((e for e in self.war.config.get("planets") or [] if isinstance(e, dict) and e.get("index") == index), {})
        entry: dict = {"index": index}
        names = self.planet_names.get(index, {})
        cust = next((e for e in self.war.config.get("customPlanets") or [] if isinstance(e, dict) and e.get("index") == index), {})
        entry["name"] = entry_old.get("name") or names.get("en") or cust.get("label") or str(index)
        if owner is not None and owner != base_owner.get(index):
            entry["owner"] = owner
        if keep_owner and "owner" in entry_old:
            entry["owner"] = entry_old["owner"]
        # desired is the full list the panel shows (order and duplicates kept).
        # removeEffects strips every official copy of an id, so if the user wants fewer
        # than the official count of some id, fall back to clearEffects + the exact list.
        desired_c, base_c = Counter(desired), Counter(base_list)
        if effect_config is not None:
            # Agent patch semantics: keep unmentioned overrides and do not turn
            # server-generated auto pairs into permanent explicit effects.
            entry.update(effect_config)
        elif any(desired_c[e] < base_c[e] and desired_c[e] > 0 for e in base_c):
            entry["clearEffects"] = True
            if desired:
                entry["effects"] = list(desired)
        else:
            remove = list(dict.fromkeys(e for e in base_list if e not in desired_c))
            add: list[int] = []
            avail = Counter(base_list)
            for e in desired:
                if avail[e] > 0:
                    avail[e] -= 1
                else:
                    add.append(e)
            if remove:
                entry["removeEffects"] = remove
            if add:
                entry["effects"] = add
        if "note" in entry_old:
            entry["note"] = entry_old["note"]
        code, ckeys, warnings = self._campaign_keys(body, entry_old, entry, base_owner.get(index))
        if code != 200:
            return code, {"error": ckeys}
        entry.update(ckeys)  # type: ignore[arg-type]
        cfg = copy.deepcopy(self.war.config)
        planets = [e for e in cfg.get("planets") or [] if not (isinstance(e, dict) and e.get("index") == index)]
        if any(k in entry for k in ("owner", "removeEffects", "effects", "clearEffects") + camp.ALL_CAMPAIGN_KEYS):
            planets.append(entry)
        planets.sort(key=lambda e: e.get("index", 0) if isinstance(e, dict) else 0)
        cfg["planets"] = planets
        result = self._write_config(cfg, f"planet {index}")
        result["entry"] = entry
        notes = self.war.campaign_notes.get(index, [])
        if any("没有原生分区定义" in n or "缺少原生分区状态" in n for n in notes):
            warnings = [w for w in warnings if "分区" not in w]
        types = {i: d.get("effectType") for i, d in self.war.definitions.items()}
        risk = camp.effect_risk_notes(list(desired), self.war.definitions, types)
        result["warnings"] = list(dict.fromkeys(warnings + notes + risk))
        return 200, result

    def _campaign_keys(self, body: dict, entry_old: dict, entry: dict, base_owner: Any) -> tuple[int, Any, list[str]]:
        """The CPV campaign keys for a planet entry from the panel's "campaign" object.

        Missing "campaign" in the request keeps whatever config.json had (older clients); null or
        {"campaign": false} removes the settings (the legacy owner rule applies again).
        """
        if "campaign" not in body:
            return 200, {k: entry_old[k] for k in camp.ALL_CAMPAIGN_KEYS if k in entry_old}, []
        raw = body.get("campaign")
        if raw is None or raw is False:
            return 200, {}, []
        if not isinstance(raw, dict):
            return 400, "campaign 必须是对象或 null", []
        unknown = [k for k in raw if k not in camp.ALL_CAMPAIGN_KEYS]
        if unknown:
            return 400, "未知的战役字段：" + ", ".join(map(str, unknown)), []
        if raw.get("campaign") is not True and raw.get("force_open") is not True:
            return 200, {}, []
        keys = {k: raw[k] for k in camp.ALL_CAMPAIGN_KEYS if k in raw}
        keys["campaign"] = True
        if keys.get("campaign_type", 0) != 4:
            for k in ("defense_source", "defense_hours", "defense_level", "defense_count"):
                keys.pop(k, None)
        for k in ("initialize_regions", "open_regions", "force_open"):
            if keys.get(k) is False:
                del keys[k]
        try:
            target = camp.normalize_entry({**entry, **keys}, base_owner=base_owner)
        except ValueError as error:
            return 400, str(error), []
        warnings: list[str] = []
        snap = self.war.build_snapshot()
        owners = {p["index"]: p.get("owner") for p in snap["status"]["planetStatus"]}
        if target["campaign_type"] == 4:
            src = target["defense_source"]
            if src not in owners:
                return 400, "进攻来源不在本次战况中", []
            if owners[src] != target["campaign_race"]:
                return 400, f"进攻来源 #{src} 当前归属{OWNERS.get(owners[src], owners[src])}，与所选敌人阵营{OWNERS.get(target['campaign_race'])}不符", []
        if target["campaign_type"] == 3 or target["initialize_regions"] or target["open_regions"]:
            defs = camp.region_definitions(snap["warInfo"], snap["status"]) or []
            if not any(isinstance(r, dict) and r.get("planetIndex") == target["planet"] for r in defs) and not any(
                    isinstance(r, dict) and r.get("planetIndex") == target["planet"] for r in snap["status"].get("planetRegions") or []):
                warnings.append("这颗星没有原生分区定义" + ("，城市分区战会自动改成标准解放" if target["campaign_type"] == 3 else "，分区开关不起作用"))
        return 200, keys, warnings

    # ---------- custom planets ----------

    def _custom_list(self) -> list[dict]:
        return [e for e in copy.deepcopy(self.war.config.get("customPlanets") or []) if isinstance(e, dict)]

    def set_custom_planet(self, body: dict) -> tuple[int, dict]:
        """Add or replace one customPlanets entry (by index). Body: the entry, plus optional "oldIndex"."""
        if not isinstance(body, dict):
            return 400, {"error": "body must be an object"}
        # "oldIndex": the entry being edited (may differ from "index" = rename/renumber).
        # "create": true from the 新建 form: refuse to overwrite an existing entry.
        # Neither: plain update-or-insert by index (an edit that keeps its number).
        raw = {k: v for k, v in body.items() if k not in ("oldIndex", "create")}
        old = body.get("oldIndex")
        create = body.get("create") is True
        if old is not None and not _is_int(old):
            return 400, {"error": "oldIndex 必须是整数"}
        try:
            entry = customplanets.normalize(raw, self._base_indices())
        except ValueError as error:
            return 400, {"error": str(error)}
        lst = self._custom_list()
        existing = {e.get("index") for e in lst}
        if old is not None and old not in existing:
            return 400, {"error": f"#{old} 没有自创星球设置（可能已被删除或改号），请刷新后重试"}
        if entry["index"] in existing and (create or (old is not None and old != entry["index"])):
            return 400, {"error": f"#{entry['index']} 已经有一条自创星球设置；请直接编辑那一条或换个编号"}
        renamed = old is not None and old != entry["index"]
        lst = [e for e in lst if e.get("index") not in (entry["index"], old)]
        if renamed:
            # Other custom entries pointing at the old number follow it.
            for e in lst:
                if isinstance(e.get("waypoints"), list):
                    e["waypoints"] = [entry["index"] if w == old else w for w in e["waypoints"]]
                if e.get("copyRegionsFrom") == old:
                    e["copyRegionsFrom"] = entry["index"]
        lst.append(entry)
        lst.sort(key=lambda e: e.get("index", 0))
        cfg = copy.deepcopy(self.war.config)
        cfg["customPlanets"] = lst
        if renamed:
            # The planet's campaign / effect settings follow it to the new index.
            for e in cfg.get("planets") or []:
                if isinstance(e, dict) and e.get("index") == old:
                    e["index"] = entry["index"]
        result = self._write_config(cfg, f"custom planet {entry['index']}")
        result["entry"] = entry
        result["warnings"] = self.war.campaign_notes.get(entry["index"], [])
        return 200, result

    def delete_custom_planet(self, body: dict) -> tuple[int, dict]:
        index = body.get("index")
        if not _is_int(index):
            return 400, {"error": "index must be an integer"}
        lst = self._custom_list()
        entry = next((e for e in lst if e.get("index") == index), None)
        if entry is None:
            return 200, {"ok": True, "unchanged": True, "sequence": self.war.sequence}
        cfg = copy.deepcopy(self.war.config)
        cfg["customPlanets"] = [e for e in lst if e.get("index") != index]
        if entry.get("mode", "new") == "new" and body.get("keepSettings") is not True:
            cfg["planets"] = [e for e in cfg.get("planets") or [] if not (isinstance(e, dict) and e.get("index") == index)]
        return 200, self._write_config(cfg, f"delete custom planet {index}")

    def set_positions(self, body: dict) -> tuple[int, dict]:
        """Map drag: {"positions": [{"index", "x", "y"}...]}. Existing custom entries get the new
        position (hidden turned off); other base planets get an "override" entry with the position."""
        items = body.get("positions")
        if not isinstance(items, list) or not items:
            return 400, {"error": "positions must be a non-empty list"}
        base = self._base_indices()
        lst = self._custom_list()
        by_index = {e.get("index"): e for e in lst}
        for item in items:
            if not isinstance(item, dict) or not _is_int(item.get("index")):
                return 400, {"error": "every position needs an integer index"}
            idx, x, y = item["index"], item.get("x"), item.get("y")
            if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (x, y)) or abs(x) > 1 or abs(y) > 1:
                return 400, {"error": f"#{idx}：坐标必须是 -1..1 的数字"}
            entry = by_index.get(idx)
            if entry is None:
                if idx not in base:
                    return 400, {"error": f"#{idx} 不在战局里"}
                entry = {"index": idx, "mode": "override"}
                lst.append(entry)
                by_index[idx] = entry
            entry["position"] = {"x": round(x, 4), "y": round(y, 4)}
            entry.pop("hidden", None)
        try:
            lst = customplanets.normalize_list(lst, base)
        except ValueError as error:
            return 400, {"error": str(error)}
        lst.sort(key=lambda e: e.get("index", 0))
        cfg = copy.deepcopy(self.war.config)
        cfg["customPlanets"] = lst
        return 200, self._write_config(cfg, f"positions {len(items)}")

    def set_planet_regions(self, body: dict) -> tuple[int, dict]:
        """City regions of one planet: {"index", "regions": [...] | null}. Stored as the "regions" key of the
        planet's customPlanets entry (an "override" entry is created for a base planet); null removes it."""
        if not isinstance(body, dict) or not _is_int(body.get("index")):
            return 400, {"error": "index must be an integer"}
        idx, regions = body["index"], body.get("regions")
        base = self._base_indices()
        lst = self._custom_list()
        entry = next((e for e in lst if e.get("index") == idx), None)
        if regions is None:
            if entry is None or "regions" not in entry:
                return 200, {"ok": True, "unchanged": True, "sequence": self.war.sequence}
            entry.pop("regions")
            if entry.get("mode") == "override" and not set(entry) - {"index", "mode", "label", "note"}:
                lst = [e for e in lst if e is not entry]
        else:
            try:
                regions = customplanets.normalize_regions(regions)
            except ValueError as error:
                return 400, {"error": str(error)}
            if entry is None:
                if idx not in base:
                    return 400, {"error": f"#{idx} 不在战局里"}
                entry = {"index": idx, "mode": "override"}
                lst.append(entry)
            entry["regions"] = regions
            entry.pop("copyRegionsFrom", None)
        try:
            lst = customplanets.normalize_list(lst, base)
        except ValueError as error:
            return 400, {"error": str(error)}
        lst.sort(key=lambda e: e.get("index", 0))
        cfg = copy.deepcopy(self.war.config)
        cfg["customPlanets"] = lst
        result = self._write_config(cfg, f"regions {idx}")
        result["warnings"] = self.war.campaign_notes.get(idx, [])
        return 200, result

    def _region_catalog(self, base: str) -> list[dict]:
        """Every official region definition in the base WarInfo, with names (community) and owner planet."""
        info, _s, _a, _n, _f = self.war._base_bodies(base)
        out = []
        for r in info.get("planetRegions") or []:
            if not isinstance(r, dict) or not _is_int(r.get("settingsHash")):
                continue
            named = self.region_names.get(r["settingsHash"], {})
            pn = self.planet_names.get(r.get("planetIndex"), {})
            out.append({"settingsHash": r["settingsHash"], "planetIndex": r.get("planetIndex"),
                        "planetZh": pn.get("zh", ""), "planetEn": pn.get("en", ""),
                        "planetNames": localized_names(self.game_names.get("planets", {}).get(str(r.get("planetIndex")), {}),
                                                       pn.get("zh", ""), pn.get("en", "")),
                        "regionIndex": r.get("regionIndex"), "regionSize": r.get("regionSize"),
                        "sizeZh": REGION_SIZE_ZH.get(r.get("regionSize"), ""), "maxHealth": r.get("maxHealth"),
                        "flags": r.get("flags"), "damageMultiplier": r.get("damageMultiplier"),
                        "name": named.get("en") or "",
                        "names": localized_names(self.game_names.get("regions", {}).get(str(r["settingsHash"]), {}),
                                                 en=named.get("en") or "")})
        return out

    def restart_defense(self, body: dict) -> tuple[int, dict]:
        index = body.get("index")
        if not _is_int(index):
            return 400, {"error": "index must be an integer"}
        restarted = self.war.restart_defense(index)
        if restarted:
            self.war.build_snapshot()
        return 200, {"ok": True, "restarted": restarted, "sequence": self.war.sequence}

    def reset_planet(self, body: dict) -> tuple[int, dict]:
        index = body.get("index")
        if not _is_int(index):
            return 400, {"error": "index must be an integer"}
        cfg = copy.deepcopy(self.war.config)
        before = len(cfg.get("planets") or [])
        cfg["planets"] = [e for e in cfg.get("planets") or [] if not (isinstance(e, dict) and e.get("index") == index)]
        if len(cfg["planets"]) == before:
            return 200, {"ok": True, "unchanged": True, "sequence": self.war.sequence}
        return 200, self._write_config(cfg, f"reset planet {index}")

    def page_defaults(self, body: dict) -> tuple[int, dict]:
        """Preview/apply one page's no-override baseline, never replace the whole config."""
        from ai_api import revision

        pages = ("list", "map", "orders", "custom", "settings")
        if (body.get("page") not in pages or type(body.get("apply", False)) is not bool
                or set(body) - {"page", "apply", "expectedRevision"}):
            return 400, {"error": "无效的恢复页面或参数"}
        page, rev = body["page"], revision(self.war)
        if body.get("apply") and body.get("expectedRevision") != rev:
            return 409, {"error": "预览后战局已更新，请重新预览再恢复。"}
        cfg = copy.deepcopy(self.war.config)
        custom = cfg.get("customPlanets") or []
        planets = cfg.get("planets") or []
        affected = {}

        def strip_custom(keys: set[str]) -> None:
            kept, changed = [], []
            for entry in custom:
                if not isinstance(entry, dict) or not keys.intersection(entry):
                    kept.append(entry)
                    continue
                changed.append(entry.get("index"))
                cleaned = {k: v for k, v in entry.items() if k not in keys}
                # A pure generated override has nothing left to apply. Keep custom
                # labels/notes and new planets even when removing their map positions.
                if cleaned.get("mode") != "override" or set(cleaned) - {"index", "mode"}:
                    kept.append(cleaned)
            if changed:
                cfg["customPlanets"] = kept
            affected["indices"] = changed

        if page == "list":
            affected["planetEntries"] = len(planets)
            affected["planetIndices"] = [p.get("index") for p in planets if isinstance(p, dict)]
            if planets:
                cfg["planets"] = []
            strip_custom({"regions", "copyRegionsFrom"})
        elif page == "map":
            strip_custom({"position", "hidden"})
        elif page == "custom":
            affected["indices"] = [p.get("index") for p in custom if isinstance(p, dict)]
            base_indices = self._base_indices()
            removed = {p["index"] for p in custom if isinstance(p, dict) and _is_int(p.get("index"))
                       and p.get("mode", "new") == "new" and p["index"] not in base_indices}
            kept = [p for p in planets if not (isinstance(p, dict) and p.get("index") in removed)]
            affected["removedPlanets"] = sorted(removed)
            affected["linkedPlanetEntries"] = len(planets) - len(kept)
            if custom:
                cfg["customPlanets"] = []
            if len(kept) != len(planets):
                cfg["planets"] = kept
        elif page == "orders":
            for k in ("assignments", "news"):
                affected[k] = len(cfg.get(k) or [])
                if cfg.get(k):
                    cfg[k] = []
        defaults = ({"officialAssignments": True, "officialNews": True, "configFirst": False} if page == "orders"
                    else {"base": "official", "gweScope": "all", "autoPairEffects": False, "liberationRace": "enemy"} if page == "settings" else {})
        if defaults:
            affected["settings"] = {k: v for k, v in defaults.items() if cfg.get(k, v) != v}
            cfg.update(affected["settings"])
        changed = cfg != self.war.config
        response = {"ok": True, "page": page, "revision": rev, "changed": changed, "affected": affected}
        if body.get("apply") and changed:
            response.update(self._write_config(cfg, f"restore page defaults: {page}"))
            response["revision"] = revision(self.war)
        return 200, response

    def import_config(self, body: dict) -> tuple[int, dict]:
        if not isinstance(body, dict):
            return 400, {"error": "config must be a JSON object"}
        if "planets" in body and not isinstance(body["planets"], list):
            return 400, {"error": "planets must be a list"}
        if body.get("base", "official") not in ("official", "frozen"):
            return 400, {"error": "base must be official or frozen"}
        _eff, owners, _infos = self._base_effects(self.war.base_name())
        for e in body.get("planets") or []:
            if not isinstance(e, dict) or not _is_int(e.get("index")):
                return 400, {"error": "every planet entry needs an integer index"}
            if camp.has_campaign_config(e):
                try:
                    camp.normalize_entry(e, base_owner=owners.get(e["index"]))
                except ValueError as error:
                    return 400, {"error": f"星球 #{e['index']}：{error}"}
        if "customPlanets" in body:
            try:
                body["customPlanets"] = customplanets.normalize_list(body["customPlanets"], self._base_indices())
            except ValueError as error:
                return 400, {"error": "customPlanets：" + str(error)}
        if body.get("liberationRace", "enemy") not in ("enemy", "superEarth"):
            return 400, {"error": "liberationRace must be enemy or superEarth"}
        custom = body.get("customEffects", [])
        if not isinstance(custom, list):
            return 400, {"error": "customEffects must be a list"}
        try:
            if "globalResources" in body:
                SERVER.normalize_global_resources(body["globalResources"])
            body["assignments"] = self._normalize_order_list(body.get("assignments"), required=False)
            if "news" in body:
                body["news"] = self._normalize_news_list(body.get("news"))
        except ValueError as error:
            return 400, {"error": str(error)}
        return 200, self._write_config(body, "import")

    def settings(self, body: dict) -> tuple[int, dict]:
        cfg = copy.deepcopy(self.war.config)
        if "globalResources" in body:
            try:
                cfg["globalResources"] = SERVER.normalize_global_resources(body["globalResources"])
            except ValueError as error:
                return 400, {"error": str(error)}
        if "warMeter" in body or "cyberstanReserve" in body:
            if len(body.keys() & {"globalResources", "warMeter", "cyberstanReserve"}) > 1:
                return 400, {"error": "send only one global resource update"}
            request = body.get("warMeter", {"id32": SERVER.CYBERSTAN_RESERVE_ID, "override": body.get("cyberstanReserve")})
            try:
                cfg["globalResources"] = self._war_meter_override(cfg.get("globalResources", []), request)
            except ValueError as error:
                return 400, {"error": str(error)}
        if "base" in body:
            if body["base"] not in ("official", "frozen"):
                return 400, {"error": "base must be official or frozen"}
            cfg["base"] = body["base"]
        if "gweScope" in body:
            if body["gweScope"] not in ("all", "used"):
                return 400, {"error": "gweScope must be all or used"}
            cfg["gweScope"] = body["gweScope"]
        if "liberationRace" in body:
            if body["liberationRace"] not in ("enemy", "superEarth"):
                return 400, {"error": "liberationRace must be enemy or superEarth"}
            cfg["liberationRace"] = body["liberationRace"]
        for key in ("officialAssignments", "officialNews", "configFirst", "autoPairEffects"):
            if key in body:
                if not isinstance(body[key], bool):
                    return 400, {"error": f"{key} must be true or false"}
                cfg[key] = body[key]
        return 200, self._write_config(cfg, "settings")

    @staticmethod
    def _war_meter_override(resources: list[dict], request: Any) -> list[dict]:
        if not isinstance(request, dict) or request.keys() != {"id32", "override"}:
            raise ValueError("invalid war meter update")
        ident, override = request["id32"], request["override"]
        if not _is_int(ident) or ident not in SERVER.WAR_METER_PRESETS:
            raise ValueError("unknown war meter ID")
        rows = {row["id32"]: row for row in resources}
        if override is None:
            rows.pop(ident, None)
        else:
            if not isinstance(override, dict) or override.keys() != {"currentValue", "maxValue", "changePerSecond"}:
                raise ValueError("invalid war meter values")
            rows[ident] = dict(override, id32=ident, flags=rows.get(ident, {}).get("flags", 0))
        return SERVER.normalize_global_resources(list(rows.values()))

    def _war_meters(self, status: dict) -> dict:
        overrides = {r["id32"]: r for r in self.war.config.get("globalResources", [])}
        active = {r["id32"]: r for r in status.get("globalResources") or []}
        return {ident: {"override": overrides.get(ident), "active": active.get(ident),
                        "defaults": {"currentValue": current, "maxValue": maximum, "changePerSecond": 0}}
                for ident, (current, maximum) in SERVER.WAR_METER_PRESETS.items()}

    def _orders_state(self, snap: dict) -> dict:
        war_time = snap["status"]["time"]
        cfg_asg = [a for a in (self.war.config.get("assignments") or []) if isinstance(a, dict)]
        cfg_news = [n for n in (self.war.config.get("news") or []) if isinstance(n, dict)]
        live = [a for a in (snap.get("assignments") or []) if isinstance(a, dict)]
        official = []
        if self.war.base_name() == "official" and self.war.official:
            official = self.war._official_assignments(
                copy.deepcopy(self.war.official.get("assignments") or []),
                self.war.official.get("fetchedUtc") or 0,
            )
        official_news = []
        if self.war.base_name() == "official" and self.war.official:
            official_news = [n for n in (self.war.official.get("news") or []) if isinstance(n, dict)]
        stale = bool(official_news) and all(
            _is_int(n.get("published")) and n["published"] < war_time - 1_000_000 for n in official_news
        )
        decorated = []
        for raw in cfg_asg:
            row = copy.deepcopy(raw)
            left = orders.remaining(raw, war_time)
            row["_expiresIn"] = left
            row["_expired"] = left is not None and left <= 0
            row["_kind"] = orders.kind_of(raw)
            decorated.append(row)
        return {
            "kinds": orders.kinds_public(),
            "templates": orders.TASK_TEMPLATES,
            "medalId32": orders.MEDAL_ID32,
            "max": orders.MAX_ASSIGNMENTS,
            "maxTasks": orders.MAX_TASKS,
            "maxRewards": orders.MAX_REWARDS,
            "titleBytes": orders.TITLE_BYTES,
            "briefBytes": orders.BRIEF_BYTES,
            "assignments": decorated,
            "news": cfg_news,
            "snapshot": live,
            "officialCount": len(official) if self.war.config.get("officialAssignments", True) is not False else 0,
            "officialPresent": len(official),
            "officialNewsCount": len(official_news),
            "staleOfficialNews": stale,
            "warTime": war_time,
        }

    def _normalize_order_list(self, raw: Any, required: bool = True) -> list:
        if raw is None and not required:
            return list(self.war.config.get("assignments") or [])
        if raw is None:
            raw = []
        if not isinstance(raw, list):
            raise ValueError("assignments 必须是数组")
        if len(raw) > orders.MAX_ASSIGNMENTS:
            raise ValueError(f"自定义指令最多 {orders.MAX_ASSIGNMENTS} 条")
        snap = self.war.build_snapshot()
        war_time = snap["status"]["time"]
        planets = {p.get("index") for p in (snap.get("warInfo") or {}).get("planetInfos") or [] if isinstance(p, dict) and _is_int(p.get("index"))}
        out: list[dict] = []
        seen: set[int] = set()
        for i, item in enumerate(raw):
            try:
                norm = orders.normalize(item, war_time, planets, seen)
            except ValueError as error:
                raise ValueError(f"指令 {i + 1}：{error}") from error
            seen.add(norm["id32"])
            out.append(norm)
        return out

    def _normalize_news_list(self, raw: Any) -> list:
        if raw is None:
            return list(self.war.config.get("news") or [])
        if not isinstance(raw, list):
            raise ValueError("news 必须是数组")
        if len(raw) > orders.MAX_ASSIGNMENTS:
            raise ValueError(f"新闻最多 {orders.MAX_ASSIGNMENTS} 条（HellForge 只取 16 条）")
        snap = self.war.build_snapshot()
        war_time = snap["status"]["time"]
        out: list[dict] = []
        seen: set[int] = set()
        for i, item in enumerate(raw):
            try:
                norm = orders.normalize_news(item, war_time)
            except ValueError as error:
                raise ValueError(f"新闻 {i + 1}：{error}") from error
            if norm["id"] in seen:
                raise ValueError(f"新闻 id {norm['id']} 重复")
            seen.add(norm["id"])
            out.append(norm)
        return out

    def set_orders(self, body: dict) -> tuple[int, dict]:
        if not isinstance(body, dict):
            return 400, {"error": "body 必须是对象"}
        cfg = copy.deepcopy(self.war.config)
        try:
            if "assignments" in body:
                cfg["assignments"] = self._normalize_order_list(body.get("assignments"))
            if "news" in body:
                cfg["news"] = self._normalize_news_list(body.get("news"))
        except ValueError as error:
            return 400, {"error": str(error)}
        if "assignments" not in body and "news" not in body:
            return 400, {"error": "请提供 assignments 或 news"}
        official = 0
        if cfg.get("officialAssignments", True) is not False and self.war.base_name() == "official" and self.war.official:
            official = len(self.war._official_assignments(
                copy.deepcopy(self.war.official.get("assignments") or []),
                self.war.official.get("fetchedUtc") or 0,
            ))
        custom_live = 0
        snap = self.war.build_snapshot()  # current, before write; use war time only
        war_time = snap["status"]["time"]
        for raw in cfg.get("assignments") or []:
            if isinstance(raw, dict) and (orders.remaining(raw, war_time) or 0) > 0:
                custom_live += 1
        warnings: list[str] = []
        if official + custom_live > orders.MAX_ASSIGNMENTS:
            warnings.append(
                f"官方指令 {official} 条加自定义 {custom_live} 条超过 {orders.MAX_ASSIGNMENTS}，快照只会保留前 {orders.MAX_ASSIGNMENTS} 条。"
                "可在本页关闭「附带官方指令」，或打开「自定义排在前面」。"
            )
        result = self._write_config(cfg, "orders")
        result["warnings"] = warnings
        result["assignments"] = cfg.get("assignments") or []
        result["news"] = cfg.get("news") or []
        return 200, result

