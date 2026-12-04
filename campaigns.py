"""CPV-style per-planet campaigns for the HellForge war server.

Port of CPV war-proxy addon.py (normalize_targets, apply_defense, patch_planet_regions,
enemy_for_plan and the campaign / region / defense half of rewrite_status in CPV's live
"recovery" mode). Only the war-status logic is ported: nothing here touches inventory,
armory or item catalogues.

Config (per planet entry in config.json, all optional; same names as CPV plan.json targets):
  campaign            bool   add / keep a campaign on this planet
  campaign_type       int    0 = liberation, 1 = recon, 2 = story, 3 = city region, 4 = defense
  campaign_race       int    2 Terminids / 3 Automatons / 4 Illuminate, 0 = infer like CPV
  campaign_count      int    1..1000, default 20
  defense_source      int    attacking planet (type 4), must be owned by campaign_race
  defense_hours       int    1..168, default 48
  defense_level       int    1..1000, default 20 (maxHealth = level * 50000)
  defense_count       int    1..1000, default 38
  initialize_regions  bool   seed planetRegions from WarInfo definitions (owner = enemy)
  open_regions        bool   make the planet's regions available
  force_open          bool   CPV "强制开放": implies campaign; owner = enemy; health refilled if 0
"""

from __future__ import annotations

import copy
import math
from typing import Any

# Verified type40 tag / type71 presence pairs, war 801 (CPV addon.py). Never infer by ID adjacency.
EFFECT_PAIRS = ((1202, 1203), (1243, 1245), (1244, 1386), (1248, 1249), (1303, 1310),
                (1306, 1309), (1307, 1308), (1360, 1361), (1377, 1378), (1380, 1379),
                (1401, 1400), (1402, 1403), (1413, 1414))
# Verified native bots_cyborgs presence (CPV). Only ORIGINAL server effects infer an enemy.
NATIVE_ENEMY_EFFECTS = {1361: 3}
ENEMY_RACES = (2, 3, 4)
CAMPAIGN_TYPES = {0: "标准解放", 1: "侦察战役", 2: "剧情战役", 3: "城市分区", 4: "防守"}
# Keys that switch a planet entry from the legacy "owner -> enemy adds a liberation" rule to the
# CPV campaign model. campaign_count alone only sets the legacy campaign's count.
CAMPAIGN_KEYS = ("campaign", "force_open", "campaign_type", "campaign_race", "defense_source",
                 "defense_hours", "defense_level", "defense_count", "initialize_regions", "open_regions")
ALL_CAMPAIGN_KEYS = CAMPAIGN_KEYS + ("campaign_count",)
DEFAULT_COUNT = 20


class RegionAvailabilityError(ValueError):
    pass


def has_campaign_config(entry: dict) -> bool:
    return any(k in entry for k in CAMPAIGN_KEYS)


def valid_pairs(effect_types: dict[int, Any]) -> list[tuple[int, int]]:
    """EFFECT_PAIRS whose two members exist with their verified types (tag 40, presence 71)."""
    return [(t, p) for t, p in EFFECT_PAIRS if effect_types.get(t) == 40 and effect_types.get(p) == 71]


def pair_partners(effects: list[int], effect_types: dict[int, Any]) -> list[int]:
    """Partners missing from `effects` (CPV rewrite_status pairing), in pair order."""
    out: list[int] = []
    for tag, presence in valid_pairs(effect_types):
        if tag in effects or presence in effects:
            for eid in (tag, presence):
                if eid not in effects and eid not in out:
                    out.append(eid)
    return out


def effect_risk_notes(effects: list[int], definitions: dict | None, effect_types: dict[int, Any] | None,
                      auto_paired: bool = False) -> list[str]:
    """Non-blocking warnings for a planet's effect list. Never used to reject a save."""
    # Imported lazily: campaigns is loaded by server.py at import time.
    from server import MAX_EFFECTS_PER_PLANET, MISSION_SUPPRESSING
    notes: list[str] = []
    if not effects:
        return notes
    defs = definitions or {}
    types = effect_types or {}
    unknown = [e for e in effects if e not in defs]
    if unknown:
        uniq = list(dict.fromkeys(unknown))
        notes.append("未登记的效果 ID（仍会写入快照，游戏里可能没有效果）：" + "、".join("#" + str(i) for i in uniq))
    suppress = [e for e in dict.fromkeys(effects) if e in MISSION_SUPPRESSING]
    if suppress:
        notes.append("这些效果可能导致该星不出任务：" + "、".join("#" + str(i) for i in suppress))
    if len(effects) > MAX_EFFECTS_PER_PLANET:
        notes.append(f"本星现有 {len(effects)} 条效果（HellForge 常见上限 {MAX_EFFECTS_PER_PLANET}，已全部保留）")
    missing = pair_partners(effects, types) if types else []
    if missing and not auto_paired:
        notes.append(
            "缺少配对效果 " + "、".join("#" + str(i) for i in missing)
            + "（默认不自动补上；可在面板点「补上缺失的配对」，或打开设置里的「自动补配对效果」）"
        )
    return notes


def normalize_entry(raw: dict, base_owner: int | None = None) -> dict:
    """One config planet entry -> CPV target (normalize_targets, per entry). Raises ValueError (Chinese).

    Same checks and messages as CPV. One difference: config.json leaves "owner" out when it equals
    the base owner, so the defense check "owner must be Super Earth" uses the base owner then.
    """
    planet = raw.get("index")
    if type(planet) is not int or not 0 <= planet <= 10000:
        raise ValueError("星球索引无效或重复")
    effects = raw.get("effects") or []
    if not isinstance(effects, list) or any(type(e) is not int or e <= 0 for e in effects):
        raise ValueError("效果配置无效")
    owner, campaign_type = raw.get("owner", 0), raw.get("campaign_type", 0)
    campaign_race = raw.get("campaign_race", 0)
    if type(campaign_race) is not int or campaign_race not in (0, 1, 2, 3, 4):
        raise ValueError("作战敌人阵营无效")
    if type(owner) is not int or owner not in range(5) or type(campaign_type) is not int or campaign_type not in CAMPAIGN_TYPES:
        raise ValueError("阵营或战役类型无效")
    campaign = raw.get("campaign", False)
    if type(campaign) is not bool:
        raise ValueError("战役开关无效")
    force_open = raw.get("force_open", False)
    if type(force_open) is not bool:
        raise ValueError("强制开放开关必须为布尔值")
    campaign = campaign or force_open
    open_regions = raw.get("open_regions", False)
    if type(open_regions) is not bool:
        raise ValueError("分区开放开关必须为布尔值")
    initialize_regions = raw.get("initialize_regions", False)
    if type(initialize_regions) is not bool:
        raise ValueError("分区初始化开关必须为布尔值")
    if initialize_regions and (not campaign or campaign_race not in (2, 3, 4)):
        raise ValueError("初始化分区需要开启战役并明确选择作战敌人")
    defense = {key: raw.get(key, default) for key, default in (
        ("defense_source", -1), ("defense_level", 20), ("defense_hours", 48), ("defense_count", 38))}
    for key, low, high in (("defense_source", -1, 10000), ("defense_level", 1, 1000),
                           ("defense_hours", 1, 168), ("defense_count", 1, 1000)):
        if type(defense[key]) is not int or not low <= defense[key] <= high:
            raise ValueError("防守战役参数无效：" + key)
    campaign_count = raw.get("campaign_count", DEFAULT_COUNT)
    if type(campaign_count) is not int or not 1 <= campaign_count <= 1000:
        raise ValueError("作战数量无效")
    if campaign_type == 4:
        effective_owner = owner or (base_owner or 0)
        if not campaign or effective_owner != 1 or campaign_race not in (2, 3, 4):
            raise ValueError("防守战役需要开启战役、超级地球归属和明确的敌人阵营")
        if defense["defense_source"] < 0 or defense["defense_source"] == planet:
            raise ValueError("请选择另一颗敌方星球作为进攻来源")
    return dict(planet=planet, effects=list(dict.fromkeys(effects)), owner=owner, campaign=campaign,
                force_open=force_open, campaign_type=campaign_type, campaign_race=campaign_race,
                open_regions=open_regions, initialize_regions=initialize_regions,
                campaign_count=campaign_count, **defense)


def apply_defense(result: dict, target: dict, campaign: dict, states: dict) -> None:
    """CPV apply_defense: build the linked Status records together; never mutate an unrelated event."""
    now = result.get("time")
    if type(now) not in (int, float) or not math.isfinite(now) or now < 0:
        raise ValueError("防守战役缺少有效的战况时间")
    source = next((p for p in result["planetStatus"] if p["index"] == target["defense_source"]), None)
    if source is None or source.get("owner") != target["campaign_race"]:
        raise ValueError("进攻来源不在本次战况中，或其归属与所选敌人阵营不符")
    for name in ("planetAttacks", "planetEvents", "jointOperations"):
        if not isinstance(result.get(name), list) or any(not isinstance(row, dict) for row in result[name]):
            raise ValueError("防守战役响应结构不兼容：" + name)
    events, joints = result["planetEvents"], result["jointOperations"]
    for row in events + joints:
        if type(row.get("id")) is not int or row["id"] < 0 or type(row.get("planetIndex")) is not int:
            raise ValueError("防守事件或联合作战编号不兼容")
    pid = target["planet"]
    event = next((e for e in events if e["planetIndex"] == pid and e.get("eventType") == 1 and e.get("campaignId") == campaign["id"]), None)
    if any(e["planetIndex"] == pid and e.get("eventType") == 1 and e is not event for e in events):
        raise ValueError("目标星球已有另一条防守事件，请选择其他星球或保留原生战役")
    signature = (campaign["id"], target["defense_source"], target["campaign_race"], target["defense_hours"])
    state = states.get(pid)
    used = {r["id"] for r in events + joints}
    if event is not None:
        eid = event["id"]
        start, expire = event.get("startTime"), event.get("expireTime")
    elif state and tuple(state["signature"]) == signature:
        eid, start, expire = state["id"], state["start"], state["expire"]
        if eid in used:
            eid = max(used | {9100 + pid}) + 1
    else:
        eid = max(used | {9100 + pid}) + 1
        start, expire = now, now + target["defense_hours"] * 3600
    if eid >= 2**31 or any(type(t) not in (int, float) or not math.isfinite(t) for t in (start, expire)) or expire <= start:
        raise ValueError("防守战役编号或时间无效")
    if any(j["id"] == eid and j["planetIndex"] != pid for j in joints):
        raise ValueError("防守联合作战编号与其他星球冲突")
    edge = {"source": target["defense_source"], "target": pid}
    if not any(a.get("source") == edge["source"] and a.get("target") == pid for a in result["planetAttacks"]):
        result["planetAttacks"].append(edge)
    maximum = target["defense_level"] * 50000
    fields = dict(id=eid, planetIndex=pid, eventType=1, race=target["campaign_race"], health=maximum * 99 // 100,
                  maxHealth=maximum, startTime=start, expireTime=expire, campaignId=campaign["id"],
                  jointOperationIds=[eid], potentialBuildUp=0)
    if event is None:
        events.append(fields)
    else:
        event.update(fields)
    joint = next((j for j in joints if j["id"] == eid), None)
    if joint is None:
        joints.append(dict(id=eid, planetIndex=pid, hqNodeIndex=2))
    campaign["count"] = target["defense_count"]
    states[pid] = dict(signature=list(signature), id=eid, start=start, expire=expire)


def patch_planet_regions(regions: Any, definitions: Any, target: dict, skipped: list) -> int:
    """CPV patch_planet_regions: prepare one planet's rows before changing any of them."""
    planet = target["planet"]
    if not isinstance(regions, list):
        raise RegionAvailabilityError("当前战况不包含有效分区列表")
    positions = {}
    for position, row in enumerate(regions):
        if not isinstance(row, dict):
            raise RegionAvailabilityError("原生分区结构不兼容")
        if row.get("planetIndex") != planet:
            continue
        index = row.get("regionIndex")
        if type(index) is not int or index < 0 or index in positions:
            raise RegionAvailabilityError("原生分区编号无效或重复")
        positions[index] = position

    replacements: dict[int, dict] = {}
    additions = []
    if target["initialize_regions"]:
        if definitions is None:
            raise RegionAvailabilityError("缺少当前战争及布局对应的原生分区定义")
        native = [row for row in definitions if isinstance(row, dict) and row.get("planetIndex") == planet]
        if not native:
            skipped.append((planet, "所选星球没有原生分区定义"))
        seen = set()
        for row in native:
            index, maximum = row.get("regionIndex"), row.get("maxHealth")
            if type(index) is not int or index < 0 or index in seen or type(maximum) is not int or maximum <= 1:
                raise RegionAvailabilityError("原生分区编号或生命值上限不兼容")
            seen.add(index)
            if index not in positions:
                additions.append(dict(planetIndex=planet, regionIndex=index, owner=target["campaign_race"],
                                      health=maximum // 2, players=0, regerPerSecond=0,
                                      isAvailable=True, availabilityFactor=1))
                continue
            position = positions[index]
            original = regions[position]
            region = dict(original, owner=target["campaign_race"], isAvailable=True)
            factor = region.get("availabilityFactor")
            if type(factor) not in (int, float) or not math.isfinite(factor) or factor <= 0:
                region["availabilityFactor"] = 1
            health = region.get("health")
            if type(health) not in (int, float) or not math.isfinite(health) or not 0 < health <= maximum:
                region["health"] = maximum // 2
            if region != original:
                replacements[position] = region

    if target["open_regions"]:
        if not positions and not additions:
            skipped.append((planet, "所选星球缺少原生分区状态"))
        for position in positions.values():
            original = regions[position]
            region = replacements.get(position, original)
            factor = region.get("availabilityFactor")
            if type(region.get("isAvailable")) is not bool or type(factor) not in (int, float) or not math.isfinite(factor):
                raise RegionAvailabilityError("原生分区可用性字段不兼容，已保持原样")
            health = region.get("health")
            if type(health) in (int, float) and health <= 0:
                skipped.append((planet, "分区血量为 0，未开放"))
                continue
            if not region["isAvailable"] or factor <= 0:
                replacements[position] = dict(region, isAvailable=True, availabilityFactor=factor if factor > 0 else 1)
    for position, replacement in replacements.items():
        regions[position] = replacement
    regions.extend(additions)
    return len(replacements) + len(additions)


def add_missing_regions(status: dict, definitions: list | None, planet: int, race: int) -> int:
    """Status rows for a planet's defined regions that have none: enemy-held, available, half health.

    Same values as the initialize_regions path; rows already in Status (native, or an explicit
    customPlanets region status) are left exactly as they are. Returns how many rows were added.
    """
    if definitions is None or race not in ENEMY_RACES:
        return 0
    rows = status.get("planetRegions")
    if not isinstance(rows, list):
        rows = status["planetRegions"] = []
    have = {r.get("regionIndex") for r in rows if isinstance(r, dict) and r.get("planetIndex") == planet}
    added = 0
    seen: set = set()
    for row in definitions:
        if not isinstance(row, dict) or row.get("planetIndex") != planet:
            continue
        index, maximum = row.get("regionIndex"), row.get("maxHealth")
        if type(index) is not int or index < 0 or index in have or index in seen:
            continue
        if type(maximum) is not int or maximum <= 1:
            continue
        seen.add(index)
        rows.append(dict(planetIndex=planet, regionIndex=index, owner=race, health=maximum // 2, players=0,
                         regerPerSecond=0, isAvailable=True, availabilityFactor=1))
        added += 1
    return added


def enemy_for_plan(target: dict, planet: dict, campaigns: list, entries: list) -> int | None:
    for race in (target["campaign_race"], target["owner"]):
        if race in (2, 3, 4):
            return race
    native = {c.get("race") for c in campaigns if c.get("planetIndex") == target["planet"]
              and c.get("race") in (2, 3, 4)}
    if len(native) == 1:
        return next(iter(native))
    owner = planet.get("owner")
    if owner in (2, 3, 4):
        return owner
    effects = {NATIVE_ENEMY_EFFECTS[e["galacticEffectId"]] for e in entries
               if e["index"] == target["planet"] and e["galacticEffectId"] in NATIVE_ENEMY_EFFECTS}
    return next(iter(effects)) if len(effects) == 1 else None


def region_definitions(info: Any, status: dict) -> list | None:
    """WarInfo planetRegions, only when WarInfo and Status are the same war and layout (CPV rule)."""
    if (isinstance(info, dict) and info.get("warId") == status.get("warId")
            and info.get("layoutVersion") == status.get("layoutVersion")
            and isinstance(info.get("planetRegions"), list)):
        return info["planetRegions"]
    return None


def allocate_id(planet: int, campaign_ids: dict, used: set) -> int:
    candidate = campaign_ids.get(planet)
    if candidate is None or candidate in used:
        candidate = max(used | {0}) + 1
    if candidate >= 2**31:
        raise ValueError("无法分配实验性战役编号")
    campaign_ids[planet] = candidate
    used.add(candidate)
    return candidate


def apply_campaigns(result: dict, info: Any, original: dict, targets: list[dict],
                    campaign_ids: dict, defense_states: dict) -> dict[int, list[str]]:
    """Campaign / region / defense part of CPV rewrite_status (live mode, recovery={}).

    result    the snapshot status being built (mutated in place; effects are handled by the caller)
    original  the base status before any config change: planetStatus, campaigns,
              planetActiveEffects, planetEvents (deep copies)
    campaign_ids / defense_states  persisted between builds (updated in place)
    Returns notes per planet (fallbacks, region skips), in Chinese.
    """
    notes: dict[int, list[str]] = {}
    recovery: dict = {}
    planets = original["planetStatus"]
    campaigns = original["campaigns"]
    entries = original["planetActiveEffects"]
    known_planets = {p["index"] for p in planets}
    targets = [copy.deepcopy(t) for t in targets if t["planet"] in known_planets]
    if not targets:
        return notes
    if not isinstance(result.get("campaigns"), list):
        result["campaigns"] = []
    definitions = region_definitions(info, result)
    if definitions is not None and "planetRegions" not in result:
        result["planetRegions"] = []
    world_info: dict = {}
    if definitions is not None and isinstance(info.get("planetInfos"), list):
        world_info = {row["index"]: row for row in info["planetInfos"]
                      if isinstance(row, dict) and type(row.get("index")) is int}
    native_planets = {row.get("planetIndex") for row in (definitions or [])
                      if isinstance(row, dict) and type(row.get("planetIndex")) is int}
    region_skips: list = []
    for target in targets:
        pid = target["planet"]
        if target["campaign"]:
            planet = next(row for row in planets if row["index"] == pid)
            race = enemy_for_plan(target, planet, campaigns, entries)
            if target["force_open"] and target["campaign_type"] != 4:
                target["campaign_race"] = target["owner"] = race or 2
            elif not any(c["planetIndex"] == pid for c in campaigns):
                target["campaign_race"] = race or 2
            if target["campaign_type"] in (0, 3) and pid in native_planets:
                target["campaign_race"] = race or 2
                target["initialize_regions"] = True
        if target["initialize_regions"] or target["open_regions"]:
            skipped: list = []
            try:
                patch_planet_regions(result.get("planetRegions"), definitions, target, skipped)
            except RegionAvailabilityError as error:
                skipped = [(pid, str(error))]
            region_skips.extend(skipped)
        if target["campaign"] and target["campaign_type"] == 3:
            regions = result.get("planetRegions")
            planet = next(row for row in planets if row["index"] == pid)
            race = enemy_for_plan(target, planet, campaigns, entries)
            usable = isinstance(regions, list) and any(
                isinstance(row, dict) and row.get("planetIndex") == pid
                and row.get("owner") == race and row.get("isAvailable") is True
                and type(row.get("regionIndex")) is int
                and type(row.get("health")) in (int, float) and 0 < row["health"] < math.inf
                and type(row.get("availabilityFactor")) in (int, float)
                and 0 < row["availabilityFactor"] < math.inf for row in regions)
            if not usable:
                target["campaign_type"] = 0
                recovery.setdefault("campaign_fallbacks", {})[pid] = "分区不可用，改用常规解放"
    next_defense_states = copy.deepcopy(defense_states)
    work_ids = dict(campaign_ids)
    used_ids = {c["id"] for c in campaigns} if any(t["campaign"] or t["owner"] for t in targets) else set()
    original_owners = {p["index"]: p.get("owner") for p in planets}
    output_planets = {p["index"]: p for p in result["planetStatus"]}
    for target in targets:
        planet = output_planets[target["planet"]]
        if target["owner"] and planet.get("owner") != target["owner"]:
            planet["owner"] = target["owner"]
        if target["force_open"] and target["campaign_type"] != 4:
            maximum = world_info.get(target["planet"], {}).get("maxHealth")
            health = planet.get("health")
            if type(maximum) is int and maximum > 1 and type(health) in (int, float) and health <= 0:
                planet["health"] = maximum // 2
    for target in targets:
        planet = output_planets[target["planet"]]
        original_owner = original_owners[target["planet"]]
        native_races = {NATIVE_ENEMY_EFFECTS[e["galacticEffectId"]] for e in entries
                        if e["index"] == target["planet"] and e["galacticEffectId"] in NATIVE_ENEMY_EFFECTS}
        inferred_race = original_owner if original_owner in (2, 3, 4) else next(iter(native_races)) if len(native_races) == 1 else 1
        requested_race = target["campaign_race"] or (target["owner"] if target["owner"] in (2, 3, 4) else 0)
        if requested_race:
            for campaign in result.get("campaigns", []):
                if campaign["planetIndex"] == target["planet"] and campaign.get("race") != requested_race:
                    campaign["race"] = requested_race
        if target["campaign"]:
            current = next((c for c in result.get("campaigns", []) if c["planetIndex"] == target["planet"]), None)
            if current is None:
                candidate = allocate_id(target["planet"], work_ids, used_ids)
                current = {"id": candidate, "planetIndex": target["planet"], "type": target["campaign_type"],
                           "count": target["campaign_count"], "race": requested_race or inferred_race}
                result.setdefault("campaigns", []).append(current)
            elif current.get("type") != target["campaign_type"]:
                current["type"] = target["campaign_type"]
            if type(current.get("count")) is not int or current["count"] <= 0 or (
                    (target["force_open"] or target["initialize_regions"])
                    and current["count"] < target["campaign_count"]):
                current["count"] = target["campaign_count"]
            if requested_race and current.get("race") != requested_race:
                current["race"] = requested_race
            if target["campaign_type"] == 4:
                before = copy.deepcopy(result)
                try:
                    apply_defense(result, target, current, next_defense_states)
                except ValueError as error:
                    # An incompatible defense cannot make unrelated planets fail.
                    result.clear()
                    result.update(before)
                    output_planets = {p["index"]: p for p in result["planetStatus"]}
                    pid = target["planet"]
                    existing = [c for c in campaigns if c["planetIndex"] == pid]
                    native_events = original.get("planetEvents")
                    has_native_defense = any(c.get("type") == 4 for c in existing) or (
                        isinstance(native_events, list) and any(
                            isinstance(e, dict) and e.get("planetIndex") == pid and e.get("eventType") == 1
                            for e in native_events))
                    if has_native_defense:
                        untouched = iter(copy.deepcopy(existing))
                        restored = []
                        for row in result["campaigns"]:
                            if row["planetIndex"] != pid:
                                restored.append(row)
                                continue
                            kept = next(untouched, None)
                            if kept is not None:
                                restored.append(kept)
                        result["campaigns"] = restored
                        if "owner" in next(p for p in planets if p["index"] == pid):
                            output_planets[pid]["owner"] = original_owner
                        else:
                            output_planets[pid].pop("owner", None)
                        reason = "防守配置不可用，保留原生防守"
                    else:
                        for row in result["campaigns"]:
                            if row["id"] == current["id"]:
                                row.update(type=0, count=target["campaign_count"], race=target["campaign_race"])
                        output_planets[pid]["owner"] = target["campaign_race"]
                        reason = "防守配置不可用，改用常规解放"
                    recovery.setdefault("campaign_fallbacks", {})[pid] = f"{reason}（{error}）"
    defense_states.clear()
    defense_states.update(next_defense_states)
    campaign_ids.clear()
    campaign_ids.update(work_ids)
    for pid, reason in recovery.get("campaign_fallbacks", {}).items():
        notes.setdefault(pid, []).append(reason)
    for pid, reason in region_skips:
        notes.setdefault(pid, []).append(reason)
    return notes
