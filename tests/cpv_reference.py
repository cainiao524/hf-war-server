"""Verbatim copy of the war-status functions of CPV war-proxy addon.py (reference only).

Extracted by AST from cpv-warproxy/addon.py (sha256 fa4dfa3e6fc618c7ea8a25da6f63cb80fe4fc04a172c3eec68012695ffd7d4ea).
Only EFFECT_PAIRS, NATIVE_ENEMY_EFFECTS, normalize_targets, RegionAvailabilityError,
apply_defense, patch_planet_regions, enemy_for_plan and rewrite_status: no inventory/armory code.
The tests diff hf-war-server's port against these on the same plan and official status.
"""
import copy
import math

EFFECT_PAIRS = ((1202,1203),(1243,1245),(1244,1386),(1248,1249),(1303,1310),
                (1306,1309),(1307,1308),(1360,1361),(1377,1378),(1380,1379),
                (1401,1400),(1402,1403),(1413,1414))


NATIVE_ENEMY_EFFECTS = {1361: 3}


def normalize_targets(plan):
    if plan.get("schema", 2) != 2:
        raise ValueError("不支持的方案版本")
    targets = plan.get("targets")
    if not isinstance(targets, list) or len(targets) > 64:
        raise ValueError("方案最多包含 64 颗星球")
    result, seen = [], set()
    for raw in targets:
        if not isinstance(raw, dict):
            raise ValueError("星球配置无效")
        if type(raw.get("enabled", True)) is not bool:
            raise ValueError("星球开关必须是布尔值")
        if raw.get("enabled", True) is False:
            continue
        planet = raw.get("planet")
        if type(planet) is not int or not 0 <= planet <= 10000 or planet in seen:
            raise ValueError("星球索引无效或重复")
        seen.add(planet)
        effects = raw.get("effects")
        if effects is None:
            effects = plan.get("variants", {}).get(raw.get("variant"), [])
        if not isinstance(effects, list) or len(effects) > 32 or any(type(e) is not int or e <= 0 for e in effects):
            raise ValueError("效果配置无效")
        owner, campaign_type = raw.get("owner", 0), raw.get("campaign_type", 0)
        campaign_race = raw.get("campaign_race", 0)
        if type(campaign_race) is not int or campaign_race not in (0, 1, 2, 3, 4):
            raise ValueError("作战敌人阵营无效")
        if type(owner) is not int or owner not in range(5) or type(campaign_type) is not int or campaign_type not in range(5):
            raise ValueError("阵营或战役类型无效")
        campaign = raw.get("campaign", False)
        if type(campaign) is not bool:
            raise ValueError("战役开关无效")
        force_open = raw.get('force_open', False)
        if type(force_open) is not bool:
            raise ValueError('强制开放开关必须为布尔值')
        campaign = campaign or force_open
        open_regions=raw.get('open_regions',False)
        if type(open_regions) is not bool:
            raise ValueError("分区开放开关必须为布尔值")
        initialize_regions=raw.get('initialize_regions',False)
        if type(initialize_regions) is not bool:
            raise ValueError("分区初始化开关必须为布尔值")
        if initialize_regions and (not campaign or campaign_race not in (2,3,4)):
            raise ValueError("初始化分区需要开启战役并明确选择作战敌人")
        defense = {key: raw.get(key, default) for key, default in (
            ('defense_source', -1), ('defense_level', 20), ('defense_hours', 48), ('defense_count', 38))}
        for key, low, high in (('defense_source', -1, 10000), ('defense_level', 1, 1000), ('defense_hours', 1, 168), ('defense_count', 1, 1000)):
            if type(defense[key]) is not int or not low <= defense[key] <= high:
                raise ValueError('防守战役参数无效：' + key)
        campaign_count = raw.get('campaign_count', 20)
        if type(campaign_count) is not int or not 1 <= campaign_count <= 1000:
            raise ValueError('作战数量无效')
        if campaign_type == 4:
            if not campaign or owner != 1 or campaign_race not in (2, 3, 4):
                raise ValueError('防守战役需要开启战役、超级地球归属和明确的敌人阵营')
            if defense['defense_source'] < 0 or defense['defense_source'] == planet:
                raise ValueError('请选择另一颗敌方星球作为进攻来源')
        result.append(dict(planet=planet, effects=list(dict.fromkeys(effects)), owner=owner, campaign=campaign, force_open=force_open, campaign_type=campaign_type, campaign_race=campaign_race,open_regions=open_regions,initialize_regions=initialize_regions,campaign_count=campaign_count, **defense))
    return result


class RegionAvailabilityError(ValueError):
    pass


def apply_defense(result, target, campaign, states):
    """Build the linked Status records together; never mutate an unrelated event."""
    import math
    now = result.get('time')
    if type(now) not in (int, float) or not math.isfinite(now) or now < 0:
        raise ValueError('防守战役缺少有效的战况时间')
    source = next((p for p in result['planetStatus'] if p['index'] == target['defense_source']), None)
    if source is None or source.get('owner') != target['campaign_race']:
        raise ValueError('进攻来源不在本次战况中，或其归属与所选敌人阵营不符')
    for name in ('planetAttacks', 'planetEvents', 'jointOperations'):
        if not isinstance(result.get(name), list) or any(not isinstance(row, dict) for row in result[name]):
            raise ValueError('防守战役响应结构不兼容：' + name)
    events, joints = result['planetEvents'], result['jointOperations']
    for row in events + joints:
        if type(row.get('id')) is not int or row['id'] < 0 or type(row.get('planetIndex')) is not int:
            raise ValueError('防守事件或联合作战编号不兼容')
    pid = target['planet']
    event = next((e for e in events if e['planetIndex'] == pid and e.get('eventType') == 1 and e.get('campaignId') == campaign['id']), None)
    if any(e['planetIndex'] == pid and e.get('eventType') == 1 and e is not event for e in events):
        raise ValueError('目标星球已有另一条防守事件，请选择其他星球或保留原生战役')
    signature = (campaign['id'], target['defense_source'], target['campaign_race'], target['defense_hours'])
    state = states.get(pid)
    used = {r['id'] for r in events + joints}
    if event is not None:
        eid = event['id']
        start, expire = event.get('startTime'), event.get('expireTime')
    elif state and state['signature'] == signature:
        eid, start, expire = state['id'], state['start'], state['expire']
        if eid in used:
            eid = max(used | {9100 + pid}) + 1
    else:
        eid = max(used | {9100 + pid}) + 1
        start, expire = now, now + target['defense_hours'] * 3600
    if eid >= 2**31 or any(type(t) not in (int, float) or not math.isfinite(t) for t in (start, expire)) or expire <= start:
        raise ValueError('防守战役编号或时间无效')
    if any(j['id'] == eid and j['planetIndex'] != pid for j in joints):
        raise ValueError('防守联合作战编号与其他星球冲突')
    edge = {'source': target['defense_source'], 'target': pid}
    if not any(a.get('source') == edge['source'] and a.get('target') == pid for a in result['planetAttacks']):
        result['planetAttacks'].append(edge)
    maximum = target['defense_level'] * 50000
    fields = dict(id=eid, planetIndex=pid, eventType=1, race=target['campaign_race'], health=maximum * 99 // 100,
                  maxHealth=maximum, startTime=start, expireTime=expire, campaignId=campaign['id'], jointOperationIds=[eid], potentialBuildUp=0)
    if event is None:
        events.append(fields)
    else:
        event.update(fields)
    joint = next((j for j in joints if j['id'] == eid), None)
    if joint is None:
        joints.append(dict(id=eid, planetIndex=pid, hqNodeIndex=2))
    campaign['count'] = target['defense_count']
    states[pid] = dict(signature=signature, id=eid, start=start, expire=expire)


def patch_planet_regions(regions, definitions, target, skipped):
    """Prepare one planet's rows before changing any of them."""
    planet = target['planet']
    if not isinstance(regions, list):
        raise RegionAvailabilityError('当前战况不包含有效分区列表')
    positions = {}
    for position, row in enumerate(regions):
        if not isinstance(row, dict):
            raise RegionAvailabilityError('原生分区结构不兼容')
        if row.get('planetIndex') != planet:
            continue
        index = row.get('regionIndex')
        if type(index) is not int or index < 0 or index in positions:
            raise RegionAvailabilityError('原生分区编号无效或重复')
        positions[index] = position

    replacements = {}
    additions = []
    if target['initialize_regions']:
        if definitions is None:
            raise RegionAvailabilityError('缺少当前战争及布局对应的原生分区定义')
        native = [row for row in definitions if isinstance(row, dict) and row.get('planetIndex') == planet]
        if not native:
            skipped.append((planet, '所选星球没有原生分区定义'))
        seen = set()
        for row in native:
            index, maximum = row.get('regionIndex'), row.get('maxHealth')
            if type(index) is not int or index < 0 or index in seen or type(maximum) is not int or maximum <= 1:
                raise RegionAvailabilityError('原生分区编号或生命值上限不兼容')
            seen.add(index)
            if index not in positions:
                additions.append(dict(planetIndex=planet, regionIndex=index, owner=target['campaign_race'],
                                      health=maximum//2, players=0, regerPerSecond=0,
                                      isAvailable=True, availabilityFactor=1))
                continue
            position = positions[index]
            original = regions[position]
            region = dict(original, owner=target['campaign_race'], isAvailable=True)
            factor = region.get('availabilityFactor')
            if type(factor) not in (int, float) or not math.isfinite(factor) or factor <= 0:
                region['availabilityFactor'] = 1
            health = region.get('health')
            if type(health) not in (int, float) or not math.isfinite(health) or not 0 < health <= maximum:
                region['health'] = maximum//2
            if region != original:
                replacements[position] = region

    if target['open_regions']:
        if not positions and not additions:
            skipped.append((planet, '所选星球缺少原生分区状态'))
        for position in positions.values():
            original = regions[position]
            region = replacements.get(position, original)
            factor = region.get('availabilityFactor')
            if type(region.get('isAvailable')) is not bool or type(factor) not in (int, float) or not math.isfinite(factor):
                raise RegionAvailabilityError('原生分区可用性字段不兼容，已保持原样')
            health = region.get('health')
            if type(health) in (int, float) and health <= 0:
                skipped.append((planet, '分区血量为 0，未开放'))
                continue
            if not region['isAvailable'] or factor <= 0:
                replacements[position] = dict(region, isAvailable=True, availabilityFactor=factor if factor > 0 else 1)
    for position, replacement in replacements.items():
        regions[position] = replacement
    regions.extend(additions)
    return len(replacements) + len(additions)


def enemy_for_plan(target, planet, campaigns, entries):
    for race in (target['campaign_race'], target['owner']):
        if race in (2, 3, 4):
            return race
    native = {c.get('race') for c in campaigns if c.get('planetIndex') == target['planet']
              and c.get('race') in (2, 3, 4)}
    if len(native) == 1:
        return next(iter(native))
    owner = planet.get('owner')
    if owner in (2, 3, 4):
        return owner
    effects = {NATIVE_ENEMY_EFFECTS[e['galacticEffectId']] for e in entries
               if e['index'] == target['planet'] and e['galacticEffectId'] in NATIVE_ENEMY_EFFECTS}
    return next(iter(effects)) if len(effects) == 1 else None


def rewrite_status(document, plan, allowed, campaign_ids=None, effect_types=None,
                   region_reference=None, defense_states=None,
                   region_skips=None, recovery=None):
    """Pure transformation; malformed/unknown schema must fail before mutation."""
    if not isinstance(document, dict):
        raise ValueError("战况响应不是对象，已保持原样")
    entries = document.get("planetActiveEffects")
    planets = document.get("planetStatus")
    if not isinstance(entries, list) or not isinstance(planets, list):
        raise ValueError("战况结构不兼容，已保持原样")
    if any(not isinstance(p, dict) or type(p.get("index")) is not int for p in planets):
        raise ValueError("星球条目结构不兼容，已保持原样")
    pairs = set()
    for entry in entries:
        if not isinstance(entry, dict) or type(entry.get("index")) is not int or type(entry.get("galacticEffectId")) is not int:
            raise ValueError("星球效果条目结构不兼容，已保持原样")
        pairs.add((entry["index"], entry["galacticEffectId"]))
    known_planets = {p["index"] for p in planets if isinstance(p, dict) and type(p.get("index")) is int}
    additions = []
    targets = normalize_targets(plan)
    if recovery is not None:
        missing = [t['planet'] for t in targets if t['planet'] not in known_planets]
        if missing:
            recovery['missing_planets'] = missing
        targets = [t for t in targets if t['planet'] in known_planets]
        for target in targets:
            unsupported = [eid for eid in target['effects'] if allowed is None or eid not in allowed]
            if unsupported:
                recovery.setdefault('unavailable_effects', {})[target['planet']] = unsupported
                target['effects'] = [eid for eid in target['effects'] if eid not in unsupported]
    if recovery is None:
        target_owners = {t['planet']:t['owner'] for t in targets if t['owner']}
        for target in targets:
            if target['campaign_type'] == 4 and target['defense_source'] in target_owners and target_owners[target['defense_source']] != target['campaign_race']:
                raise ValueError('进攻来源的另一份方案会改变其阵营，请先解决冲突')
    # Both members must be present in this session's authoritative catalog and
    # retain their verified types. Cached display data never grants permission.
    if effect_types and allowed is not None:
        for target in targets:
            for tag, presence in EFFECT_PAIRS:
                if (tag in target['effects'] or presence in target['effects']) and effect_types.get(tag)==40 and effect_types.get(presence)==71 and tag in allowed and presence in allowed:
                    for eid in (tag, presence):
                        if eid not in target['effects']:
                            target['effects'].append(eid)
    campaigns = document.get("campaigns", [])
    if any(t["campaign"] or t["owner"] or t["campaign_race"] for t in targets) and (not isinstance(campaigns, list) or any(not isinstance(c, dict) or type(c.get("id")) is not int or type(c.get("planetIndex")) is not int for c in campaigns)):
        raise ValueError("战役结构不兼容，已保持原样")
    for target in targets:
        planet = target["planet"]
        if planet not in known_planets:
            raise ValueError("星球 #"+str(planet)+" 不在本次战况中，已保持原样")
        for effect in target["effects"]:
            if allowed is None or effect not in allowed:
                raise ValueError("效果 #"+str(effect)+" 不在本次战争目录中，已保持原样")
        for effect in target["effects"]:
            if (planet, effect) not in pairs:
                additions.append({"index": planet, "galacticEffectId": effect})
                pairs.add((planet, effect))
    # Work on copies only: one bad target must never leave a partially changed body.
    result = copy.deepcopy(document)
    next_defense_states = copy.deepcopy(defense_states) if defense_states is not None else {}
    result["planetActiveEffects"] = entries + additions
    changes = len(additions)
    definitions = None
    if (isinstance(region_reference, dict)
            and region_reference.get('warId') == document.get('warId')
            and region_reference.get('layoutVersion') == document.get('layoutVersion')
            and isinstance(region_reference.get('planetRegions'), list)):
        definitions = region_reference['planetRegions']
    if recovery is not None and definitions is not None and 'planetRegions' not in result:
        result['planetRegions'] = []
    world_info = {}
    if definitions is not None and isinstance(region_reference.get('planetInfos'), list):
        world_info = {row['index']: row for row in region_reference['planetInfos']
                      if isinstance(row, dict) and type(row.get('index')) is int}
    native_planets = {row.get('planetIndex') for row in (definitions or [])
                      if isinstance(row, dict) and type(row.get('planetIndex')) is int}
    for target in targets:
        pid = target['planet']
        if recovery is not None and target['campaign']:
            planet = next(row for row in planets if row['index'] == pid)
            race = enemy_for_plan(target, planet, campaigns, entries)
            if target['force_open'] and target['campaign_type'] != 4:
                target['campaign_race'] = target['owner'] = race or 2
            elif not any(c['planetIndex'] == pid for c in campaigns):
                target['campaign_race'] = race or 2
            if target['campaign_type'] in (0, 3) and pid in native_planets:
                target['campaign_race'] = race or 2
                target['initialize_regions'] = True
        if target['initialize_regions'] or target['open_regions']:
            skipped = []
            try:
                changes += patch_planet_regions(result.get('planetRegions'), definitions, target, skipped)
            except RegionAvailabilityError as error:
                if recovery is None:
                    raise
                skipped = [(pid, str(error))]
            if region_skips is not None:
                region_skips.extend(skipped)
            if recovery is not None and target['initialize_regions'] and pid in native_planets and not skipped:
                recovery.setdefault('initialized', []).append(pid)
        if recovery is not None and target['campaign'] and target['campaign_type'] == 3:
            regions = result.get('planetRegions')
            planet = next(row for row in planets if row['index'] == pid)
            race = enemy_for_plan(target, planet, campaigns, entries)
            usable = isinstance(regions, list) and any(
                isinstance(row, dict) and row.get('planetIndex') == pid
                and row.get('owner') == race and row.get('isAvailable') is True
                and type(row.get('regionIndex')) is int
                and type(row.get('health')) in (int, float) and 0 < row['health'] < math.inf
                and type(row.get('availabilityFactor')) in (int, float)
                and 0 < row['availabilityFactor'] < math.inf for row in regions)
            if not usable:
                target['campaign_type'] = 0
                recovery.setdefault('campaign_fallbacks', {})[pid] = '分区不可用，改用常规解放'
    output_campaign_ids = campaign_ids
    campaign_ids = dict(campaign_ids) if campaign_ids is not None else {}
    used_ids = {c["id"] for c in campaigns} if any(t["campaign"] or t["owner"] for t in targets) else set()
    original_owners = {p['index']: p.get('owner') for p in planets}
    output_planets = {p['index']: p for p in result['planetStatus']}
    for target in targets:
        planet = output_planets[target['planet']]
        if target['owner'] and planet.get('owner') != target['owner']:
            planet['owner'] = target['owner']
            changes += 1
        if recovery is not None and target['force_open'] and target['campaign_type'] != 4:
            maximum = world_info.get(target['planet'], {}).get('maxHealth')
            health = planet.get('health')
            if type(maximum) is int and maximum > 1 and type(health) in (int, float) and health <= 0:
                planet['health'] = maximum//2
                changes += 1
    for target in targets:
        planet = output_planets[target['planet']]
        original_owner = original_owners[target['planet']]
        native_races = {NATIVE_ENEMY_EFFECTS[e['galacticEffectId']] for e in entries if e['index'] == target['planet'] and e['galacticEffectId'] in NATIVE_ENEMY_EFFECTS}
        inferred_race = original_owner if original_owner in (2, 3, 4) else next(iter(native_races)) if len(native_races) == 1 else 1
        requested_race = target['campaign_race'] or (target['owner'] if target['owner'] in (2, 3, 4) else 0)
        if requested_race:
            for campaign in result.get("campaigns", []):
                if campaign["planetIndex"] == target["planet"] and campaign.get("race") != requested_race:
                    campaign["race"] = requested_race
                    changes += 1
        if target["campaign"]:
            current = next((c for c in result.get("campaigns", []) if c["planetIndex"] == target["planet"]), None)
            if current is None:
                candidate = campaign_ids.get(target["planet"])
                if candidate is None or candidate in used_ids:
                    candidate = max(used_ids | {0}) + 1
                if candidate >= 2**31:
                    raise ValueError("无法分配实验性战役编号")
                campaign_ids[target["planet"]] = candidate
                used_ids.add(candidate)
                current = {"id": candidate, "planetIndex": target["planet"], "type": target["campaign_type"], "count": target["campaign_count"], "race": requested_race or inferred_race}
                result.setdefault("campaigns", []).append(current)
                changes += 1
            elif current.get("type") != target["campaign_type"]:
                current["type"] = target["campaign_type"]
                changes += 1
            if type(current.get('count')) is not int or current['count'] <= 0 or (
                    recovery is not None and (target['force_open'] or target['initialize_regions'])
                    and current['count'] < target['campaign_count']):
                current['count'] = target['campaign_count']
                changes += 1
            if requested_race and current.get("race") != requested_race:
                current["race"] = requested_race
                changes += 1
            if target['campaign_type'] == 4:
                before = copy.deepcopy(result)
                try:
                    apply_defense(result, target, current, next_defense_states)
                except ValueError as error:
                    if recovery is None:
                        raise
                    # An incompatible defense cannot make unrelated planets fail.
                    result.update(before)
                    output_planets = {p['index']: p for p in result['planetStatus']}
                    pid = target['planet']
                    existing = [c for c in campaigns if c['planetIndex'] == pid]
                    native_events = document.get('planetEvents')
                    has_native_defense = any(c.get('type') == 4 for c in existing) or (
                        isinstance(native_events, list) and any(
                            isinstance(e, dict) and e.get('planetIndex') == pid and e.get('eventType') == 1
                            for e in native_events))
                    if has_native_defense:
                        untouched = iter(copy.deepcopy(existing))
                        restored = []
                        for row in result['campaigns']:
                            if row['planetIndex'] != pid:
                                restored.append(row)
                                continue
                            original = next(untouched, None)
                            if original is not None:
                                restored.append(original)
                        result['campaigns'] = restored
                        if 'owner' in next(p for p in planets if p['index'] == pid):
                            output_planets[pid]['owner'] = original_owner
                        else:
                            output_planets[pid].pop('owner', None)
                        reason = '防守配置不可用，保留原生防守'
                    else:
                        for row in result['campaigns']:
                            if row['id'] == current['id']:
                                row.update(type=0, count=target['campaign_count'], race=target['campaign_race'])
                        output_planets[pid]['owner'] = target['campaign_race']
                        reason = '防守配置不可用，改用常规解放'
                    recovery.setdefault('campaign_fallbacks', {})[pid] = f'{reason}（{error}）'
                    changes += 1
                else:
                    changes += int(result != before)
    if defense_states is not None:
        defense_states.clear()
        defense_states.update(next_defense_states)
    if output_campaign_ids is not None:
        output_campaign_ids.clear()
        output_campaign_ids.update(campaign_ids)
    return result if changes else document, changes
