#!/usr/bin/env python3
"""HellForge war server: GET /v1/snapshot and the three mission report endpoints.

Builds a schema-1 war 801 snapshot from a base war (config "base": "official"
= the official Status/WarInfo/assignments/news saved by tools/refresh_official.py,
or "frozen" = HellForge's 2026-10-14 war-data.json), the complete official
GalacticWarEffects catalogue (315 definitions, exact official records), and a
hot-reloaded config.json. status.time advances one second per wall-clock second
from the base's fetch time.

Contract: HellForge 0.5.0-beta docs/hellforge-war.md, HellForgeWar.Validate and
LiveWar.Validate. The server process itself never talks to Arrowhead or to
war.hf-mod.com; only tools/refresh_official.py reads the official API.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import math
import os
import signal
import sys
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import campaigns as camp
import customplanets  # beside server.py
import orders  # beside server.py

SCHEMA = 1
WAR_ID = 801
MAX_EFFECTS_PER_PLANET = 32
MAX_ENTRIES = 16  # HellForge serves at most 16 major orders / dispatches
MAX_GLOBAL_RESOURCES = 16  # War Status capacity in game build 25480438
CYBERSTAN_RESERVE_ID = 1053905445
DARK_ENERGY_ID = 194773219
ILLUMINATE_FLEET_ID = 175685818
# Starting values for a new override. Dark energy and fleet counts are from
# the archived 2025-04-28 and 2025-05-30 official Status responses.
WAR_METER_PRESETS = {
    CYBERSTAN_RESERVE_ID: (200_000_000, 200_000_000),
    DARK_ENERGY_ID: (108_793, 1_000_000),
    ILLUMINATE_FLEET_ID: (1_081_049, 40_000_000),
}
BASES = ("official", "frozen")
DEFAULT_BASE = "official"
OFFICIAL_DIR = "official"
DIFFICULTY_MIN, DIFFICULTY_MAX = 1, 11
SUPER_EARTH = 1
CAMPAIGN_LIBERATION = 0
CAMPAIGN_DEFENSE = 4
ENEMY_RACES = (2, 3, 4)
# config "liberationRace": "enemy" (default, CPV: campaign race = the enemy) or "superEarth"
# (official API / HellForge PlanetModifiers: liberation and region campaigns carry race 1).
LIBERATION_RACE_STYLES = ("enemy", "superEarth")

# Official keys of a GalacticWarEffects record (HellForge galactic-war-effects.json).
GWE_KEYS = (
    "id",
    "gameplayEffectId32",
    "effectType",
    "flags",
    "nameHash",
    "descriptionFluffHash",
    "descriptionGamePlayLongHash",
    "descriptionGamePlayShortHash",
    "valueTypes",
    "values",
)

# HellForge PlanetModifiers.NoMissions, plus Calypso's 1190 (unreachable). Warning only.
MISSION_SUPPRESSING = frozenset({1228, 1229, 1230, 1241, 1252, 1352, 1418, 1190})

LOG = logging.getLogger("hf-war")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(dt: datetime | None = None) -> str:
    return (dt or utcnow()).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(text: str) -> datetime:
    text = text.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text).astimezone(timezone.utc)


# --- HellForge validator port (HellForgeWar.Validate + LiveWar.Validate) ---

class SnapshotError(ValueError):
    """A snapshot the HellForge backend would refuse."""


def _is_array(body: dict, name: str) -> bool:
    return isinstance(body.get(name), list)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def normalize_global_resources(rows: Any) -> list[dict]:
    if not isinstance(rows, list) or len(rows) > MAX_GLOBAL_RESOURCES:
        raise ValueError(f"globalResources must be an array of at most {MAX_GLOBAL_RESOURCES} records")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"id32", "currentValue", "maxValue", "flags", "changePerSecond"}:
            raise ValueError("each global resource needs id32, currentValue, maxValue, flags and changePerSecond")
        ident, current, maximum, flags, rate = (row[k] for k in
                                                  ("id32", "currentValue", "maxValue", "flags", "changePerSecond"))
        if not _is_int(ident) or not 0 < ident <= 0xFFFFFFFF or ident in seen:
            raise ValueError("global resource IDs must be unique nonzero uint32 values")
        if not _is_int(current) or not _is_int(maximum) or not 0 <= current <= maximum <= 0x7FFFFFFF or maximum == 0:
            raise ValueError("global resource values must be integers with 0 <= currentValue <= maxValue and maxValue > 0")
        if (not _is_int(flags) or not 0 <= flags <= 0xFFFFFFFF or
                type(rate) not in (int, float) or not -0x7FFFFFFF <= rate <= 0x7FFFFFFF or not math.isfinite(rate)):
            raise ValueError("invalid global resource flags or changePerSecond")
        seen.add(ident)
    return rows


def validate_snapshot(snapshot: Any) -> None:
    """Raise SnapshotError if HellForgeWar.Validate / LiveWar.Validate would reject this.

    Port of HellForge.LocalBackend.HellForgeWar.Validate (HellForgeWar.cs 165-176)
    and LiveWar.Validate (LiveWar.cs 133-143). generatedUtc is in the published
    contract but is not checked by the backend parser.
    """
    if not isinstance(snapshot, dict):
        raise SnapshotError("the snapshot is not a JSON object")
    schema = snapshot.get("schema")
    if not _is_int(schema) or schema != SCHEMA:
        raise SnapshotError(f"the snapshot is not schema {SCHEMA}")
    war_id = snapshot.get("warId")
    if not _is_int(war_id) or war_id != WAR_ID:
        raise SnapshotError(f"the snapshot is not war {WAR_ID}")
    sequence = snapshot.get("sequence")
    if not _is_int(sequence):
        raise SnapshotError("the snapshot has no sequence")
    info = snapshot.get("warInfo")
    live = snapshot.get("status")
    if not isinstance(info, dict) or not isinstance(live, dict):
        raise SnapshotError("the snapshot has no warInfo or status")
    validate_war_bodies(info, live)
    if not _is_array(snapshot, "galacticWarEffects") or not _is_array(snapshot, "assignments") or not _is_array(snapshot, "news"):
        raise SnapshotError("the snapshot has no galacticWarEffects, assignments or news")


def validate_war_bodies(info: dict, live: dict) -> None:
    """LiveWar.Validate: war 801, status.time > 0, planetInfos non-empty, planetStatus and campaigns arrays."""
    if not isinstance(info, dict) or not isinstance(live, dict):
        raise SnapshotError("not JSON objects")
    info_war = info.get("warId")
    live_war = live.get("warId")
    if not _is_int(info_war) or info_war != WAR_ID or not _is_int(live_war) or live_war != WAR_ID:
        raise SnapshotError(f"the live war is not war {WAR_ID}")
    seconds = live.get("time")
    if not _is_int(seconds) or seconds <= 0:
        raise SnapshotError("no war time")
    if (
        not _is_array(info, "planetInfos")
        or len(info["planetInfos"]) == 0
        or not _is_array(live, "planetStatus")
        or not _is_array(live, "campaigns")
    ):
        raise SnapshotError("missing planets or campaigns")


# --- snapshot builder ---

def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def definition_has_values(entry: dict) -> bool:
    values = entry.get("values")
    return isinstance(values, list) and len(values) > 0


def sanitize_definition(entry: dict) -> dict | None:
    if not isinstance(entry, dict) or not _is_int(entry.get("id")) or entry["id"] <= 0:
        return None
    if not _is_int(entry.get("effectType")):
        return None
    if not definition_has_values(entry):
        return None
    # Keep the record as served (official key order and every array exactly); copy only.
    return copy.deepcopy(entry)


def definitions_paths(data_dir: Path) -> list[Path]:
    """Files whose change triggers a definitions reload."""
    return [data_dir / OFFICIAL_DIR / "galactic-war-effects.json", data_dir / "galactic-war-effects.json"]


def _effects_list(body: Any) -> list:
    if isinstance(body, list):
        return body
    if isinstance(body, dict) and isinstance(body.get("effects"), list):
        return body["effects"]
    return []


def load_definitions(data_dir: Path, custom: list | None = None) -> dict[int, dict]:
    """Effect definitions by id.

    1. config "customEffects" (your own ids, 90000+; same id replaces an official one)
    2. data/official/galactic-war-effects.json: the official /api/WarSeason/GalacticWarEffects
       array (315 records), kept byte-for-byte in value (no field rewritten)
    3. data/galactic-war-effects.json: HellForge's 25 subfaction records, only for ids the
       official file lacks (normally none)
    Records with no values are skipped.
    """
    merged: dict[int, dict] = {}

    def add_list(items: list, source: str, override: bool = False) -> None:
        added = 0
        skipped = 0
        for raw in items:
            clean = sanitize_definition(raw)
            if clean is None:
                skipped += 1
                continue
            eid = clean["id"]
            if eid in merged and not override:
                continue
            merged[eid] = clean
            added += 1
        LOG.info("Loaded %s effect definitions from %s (%s skipped)", added, source, skipped)

    if custom:
        add_list(custom, "config customEffects", override=True)
    official = data_dir / OFFICIAL_DIR / "galactic-war-effects.json"
    if official.is_file():
        add_list(_effects_list(load_json(official)), str(official.relative_to(data_dir)))
    else:
        LOG.error("No %s: run tools/refresh_official.py. Only fallback definitions are served.", official)
    legacy = data_dir / "galactic-war-effects.json"
    if legacy.is_file():
        add_list(_effects_list(load_json(legacy)), legacy.name)
    return merged


def load_official(data_dir: Path) -> dict:
    """The official base saved by tools/refresh_official.py (data/official/)."""
    folder = data_dir / OFFICIAL_DIR
    meta = load_json(folder / "meta.json")
    info = load_json(folder / "warinfo.json")
    live = load_json(folder / "status.json")
    validate_war_bodies(info, live)
    fetched = parse_utc(str(meta.get("fetchedUtc") or ""))
    assignments = load_json(folder / "assignments.json") if (folder / "assignments.json").is_file() else []
    news = load_json(folder / "news.json") if (folder / "news.json").is_file() else []
    return {
        "warInfo": info,
        "status": live,
        "assignments": assignments if isinstance(assignments, list) else [],
        "news": news if isinstance(news, list) else [],
        "fetchedUtc": fetched.timestamp(),
        "fetchedIso": utc_iso(fetched),
    }


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def original_owner(original: dict, index: int) -> int | None:
    return next((p.get("owner") for p in original["planetStatus"] if p.get("index") == index), None)


def load_frozen(data_dir: Path) -> dict:
    path = data_dir / "war-data.json"
    body = load_json(path)
    if not isinstance(body.get("warInfo"), dict) or not isinstance(body.get("status"), dict):
        raise SnapshotError(f"{path} has no warInfo or status")
    return body


class WarState:
    """Hot-reloaded config + base war + definitions, persisted sequence / time origin, in-memory tickets."""

    def __init__(self, data_dir: Path, config_path: Path, state_path: Path):
        self.data_dir = data_dir
        self.config_path = config_path
        self.state_path = state_path
        self._lock = threading.RLock()
        self.frozen = load_frozen(data_dir)
        self.official: dict | None = None
        self.official_mtime: float | None = None
        self.official_error: str | None = None
        self.definitions: dict[int, dict] = {}
        self.definitions_key: tuple | None = None
        self.config: dict = {"planets": [], "assignments": [], "news": []}
        self.config_mtime: float | None = None
        self.sequence = 1
        self.time_origin_war = int(self.frozen["status"]["time"])
        fetched = ((self.frozen.get("source") or {}).get("fetchedUtc") or "")
        try:
            origin = parse_utc(fetched) if fetched else utcnow()
        except ValueError:
            origin = utcnow()
        self.time_origin_utc = origin.timestamp()
        self.last_time: dict[str, int] = {}
        self.tickets: dict[str, dict] = {}
        # CPV-style campaigns: stable ids per planet and defense event state, kept in state.json.
        self.campaign_ids: dict[int, int] = {}
        self.defense_states: dict[int, dict] = {}
        self.campaign_notes: dict[int, list[str]] = {}
        self.custom_indices: set[int] = set()
        self._load_state()
        self.reload_config(force=True)
        self._reload_official(force=True)
        self._reload_definitions(force=True)

    def _load_state(self) -> None:
        if not self.state_path.is_file():
            self._save_state()
            LOG.info(
                "Frozen-base time origin: war t=%s at %s (frozen fetch or first start)",
                self.time_origin_war,
                utc_iso(datetime.fromtimestamp(self.time_origin_utc, timezone.utc)),
            )
            return
        try:
            saved = load_json(self.state_path)
        except (OSError, json.JSONDecodeError) as error:
            LOG.warning("Ignored unreadable state file (%s)", error)
            return
        if _is_int(saved.get("sequence")) and saved["sequence"] >= 1:
            self.sequence = saved["sequence"]
        if _is_int(saved.get("time_origin_war")) and saved["time_origin_war"] > 0:
            self.time_origin_war = saved["time_origin_war"]
        if isinstance(saved.get("time_origin_utc"), str):
            try:
                self.time_origin_utc = parse_utc(saved["time_origin_utc"]).timestamp()
            except ValueError:
                pass
        if isinstance(saved.get("last_time"), dict):
            self.last_time = {k: v for k, v in saved["last_time"].items() if _is_int(v)}
        if isinstance(saved.get("campaign_ids"), dict):
            for key, value in saved["campaign_ids"].items():
                try:
                    if _is_int(value) and 0 < value < 2**31:
                        self.campaign_ids[int(key)] = value
                except ValueError:
                    continue
        if isinstance(saved.get("defense_states"), dict):
            for key, value in saved["defense_states"].items():
                try:
                    pid = int(key)
                except ValueError:
                    continue
                if (isinstance(value, dict) and isinstance(value.get("signature"), list) and _is_int(value.get("id"))
                        and isinstance(value.get("start"), (int, float)) and isinstance(value.get("expire"), (int, float))):
                    self.defense_states[pid] = value
        LOG.info(
            "Loaded state: sequence %s, frozen-base time origin war t=%s at %s",
            self.sequence,
            self.time_origin_war,
            utc_iso(datetime.fromtimestamp(self.time_origin_utc, timezone.utc)),
        )

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "sequence": self.sequence,
            "time_origin_war": self.time_origin_war,
            "time_origin_utc": utc_iso(datetime.fromtimestamp(self.time_origin_utc, timezone.utc)),
            "last_time": self.last_time,
        }
        # Optional keys (an older server ignores them; an older state.json simply lacks them).
        if self.campaign_ids:
            payload["campaign_ids"] = {str(k): v for k, v in sorted(self.campaign_ids.items())}
        if self.defense_states:
            payload["defense_states"] = {str(k): v for k, v in sorted(self.defense_states.items())}
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.state_path)

    def _bump(self, why: str) -> None:
        self.sequence += 1
        self._save_state()
        LOG.info("%s; sequence is now %s.", why, self.sequence)

    # --- base war ---

    def base_name(self) -> str:
        base = self.config.get("base", DEFAULT_BASE)
        if base not in BASES:
            LOG.warning("Config base %r is not one of %s; using %s.", base, BASES, DEFAULT_BASE)
            base = DEFAULT_BASE
        if base == "official" and self.official is None:
            LOG.warning("Official base unavailable (%s); serving the frozen base.", self.official_error or "not loaded")
            return "frozen"
        return base

    def _reload_official(self, force: bool = False) -> bool:
        meta = self.data_dir / OFFICIAL_DIR / "meta.json"
        mtime = _mtime(meta)
        if mtime is None:
            if force:
                self.official_error = f"no {meta}; run tools/refresh_official.py"
                LOG.warning("No official base yet (%s).", self.official_error)
            return False
        if not force and mtime == self.official_mtime:
            return False
        try:
            body = load_official(self.data_dir)
        except (OSError, json.JSONDecodeError, SnapshotError, ValueError) as error:
            self.official_error = str(error)
            LOG.error("Official base not loaded (%s); the last good one stays.", error)
            self.official_mtime = mtime
            return False
        with self._lock:
            self.official = body
            self.official_mtime = mtime
            self.official_error = None
            LOG.info(
                "Official base loaded: fetched %s, war t=%s, %s planets, %s planetActiveEffects, %s assignments, %s news.",
                body["fetchedIso"], body["status"]["time"], len(body["warInfo"]["planetInfos"]),
                len(body["status"].get("planetActiveEffects") or []), len(body["assignments"]), len(body["news"]),
            )
            if not force and self.config.get("base", DEFAULT_BASE) == "official":
                self._bump("Official base refreshed")
        return True

    def _reload_definitions(self, force: bool = False) -> bool:
        custom = self.config.get("customEffects")
        custom = custom if isinstance(custom, list) else []
        key = (tuple(_mtime(p) for p in definitions_paths(self.data_dir)), json.dumps(custom, sort_keys=True))
        if not force and key == self.definitions_key:
            return False
        try:
            defs = load_definitions(self.data_dir, custom)
        except (OSError, json.JSONDecodeError) as error:
            LOG.error("Definitions not reloaded (%s); the last good ones stay.", error)
            self.definitions_key = key
            return False
        with self._lock:
            changed = defs != self.definitions
            self.definitions = defs
            self.definitions_key = key
            if changed and not force:
                self._bump(f"Effect definitions reloaded ({len(defs)})")
        return changed

    def war_time(self, base: str | None = None) -> int:
        base = base or self.base_name()
        if base == "official" and self.official is not None:
            now = int(self.official["status"]["time"]) + max(0, int(time.time() - self.official["fetchedUtc"]))
        else:
            now = self.time_origin_war + max(0, int(time.time() - self.time_origin_utc))
        # Never go back within one base (a restart or an older refresh).
        last = self.last_time.get(base, 0)
        if now < last:
            now = last
        elif now - last >= 60:
            self.last_time[base] = now
            self._save_state()
        return now

    def reload_config(self, force: bool = False) -> bool:
        if not self.config_path.is_file():
            if force:
                LOG.warning("No config at %s; serving the %s base with no extra effects.", self.config_path, DEFAULT_BASE)
            return False
        mtime = self.config_path.stat().st_mtime
        if not force and mtime == self.config_mtime:
            return False
        try:
            body = load_json(self.config_path)
        except (OSError, json.JSONDecodeError) as error:
            LOG.error("Config not reloaded (%s); the last good one stays.", error)
            return False
        if not isinstance(body, dict):
            LOG.error("Config is not a JSON object; the last good one stays.")
            return False
        if "globalResources" in body:
            try:
                normalize_global_resources(body["globalResources"])
            except ValueError as error:
                LOG.error("Config not reloaded (%s); the last good one stays.", error)
                return False
        with self._lock:
            changed = force or body != self.config
            self.config = body
            self.config_mtime = mtime
            if changed and not force:
                self._bump("Config reloaded")
            elif force:
                LOG.info("Config loaded from %s (base %s).", self.config_path, body.get("base", DEFAULT_BASE))
        return changed

    def refresh_sources(self) -> None:
        with self._lock:
            self.reload_config()
            self._reload_official()
            self._reload_definitions()

    def build_snapshot(self) -> dict:
        with self._lock:
            self.refresh_sources()
            return self._build_locked()

    def preview_copy(self) -> WarState:
        """Detached state for proposed changes; never reloads or persists live files."""
        with self._lock:
            return PreviewWarState(self)

    def _base_bodies(self, base: str) -> tuple[dict, dict, list, list, float]:
        if base == "official" and self.official is not None:
            src = self.official
            return (copy.deepcopy(src["warInfo"]), copy.deepcopy(src["status"]),
                    copy.deepcopy(src["assignments"]), copy.deepcopy(src["news"]), src["fetchedUtc"])
        return copy.deepcopy(self.frozen["warInfo"]), copy.deepcopy(self.frozen["status"]), [], [], self.time_origin_utc

    @staticmethod
    def _drop_official_assignment_events(status: dict, official_assignments: list) -> None:
        """When official assignments are hidden, drop their briefing globalEvents too."""
        official_ids = {a.get("id32") for a in official_assignments if isinstance(a, dict) and a.get("id32")}
        if not official_ids:
            return
        events = status.get("globalEvents") or []
        status["globalEvents"] = [
            e for e in events
            if not (isinstance(e, dict) and e.get("assignmentId32") in official_ids)
        ]

    @staticmethod
    def _official_assignments(items: list, fetched: float) -> list:
        """Official v2 assignments with expiresIn counted down since the fetch; ended ones dropped."""
        elapsed = max(0, int(time.time() - fetched))
        out = []
        for item in items:
            if not isinstance(item, dict):
                continue
            left = item.get("expiresIn")
            if _is_int(left):
                left -= elapsed
                if left <= 0:
                    continue
                item["expiresIn"] = left
            out.append(item)
        return out

    def _build_locked(self) -> dict:
        base = self.base_name()
        info, status, base_assignments, base_news, fetched = self._base_bodies(base)
        war_time = self.war_time(base)
        status["time"] = war_time
        status["warId"] = WAR_ID
        info["warId"] = WAR_ID

        if overrides := self.config.get("globalResources"):
            resources = {row["id32"]: row for row in status.get("globalResources") or []}
            resources.update((row["id32"], dict(row)) for row in overrides)
            if len(resources) <= MAX_GLOBAL_RESOURCES:
                status["globalResources"] = list(resources.values())
            else:
                LOG.warning("Global resource overrides exceed the game's capacity; using base resources.")
        self._prune_expired(status, war_time)
        # Custom planets first: new indices / overrides land in planetInfos and planetStatus together,
        # so campaigns, effects and owner settings below treat them like any base planet.
        custom_notes, self.custom_indices = customplanets.apply(info, status, self.config.get("customPlanets"))
        for key, lines in custom_notes.items():
            for line in lines:
                LOG.info("Custom planet %s: %s", key, line)
        effects_by_planet: dict[int, list[int]] = defaultdict(list)
        seen_base: dict[int, set[int]] = defaultdict(set)
        undefined_ids: set[int] = set()
        for row in status.get("planetActiveEffects") or []:
            if not isinstance(row, dict):
                continue
            index, eid = row.get("index"), row.get("galacticEffectId")
            if not _is_int(index) or not _is_int(eid):
                continue
            if eid in seen_base[index]:
                continue
            seen_base[index].add(eid)
            effects_by_planet[index].append(eid)
            if eid not in self.definitions:
                undefined_ids.add(eid)
        for index, extra in customplanets.effect_additions(self.config.get("customPlanets")).items():
            if index not in self.custom_indices:
                continue
            for eid in extra:
                if eid not in seen_base[index]:
                    seen_base[index].add(eid)
                    effects_by_planet[index].append(eid)
        if undefined_ids:
            LOG.warning("Base effects have no definition (kept, warning only): %s",
                        ", ".join(str(i) for i in sorted(undefined_ids)))

        planet_rows = {p.get("index"): p for p in status.get("planetStatus") or [] if isinstance(p, dict)}
        # The base before any config change: what CPV's enemy inference and fallbacks read.
        original = {
            "planetStatus": copy.deepcopy([p for p in status.get("planetStatus") or [] if isinstance(p, dict) and _is_int(p.get("index"))]),
            "campaigns": copy.deepcopy([c for c in status.get("campaigns") or []
                                        if isinstance(c, dict) and _is_int(c.get("id")) and _is_int(c.get("planetIndex"))]),
            "planetActiveEffects": [{"index": r["index"], "galacticEffectId": r["galacticEffectId"]}
                                    for r in status.get("planetActiveEffects") or []
                                    if isinstance(r, dict) and _is_int(r.get("index")) and _is_int(r.get("galacticEffectId"))],
            "planetEvents": copy.deepcopy(status.get("planetEvents") or []),
            "planetAttacks": copy.deepcopy(status.get("planetAttacks") or []),
        }
        effect_types = {i: d.get("effectType") for i, d in self.definitions.items()}
        targets: list[dict] = []
        legacy: list[tuple[int, int, int]] = []  # (planet, enemy owner, count)
        notes: dict[int, list[str]] = defaultdict(list)
        for key, lines in custom_notes.items():
            notes[key].extend(lines)
        for entry in self.config.get("planets") or []:
            if not isinstance(entry, dict) or not _is_int(entry.get("index")):
                LOG.warning("Skipping a config planet without an integer index.")
                continue
            index = entry["index"]
            known = planet_rows.get(index)
            if known is None:
                LOG.warning("Planet %s is not in the %s war; left out.", index, base)
                continue
            if "owner" in entry:
                owner = entry["owner"]
                if not _is_int(owner) or owner < 0:
                    LOG.warning("Planet %s: invalid owner %r; left out.", index, owner)
                else:
                    known["owner"] = owner
            if camp.has_campaign_config(entry):
                try:
                    targets.append(camp.normalize_entry(entry, base_owner=original_owner(original, index)))
                except ValueError as error:
                    LOG.warning("Planet %s: campaign settings ignored (%s).", index, error)
                    notes[index].append(f"战役设置无效，已忽略：{error}")
            elif _is_int(entry.get("owner")) and entry["owner"] in ENEMY_RACES:
                count = entry.get("campaign_count", camp.DEFAULT_COUNT)
                if not _is_int(count) or not 1 <= count <= 1000:
                    count = camp.DEFAULT_COUNT
                legacy.append((index, entry["owner"], count))
            if entry.get("clearEffects") is True:
                effects_by_planet[index] = []
            removing = {e for e in entry.get("removeEffects") or [] if _is_int(e)}
            if removing:
                effects_by_planet[index] = [e for e in effects_by_planet[index] if e not in removing]
            # Keep every integer the user listed (unknown, duplicate, over 32). Do not auto-pair
            # unless config "autoPairEffects" is true (default off).
            wanted = [e for e in entry.get("effects") or [] if _is_int(e)]
            partners: list[int] = []
            if self.config.get("autoPairEffects") is True:
                partners = camp.pair_partners(effects_by_planet[index] + wanted, effect_types)
                if partners:
                    LOG.info("Planet %s: autoPairEffects added %s.", index, ", ".join(map(str, partners)))
            for eid in wanted + partners:
                effects_by_planet[index].append(eid)
                if eid not in self.definitions:
                    undefined_ids.add(eid)
            notes[index].extend(camp.effect_risk_notes(
                effects_by_planet[index], self.definitions, effect_types, auto_paired=bool(partners)))

        status["planetActiveEffects"] = [
            {"index": index, "galacticEffectId": eid}
            for index in sorted(effects_by_planet)
            for eid in effects_by_planet[index]
        ]
        self._apply_campaigns(status, info, original, targets, legacy, notes, war_time)

        # The full catalogue every time, so a player who joins later has every definition (the game
        # asks /WarSeason/GalacticWarEffects only every ~15 minutes: PlanetModifiers.cs comment).
        # gweScope "used" is a fallback if a game build ever refuses the full list (not observed).
        scope = self.config.get("gweScope", "all")
        if scope == "used":
            used_ids = {eid for ids in effects_by_planet.values() for eid in ids}
            gwe = [copy.deepcopy(d) for i, d in self.definitions.items() if i in used_ids]
        else:
            gwe = [copy.deepcopy(def_) for def_ in self.definitions.values()]

        cfg_assignments = self.config.get("assignments")
        cfg_news = self.config.get("news")
        cfg_assignments = cfg_assignments if isinstance(cfg_assignments, list) else []
        cfg_news = cfg_news if isinstance(cfg_news, list) else []
        custom_assignments = []
        briefing_events = []
        for raw in cfg_assignments:
            if not isinstance(raw, dict):
                continue
            pub = orders.public_assignment(raw, war_time)
            if pub is None:
                continue
            custom_assignments.append(pub)
            event = orders.briefing_event(raw, war_time)
            if event is not None:
                briefing_events.append(event)
        custom_news = [n for n in cfg_news if isinstance(n, dict)]
        assignments: list = []
        news: list = []
        include_official_asg = base == "official" and self.config.get("officialAssignments", True) is not False
        if include_official_asg:
            assignments.extend(self._official_assignments(base_assignments, fetched))
        elif base == "official":
            self._drop_official_assignment_events(status, base_assignments)
        if base == "official" and self.config.get("officialNews", True) is not False:
            news.extend(n for n in base_news if isinstance(n, dict))
        if self.config.get("configFirst") is True:
            assignments = custom_assignments + assignments
            news = custom_news + news
        else:
            assignments += custom_assignments
            news += custom_news
        assignments = assignments[:MAX_ENTRIES]
        news = news[:MAX_ENTRIES]
        if briefing_events:
            status["globalEvents"] = list(status.get("globalEvents") or []) + briefing_events

        snapshot = {
            "schema": SCHEMA,
            "warId": WAR_ID,
            "sequence": self.sequence,
            "generatedUtc": utc_iso(),
            "warInfo": info,
            "status": status,
            "galacticWarEffects": gwe,
            "assignments": assignments,
            "news": news,
        }
        validate_snapshot(snapshot)
        return snapshot

    @staticmethod
    def _prune_expired(status: dict, war_time: int) -> None:
        events = status.get("planetEvents") or []
        expired_ids: set[Any] = set()
        joint_ids: set[Any] = set()
        kept_events = []
        for event in events:
            expire = event.get("expireTime") if isinstance(event, dict) else None
            if _is_int(expire) and expire <= war_time:
                expired_ids.add(event.get("id"))
                for jid in event.get("jointOperationIds") or []:
                    joint_ids.add(jid)
                continue
            kept_events.append(event)
        status["planetEvents"] = kept_events
        if joint_ids:
            status["jointOperations"] = [
                row for row in (status.get("jointOperations") or [])
                if not (isinstance(row, dict) and row.get("id") in joint_ids)
            ]
        campaigns = status.get("campaigns") or []
        # Drop defense campaigns whose event vanished.
        if expired_ids:
            status["campaigns"] = [
                c for c in campaigns
                if not (isinstance(c, dict) and c.get("type") == 4 and any(
                    isinstance(e, dict) and e.get("campaignId") == c.get("id") and e.get("id") in expired_ids
                    for e in events
                ))
            ]
        globals_kept = []
        for event in status.get("globalEvents") or []:
            expire = event.get("expireTime") if isinstance(event, dict) else None
            if _is_int(expire) and expire <= war_time:
                continue
            globals_kept.append(event)
        status["globalEvents"] = globals_kept

    def _liberation_race_style(self) -> str:
        style = self.config.get("liberationRace", "enemy")
        return style if style in LIBERATION_RACE_STYLES else "enemy"

    def _apply_campaigns(self, status: dict, info: dict, original: dict, targets: list[dict],
                         legacy: list[tuple[int, int, int]], notes: dict, war_time: int) -> None:
        """CPV campaign model for configured planets, then the legacy liberation rule, then expiry."""
        for name in ("planetEvents", "jointOperations", "planetAttacks"):
            if not isinstance(status.get(name), list):
                status[name] = []
        ids_before = dict(self.campaign_ids)
        states_before = copy.deepcopy(self.defense_states)
        for pid, lines in camp.apply_campaigns(status, info, original, targets, self.campaign_ids, self.defense_states).items():
            notes[pid].extend(lines)
            for line in lines:
                LOG.info("Planet %s: %s", pid, line)
        used = {c["id"] for c in status.get("campaigns") or [] if isinstance(c, dict) and _is_int(c.get("id"))}
        definitions = camp.region_definitions(info, status)
        for index, race, count in legacy:
            self._ensure_liberation(status, index, race, count, used)
            # Cities need their own Status rows (enemy-held, available) or the client offers only the
            # planet's normal operations; fill the missing ones, never touch rows already there.
            added = camp.add_missing_regions(status, definitions, index, race)
            if added:
                notes[index].append(f"自动解放：补了 {added} 个城市分区状态（{ {2: '虫族', 3: '机器人', 4: '光能者'}.get(race, race)}占领、可进入）")
                LOG.info("Planet %s: added %s city region status rows (owner %s).", index, added, race)
        if self._liberation_race_style() == "superEarth":
            touched = {t["planet"] for t in targets} | {i for i, _r, _c in legacy}
            for c in status.get("campaigns") or []:
                if isinstance(c, dict) and c.get("planetIndex") in touched and c.get("type") != CAMPAIGN_DEFENSE:
                    c["race"] = SUPER_EARTH
        # Defense states only live while the planet is still configured as a defense.
        defense_planets = {t["planet"] for t in targets if t["campaign_type"] == CAMPAIGN_DEFENSE}
        for pid in list(self.defense_states):
            if pid not in defense_planets:
                del self.defense_states[pid]
        # A configured defense that ran out ends like an official one (_prune_expired).
        self._prune_expired(status, war_time)
        base_edges = {(r.get("source"), r.get("target")) for r in original.get("planetAttacks") or [] if isinstance(r, dict)}
        for pid, state in self.defense_states.items():
            if state["expire"] > war_time:
                continue
            notes[pid].append("防守已到期（战争秒 %s）；在面板点「重新开始防守」再开一轮" % int(state["expire"]))
            source = state["signature"][1] if len(state["signature"]) > 1 else None
            live = any(isinstance(e, dict) and e.get("planetIndex") == pid for e in status.get("planetEvents") or [])
            if not live and (source, pid) not in base_edges:
                status["planetAttacks"] = [r for r in status["planetAttacks"]
                                           if not (isinstance(r, dict) and r.get("source") == source and r.get("target") == pid)]
        self.campaign_notes = {k: v for k, v in notes.items() if v}
        if ids_before != self.campaign_ids or states_before != self.defense_states:
            self._save_state()

    def _ensure_liberation(self, status: dict, index: int, race: int, count: int, used: set) -> None:
        """Owner set to an enemy without campaign settings: a standard liberation campaign.

        Fixed: the campaign carries the enemy race (not 1) and campaign_count (default 20), and its id
        is stable across builds (state.json campaign_ids).
        """
        campaigns = status.setdefault("campaigns", [])
        mine = [c for c in campaigns if isinstance(c, dict) and c.get("planetIndex") == index]
        if mine:
            for c in mine:
                if c.get("type") == CAMPAIGN_LIBERATION and c.get("race") != race:
                    c["race"] = race
            return
        cid = camp.allocate_id(index, self.campaign_ids, used)
        campaigns.append({"id": cid, "planetIndex": index, "type": CAMPAIGN_LIBERATION, "count": count, "race": race})
        LOG.info("Added a liberation campaign %s on planet %s (race %s, count %s).", cid, index, race, count)

    def restart_defense(self, index: int) -> bool:
        """Forget a configured defense's start/expiry so the next build starts a new one."""
        with self._lock:
            if index not in self.defense_states:
                return False
            del self.defense_states[index]
            self._bump(f"Defense on planet {index} restarted")
            return True

    def start_mission(self, body: dict) -> tuple[int, dict | None, str]:
        install = body.get("installId")
        planet = body.get("planetIndex")
        difficulty = body.get("difficulty")
        race = body.get("race")
        if not isinstance(install, str) or not install.strip():
            return 400, None, "installId is required"
        if not _is_int(planet) or planet < 0:
            return 400, None, "planetIndex must be an integer >= 0"
        if not _is_int(difficulty) or difficulty < DIFFICULTY_MIN or difficulty > DIFFICULTY_MAX:
            return 400, None, f"difficulty must be an integer {DIFFICULTY_MIN}..{DIFFICULTY_MAX}"
        if race is None:
            race = 0
        if not _is_int(race):
            return 400, None, "race must be an integer"
        ticket = str(uuid.uuid4())
        now = time.time()
        with self._lock:
            self.tickets[ticket] = {
                "installId": install.strip(),
                "planetIndex": planet,
                "difficulty": difficulty,
                "race": race,
                "started": now,
                "heartbeat": now,
                "ended": False,
            }
        LOG.info("Mission start ticket=%s install=%s planet=%s difficulty=%s race=%s", ticket, install, planet, difficulty, race)
        return 200, {"ticket": ticket}, "ok"

    def heartbeat(self, body: dict) -> tuple[int, dict | None, str]:
        ticket = body.get("ticket")
        if not isinstance(ticket, str) or not ticket:
            return 400, None, "ticket is required"
        with self._lock:
            mission = self.tickets.get(ticket)
            if mission is None or mission["ended"]:
                return 404, None, "unknown ticket"
            mission["heartbeat"] = time.time()
        LOG.info("Mission heartbeat ticket=%s", ticket)
        return 204, None, "ok"

    def end_mission(self, body: dict) -> tuple[int, dict | None, str]:
        ticket = body.get("ticket")
        success = body.get("success")
        if not isinstance(ticket, str) or not ticket:
            return 400, None, "ticket is required"
        if not isinstance(success, bool):
            return 400, None, "success must be a boolean"
        with self._lock:
            mission = self.tickets.get(ticket)
            if mission is None:
                return 404, None, "unknown ticket"
            mission["ended"] = True
            mission["success"] = success
        LOG.info("Mission end ticket=%s success=%s impact=0 capped=false", ticket, success)
        return 200, {"impact": 0, "capped": False}, "ok"


# --- HTTP ---

class PreviewWarState(WarState):
    """An in-memory fork with a fixed clock for validating a proposed configuration."""

    def __init__(self, source: WarState):
        self.__dict__ = {k: copy.deepcopy(v) for k, v in vars(source).items() if k not in ("_lock", "tickets")}
        self._lock = threading.RLock()
        self.tickets = {}
        self._preview_times = {base: WarState.war_time(self, base) for base in BASES}

    def _save_state(self) -> None:
        pass

    def reload_config(self, force: bool = False) -> bool:
        return False

    def build_snapshot(self) -> dict:
        with self._lock:
            return self._build_locked()

    def war_time(self, base: str | None = None) -> int:
        return self._preview_times[base or self.base_name()]


class RateLimiter:
    def __init__(self, per_minute: int = 120):
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, ip: str) -> bool:
        now = time.time()
        with self._lock:
            q = self._hits[ip]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.per_minute:
                return False
            q.append(now)
            return True


class WarHandler(BaseHTTPRequestHandler):
    server_version = "hf-war-server/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def war(self) -> WarState:
        return self.server.war  # type: ignore[attr-defined]

    @property
    def limiter(self) -> RateLimiter:
        return self.server.limiter  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:
        LOG.info("%s %s", self.address_string(), format % args)

    def _ip(self) -> str:
        # Trust X-Forwarded-For only from a local reverse proxy, and take the entry that proxy added
        # (the last one): the first entries are whatever the client sent.
        peer = self.client_address[0]
        forwarded = self.headers.get("X-Forwarded-For", "")
        if forwarded and peer in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return forwarded.split(",")[-1].strip() or peer
        return peer

    def _send(self, code: int, body: bytes | None = None, content_type: str = "application/json; charset=utf-8") -> None:
        self.send_response(code)
        if body is not None:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
        else:
            self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        for key, value in (getattr(self, "_extra_headers", None) or {}).items():
            self.send_header(key, value)
        self._extra_headers = None
        self.end_headers()
        if body is not None and self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, code: int, payload: dict | list) -> None:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(code, raw)

    def _read_json(self) -> dict | None:
        length = int(self.headers.get("Content-Length") or "0")
        if length < 0 or length > 1_000_000:
            self._send_json(400, {"error": "body too large"})
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "invalid JSON"})
            return None
        if not isinstance(body, dict):
            self._send_json(400, {"error": "JSON object required"})
            return None
        return body

    def do_PUT(self) -> None:  # noqa: N802
        if not self.limiter.allow(self._ip()):
            self._send_json(429, {"error": "rate limited"})
            return
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/admin" or path.startswith("/admin/"):
            self.server.admin.handle(self, "PUT")  # type: ignore[attr-defined]
            return
        self._send_json(404, {"error": "not found"})

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        if not self.limiter.allow(self._ip()):
            self._send_json(429, {"error": "rate limited"})
            return
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/admin" or path.startswith("/admin/"):
            self.server.admin.handle(self, self.command)  # type: ignore[attr-defined]
            return
        if path in ("/", "/health"):
            with self.war._lock:
                payload = {
                    "ok": True,
                    "service": "hf-war-server",
                    "schema": SCHEMA,
                    "warId": WAR_ID,
                    "sequence": self.war.sequence,
                    "base": self.war.base_name(),
                    "officialFetchedUtc": (self.war.official or {}).get("fetchedIso"),
                    "warTime": self.war.war_time(),
                    "effects": len(self.war.definitions),
                }
            self._send_json(200, payload)
            return
        if path == "/v1/snapshot":
            try:
                snapshot = self.war.build_snapshot()
            except SnapshotError as error:
                LOG.error("Refusing to serve an invalid snapshot: %s", error)
                self._send_json(500, {"error": "invalid snapshot", "detail": str(error)})
                return
            self._send_json(200, snapshot)
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self.limiter.allow(self._ip()):
            self._send_json(429, {"error": "rate limited"})
            return
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/admin" or path.startswith("/admin/"):
            self.server.admin.handle(self, "POST")  # type: ignore[attr-defined]
            return
        body = self._read_json()
        if body is None:
            return
        if path == "/v1/mission/start":
            code, payload, message = self.war.start_mission(body)
        elif path == "/v1/mission/heartbeat":
            code, payload, message = self.war.heartbeat(body)
        elif path == "/v1/mission/end":
            code, payload, message = self.war.end_mission(body)
        else:
            self._send_json(404, {"error": "not found"})
            return
        if code == 204:
            self._send(204)
            return
        if payload is None:
            self._send_json(code, {"error": message})
            return
        self._send_json(code, payload)


class WarHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], war: WarState, limiter: RateLimiter, admin: Any = None):
        super().__init__(addr, WarHandler)
        self.war = war
        self.limiter = limiter
        self.admin = admin


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Self-hosted HellForge war server")
    parser.add_argument("--bind", default=os.environ.get("HF_WAR_BIND", "127.0.0.1"), help="Listen address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("HF_WAR_PORT", "5093")), help="Listen port (default 5093)")
    parser.add_argument("--config", type=Path, default=Path(os.environ.get("HF_WAR_CONFIG", here / "config.json")))
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("HF_WAR_DATA", here / "data")))
    parser.add_argument("--state", type=Path, default=Path(os.environ.get("HF_WAR_STATE", here / "data" / "state.json")))
    parser.add_argument("--log-file", type=Path, default=os.environ.get("HF_WAR_LOG") or None)
    parser.add_argument("--rate-limit", type=int, default=int(os.environ.get("HF_WAR_RATE", "120")), help="Requests per IP per minute")
    return parser.parse_args(argv)


def setup_logging(log_file: Path | None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
        handlers=handlers,
    )
    logging.Formatter.converter = time.gmtime


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    setup_logging(Path(args.log_file) if args.log_file else None)
    LOG.warning("Mission endpoints have no authentication. Do not put secrets in config.json. Bind to localhost and put Caddy in front for HTTPS.")
    war = WarState(Path(args.data_dir), Path(args.config), Path(args.state))
    # Build once so a bad config fails at start.
    snapshot = war.build_snapshot()
    LOG.info(
        "Snapshot ready: base %s, sequence %s, war time %s s, %s GWE defs, %s planetActiveEffects, %s assignments, %s news.",
        war.base_name(),
        snapshot["sequence"],
        snapshot["status"]["time"],
        len(snapshot["galacticWarEffects"]),
        len(snapshot["status"]["planetActiveEffects"]),
        len(snapshot["assignments"]),
        len(snapshot["news"]),
    )
    import admin as admin_module  # beside server.py
    admin_module.SERVER = sys.modules[__name__]
    httpd = WarHTTPServer((args.bind, args.port), war, RateLimiter(args.rate_limit), admin_module.Admin(war))

    def stop(signum: int, _frame: Any) -> None:
        LOG.info("Received signal %s; stopping.", signum)
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    LOG.info("Listening on http://%s:%s  (GET /v1/snapshot)", args.bind, args.port)
    httpd.serve_forever()
    httpd.server_close()
    LOG.info("Stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
