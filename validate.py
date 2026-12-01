#!/usr/bin/env python3
"""Check a HellForge war snapshot against the backend's parser rules.

Ports HellForgeWar.Validate (HellForgeWar.cs 165-176) and LiveWar.Validate
(LiveWar.cs 133-143). Adds recommended checks the C# parser does not enforce
(generatedUtc, GWE records have values, optional --expect-gwe count).
More than 32 effects per planet, missing definitions, missing pairs and
mission-suppressing IDs are warnings, not errors.

Usage:
  python3 validate.py --file snapshot.json
  python3 validate.py --url http://127.0.0.1:5093/v1/snapshot
  python3 validate.py --live    # build a snapshot from local data/config without serving
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

import orders
from server import (
    MAX_EFFECTS_PER_PLANET,
    SCHEMA,
    WAR_ID,
    SnapshotError,
    WarState,
    _is_int,
    definition_has_values,
    validate_snapshot,
)


def extra_checks(snapshot: dict) -> list[str]:
    """Warnings / extra errors the C# Validate does not raise."""
    notes: list[str] = []
    if "generatedUtc" not in snapshot:
        notes.append("warning: no generatedUtc (contract lists it; the backend does not check it)")
    gwe = snapshot.get("galacticWarEffects") or []
    ids: set[int] = set()
    for i, entry in enumerate(gwe):
        if not isinstance(entry, dict):
            notes.append(f"error: galacticWarEffects[{i}] is not an object")
            continue
        eid = entry.get("id")
        if not _is_int(eid):
            notes.append(f"error: galacticWarEffects[{i}] has no integer id")
            continue
        if eid in ids:
            notes.append(f"warning: duplicate GWE id {eid}")
        ids.add(eid)
        if not _is_int(entry.get("effectType")):
            notes.append(f"error: GWE {eid} has no integer effectType")
        if not definition_has_values(entry):
            notes.append(f"warning: GWE {eid} has no values (inert or incomplete)")
    status = snapshot.get("status") or {}
    counts: Counter[int] = Counter()
    missing: set[int] = set()
    for row in status.get("planetActiveEffects") or []:
        if not isinstance(row, dict):
            notes.append("error: a planetActiveEffects row is not an object")
            continue
        index, eid = row.get("index"), row.get("galacticEffectId")
        if not _is_int(index) or not _is_int(eid):
            notes.append("error: a planetActiveEffects row lacks integer index/galacticEffectId")
            continue
        counts[index] += 1
        if eid not in ids:
            missing.add(eid)
    for index, n in counts.items():
        if n > MAX_EFFECTS_PER_PLANET:
            notes.append(f"warning: planet {index} has {n} effects (HellForge commonly caps at {MAX_EFFECTS_PER_PLANET}; all were kept)")
    if missing:
        notes.append(
            "warning: %s planetActiveEffects IDs have no definition in galacticWarEffects (%s). "
            "The snapshot still lists them; the effect may be inert and guests may not preload resources."
            % (len(missing), ", ".join(str(i) for i in sorted(missing)))
        )
    # Missing pairs / mission-suppressing IDs: warning only.
    from collections import defaultdict
    by_planet: dict[int, list[int]] = defaultdict(list)
    for row in status.get("planetActiveEffects") or []:
        if isinstance(row, dict) and _is_int(row.get("index")) and _is_int(row.get("galacticEffectId")):
            by_planet[row["index"]].append(row["galacticEffectId"])
    effect_types = {e.get("id"): e.get("effectType") for e in gwe if isinstance(e, dict)}
    defs = {e.get("id"): e for e in gwe if isinstance(e, dict) and _is_int(e.get("id"))}
    import campaigns as camp
    seen_notes: set[str] = set()
    for index, effs in sorted(by_planet.items()):
        for line in camp.effect_risk_notes(effs, defs, effect_types):
            # Skip unknown/>32 already covered above with snapshot-wide wording.
            if "未登记的效果 ID" in line or "现有 " in line and "条效果" in line:
                continue
            key = f"{index}:{line}"
            if key in seen_notes:
                continue
            seen_notes.add(key)
            notes.append(f"warning: planet {index}: {line}")
    snapshot.setdefault("_check", {})["undefined_planet_effect_ids"] = sorted(missing)
    snapshot["_check"]["distinct_planet_effect_ids"] = len({r.get("galacticEffectId") for r in status.get("planetActiveEffects") or [] if isinstance(r, dict)})
    notes.extend(campaign_checks(snapshot))
    notes.extend(planet_checks(snapshot))
    notes.extend(assignment_checks(snapshot))
    for item in snapshot.get("news") or []:
        if not isinstance(item, dict) or not _is_int(item.get("id")) or not _is_int(item.get("published")):
            notes.append("warning: a news item should have integer id and published")
            break
    planets = {p.get("index") for p in (snapshot.get("warInfo") or {}).get("planetInfos") or [] if isinstance(p, dict)}
    status_planets = [p.get("index") for p in status.get("planetStatus") or [] if isinstance(p, dict)]
    if planets and set(status_planets) != planets:
        notes.append(
            f"warning: planetInfos ({len(planets)}) and planetStatus ({len(status_planets)}) sets differ"
        )
    return notes


def planet_checks(snapshot: dict) -> list[str]:
    """planetInfos / planetStatus consistency (custom planets write both; nothing else should differ)."""
    notes: list[str] = []
    info = snapshot.get("warInfo") or {}
    status = snapshot.get("status") or {}
    infos = [p for p in info.get("planetInfos") or [] if isinstance(p, dict)]
    rows = [p for p in status.get("planetStatus") or [] if isinstance(p, dict)]
    for name, items in (("planetInfos", infos), ("planetStatus", rows)):
        dup = [i for i, n in Counter(p.get("index") for p in items).items() if n > 1]
        if dup:
            notes.append(f"error: duplicate {name} index " + ", ".join(map(str, sorted(dup))))
    by_row = {p.get("index"): p for p in rows}
    known = {p.get("index") for p in infos}
    for p in infos:
        idx = p.get("index")
        if not _is_int(idx):
            notes.append("error: a planetInfos row has no integer index")
            continue
        for key in ("settingsHash", "sector", "maxHealth", "initialOwner", "planetNameId32", "planetBiomeId32"):
            if key in p and not _is_int(p[key]):
                notes.append(f"error: planet {idx} {key} is not an integer ({p[key]!r})")
        if "settingsHash" not in p:
            notes.append(f"error: planet {idx} has no settingsHash")
        row = by_row.get(idx)
        if row is None:
            notes.append(f"error: planet {idx} is in planetInfos but not in planetStatus")
            continue
        if (p.get("position") or {}) != (row.get("position") or {}):
            notes.append(f"warning: planet {idx} position differs: planetInfos {p.get('position')} vs planetStatus {row.get('position')}")
        bad = [w for w in p.get("waypoints") or [] if w not in known]
        if bad:
            notes.append(f"warning: planet {idx} waypoints to unknown planets {bad}")
        if not _is_int(row.get("owner")) or not _is_int(row.get("health")):
            notes.append(f"error: planetStatus {idx} lacks integer owner/health")
    extra = sorted(i for i in by_row if i not in known and _is_int(i))
    if extra:
        notes.append("error: planetStatus has planets missing from planetInfos: " + ", ".join(map(str, extra)))
    notes.extend(region_checks(info, status, known))
    return notes


def region_checks(info: dict, status: dict, known: set) -> list[str]:
    """WarInfo.planetRegions (definitions) vs Status.planetRegions (state); custom regions write both."""
    notes: list[str] = []
    defs: dict[tuple, dict] = {}
    for r in info.get("planetRegions") or []:
        if not isinstance(r, dict):
            notes.append("error: a WarInfo planetRegions row is not an object")
            continue
        bad = [k for k in ("planetIndex", "regionIndex", "settingsHash", "maxHealth", "regionSize", "flags") if not _is_int(r.get(k))]
        if bad:
            notes.append(f"error: WarInfo planetRegion {r.get('planetIndex')}/{r.get('regionIndex')} non-integer {bad}")
            continue
        key = (r["planetIndex"], r["regionIndex"])
        if key in defs:
            notes.append(f"error: duplicate WarInfo planetRegion {key}")
        defs[key] = r
        if r["planetIndex"] not in known:
            notes.append(f"error: WarInfo planetRegion {key} on unknown planet")
        if r["regionSize"] not in (0, 1, 2, 3):
            notes.append(f"warning: WarInfo planetRegion {key} regionSize {r['regionSize']} (official uses 0..3)")
    by_planet: dict = {}
    for (pi, ri) in defs:
        by_planet.setdefault(pi, []).append(ri)
    for pi, idx in by_planet.items():
        if sorted(idx) != list(range(len(idx))):
            notes.append(f"warning: planet {pi} regionIndex not 0..{len(idx) - 1}: {sorted(idx)}")
    for r in status.get("planetRegions") or []:
        if not isinstance(r, dict):
            continue
        key = (r.get("planetIndex"), r.get("regionIndex"))
        d = defs.get(key)
        if d is None:
            notes.append(f"warning: Status planetRegion {key} has no WarInfo definition")
            continue
        if not _is_int(r.get("owner")) or not _is_int(r.get("health")):
            notes.append(f"error: Status planetRegion {key} lacks integer owner/health")
        elif r["health"] > d["maxHealth"]:
            notes.append(f"warning: Status planetRegion {key} health {r['health']} > maxHealth {d['maxHealth']}")
    return notes


def campaign_checks(snapshot: dict) -> list[str]:
    """Campaign / defense / region consistency (what the CPV-style campaign settings produce)."""
    notes: list[str] = []
    status = snapshot.get("status") or {}
    planets = {p.get("index"): p for p in status.get("planetStatus") or [] if isinstance(p, dict)}
    campaigns = [c for c in status.get("campaigns") or []]
    ids: set[int] = set()
    for c in campaigns:
        if not isinstance(c, dict) or not all(_is_int(c.get(k)) for k in ("id", "planetIndex", "type", "count", "race")):
            notes.append(f"error: campaign {c!r} lacks integer id/planetIndex/type/count/race")
            continue
        if c["id"] in ids:
            notes.append(f"error: duplicate campaign id {c['id']}")
        ids.add(c["id"])
        if c["planetIndex"] not in planets:
            notes.append(f"error: campaign {c['id']} is on unknown planet {c['planetIndex']}")
        if c["count"] <= 0:
            notes.append(f"warning: campaign {c['id']} has count {c['count']}")
        if c["race"] not in (1, 2, 3, 4):
            notes.append(f"warning: campaign {c['id']} has race {c['race']}")
    by_id = {c["id"]: c for c in campaigns if isinstance(c, dict) and _is_int(c.get("id"))}
    events = [e for e in status.get("planetEvents") or [] if isinstance(e, dict)]
    joints = {j.get("id"): j for j in status.get("jointOperations") or [] if isinstance(j, dict)}
    attacks = {(a.get("source"), a.get("target")) for a in status.get("planetAttacks") or [] if isinstance(a, dict)}
    time_now = status.get("time")
    for e in events:
        cid, pid = e.get("campaignId"), e.get("planetIndex")
        if cid is not None and cid not in by_id:
            notes.append(f"warning: planetEvent {e.get('id')} points at missing campaign {cid}")
        if _is_int(e.get("expireTime")) and _is_int(time_now) and e["expireTime"] <= time_now:
            notes.append(f"error: planetEvent {e.get('id')} already expired")
        for jid in e.get("jointOperationIds") or []:
            if jid not in joints:
                notes.append(f"error: planetEvent {e.get('id')} joint operation {jid} missing")
        if e.get("eventType") == 1 and _is_int(e.get("maxHealth")) and _is_int(e.get("health")) and not 0 < e["health"] <= e["maxHealth"]:
            notes.append(f"warning: defense event {e.get('id')} health {e['health']} outside 1..{e['maxHealth']}")
        if e.get("eventType") == 1 and not any(t == pid for _s, t in attacks):
            notes.append(f"warning: defense on planet {pid} has no planetAttacks edge")
    for c in by_id.values():
        if c.get("type") == 4 and not any(e.get("campaignId") == c["id"] for e in events):
            notes.append(f"error: defense campaign {c['id']} on planet {c.get('planetIndex')} has no planetEvent")
    seen_regions: set[tuple] = set()
    for r in status.get("planetRegions") or []:
        if not isinstance(r, dict):
            continue
        key = (r.get("planetIndex"), r.get("regionIndex"))
        if key in seen_regions:
            notes.append(f"error: duplicate planetRegion {key}")
        seen_regions.add(key)
    snapshot.setdefault("_check", {})["campaign_types"] = dict(sorted(Counter(
        c.get("type") for c in campaigns if isinstance(c, dict)).items()))
    return notes


def assignment_checks(snapshot: dict) -> list[str]:
    """Official v2 assignment shape, HellForge parser limits, planet indices."""
    notes: list[str] = []
    items = snapshot.get("assignments") or []
    if not isinstance(items, list):
        return ["error: assignments is not an array"]
    if len(items) > orders.MAX_ASSIGNMENTS:
        notes.append(f"error: {len(items)} assignments (limit {orders.MAX_ASSIGNMENTS})")
    ids: set[int] = set()
    planets = {p.get("index") for p in (snapshot.get("warInfo") or {}).get("planetInfos") or []
               if isinstance(p, dict) and _is_int(p.get("index"))}
    for i, item in enumerate(items):
        for line in orders.validate_public(item, planets):
            notes.append(line if line.startswith("error:") or line.startswith("warning:") else f"error: {line}")
        if isinstance(item, dict) and _is_int(item.get("id32")):
            if item["id32"] in ids:
                notes.append(f"error: duplicate assignment id32 {item['id32']}")
            ids.add(item["id32"])
            if any(k.startswith("_") or k == "endsAt" for k in item):
                notes.append(f"error: assignment {item['id32']} still has config-only fields (must be stripped in the snapshot)")
    snapshot.setdefault("_check", {})["assignments"] = len(items)
    return notes


def load_url(url: str) -> dict:

    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "hf-war-validate/1.0"})
    with urllib.request.urlopen(req, timeout=15) as response:
        body = json.loads(response.read().decode("utf-8"))
    if not isinstance(body, dict):
        raise SnapshotError("response is not a JSON object")
    return body


def report(snapshot: dict, expect_gwe: int | None = None) -> int:
    errors: list[str] = []
    if expect_gwe is not None and len(snapshot.get("galacticWarEffects") or []) != expect_gwe:
        errors.append(f"error: galacticWarEffects has {len(snapshot.get('galacticWarEffects') or [])} records, expected {expect_gwe}")
    try:
        validate_snapshot(snapshot)
    except SnapshotError as err:
        errors.append(f"error: {err}")
    notes = extra_checks(snapshot)
    for line in errors + notes:
        print(line)
    if errors or any(n.startswith("error:") for n in notes):
        print("FAILED")
        return 1
    status = snapshot["status"]
    check = snapshot.pop("_check", {})
    print(
        "undefined planet effect IDs: {u}  distinct planet effect IDs: {d}  campaigns by type: {t}  defense events: {e}".format(
            u=len(check.get("undefined_planet_effect_ids", [])), d=check.get("distinct_planet_effect_ids"),
            t=check.get("campaign_types"), e=sum(1 for x in status.get("planetEvents") or [] if isinstance(x, dict) and x.get("eventType") == 1),
        )
    )
    print(
        "OK  schema={schema} warId={warId} sequence={sequence} time={time} "
        "planetInfos={planets} planetStatus={ps} campaigns={camps} "
        "GWE={gwe} planetActiveEffects={pae} assignments={asg} news={news} generatedUtc={gen}".format(
            schema=snapshot.get("schema"),
            warId=snapshot.get("warId"),
            sequence=snapshot.get("sequence"),
            time=status.get("time"),
            planets=len((snapshot.get("warInfo") or {}).get("planetInfos") or []),
            ps=len(status.get("planetStatus") or []),
            camps=len(status.get("campaigns") or []),
            gwe=len(snapshot.get("galacticWarEffects") or []),
            pae=len(status.get("planetActiveEffects") or []),
            asg=len(snapshot.get("assignments") or []),
            news=len(snapshot.get("news") or []),
            gen=snapshot.get("generatedUtc"),
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Validate a HellForge war snapshot")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--file", type=Path, help="Snapshot JSON file")
    src.add_argument("--url", help="Snapshot URL (GET /v1/snapshot)")
    src.add_argument("--live", action="store_true", help="Build from local data/ and config.json")
    parser.add_argument("--config", type=Path, default=here / "config.json")
    parser.add_argument("--data-dir", type=Path, default=here / "data")
    parser.add_argument("--out", type=Path, help="Write the snapshot JSON (with --live)")
    parser.add_argument("--expect-gwe", type=int, help="Fail unless galacticWarEffects has exactly this many records (e.g. 315)")
    args = parser.parse_args(argv)

    if args.file:
        snapshot = json.loads(args.file.read_text(encoding="utf-8"))
    elif args.url:
        try:
            snapshot = load_url(args.url)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as err:
            print(f"error: could not fetch {args.url}: {err}")
            return 1
    else:
        war = WarState(args.data_dir, args.config, args.data_dir / "state.json")
        snapshot = war.build_snapshot()
        if args.out:
            args.out.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"wrote {args.out}")

    if not isinstance(snapshot, dict):
        print("error: not a JSON object")
        return 1
    return report(snapshot, args.expect_gwe)


if __name__ == "__main__":
    # Help text mentions SCHEMA/WAR_ID so a typo doesn't look unused.
    assert SCHEMA == 1 and WAR_ID == 801
    raise SystemExit(main())
