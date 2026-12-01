"""Custom planets: new planet indices and overrides of existing ones (config "customPlanets").

A planet in war 801 is two rows with the same index: warInfo.planetInfos (what the planet is: the
client planet_data row chosen by settingsHash, map position, waypoints, sector, maxHealth...) and
status.planetStatus (owner, health, regen, players, position). This module writes both rows from one
config entry so they never disagree, before campaigns and effects are applied (so the normal
per-planet config in "planets" - campaigns, effects, variants - works on custom planets too).

Config entry (all keys optional except index; integers stay integers):
  index            int    planet index
  mode             str    "new" (default): add a planet that the base war does not have
                          "override": change fields of a planet the base war has
  label            str    name shown in the admin panel only (the game takes names from settingsHash)
  settingsHash     int    client planet_data row (terrain template); required for "new"
  planetNameId32   int    WarInfo field, meaning unverified (official rows use 0 or 1441504339)
  planetBiomeId32  int    WarInfo field, meaning unverified (official rows use 0)
  position         {x, y} map position (numbers); "new" defaults to the origin
  hidden           bool   put the planet at the origin (0, 0), behind Super Earth, like 264/265
  unreachable      bool   add effect 1190 "Unreachable Planet" (removable like any base effect)
  sector           int
  waypoints        [int]  supply-line neighbours (indices that exist in the war)
  maxHealth        int    WarInfo maxHealth (new default 1000000)
  initialOwner     int    1..4 (new default 1)
  disabled         bool   (new default false)
  owner            int    1..4 Status owner (new default initialOwner)
  health           int    Status health (new default maxHealth)
  regenPerSecond   number Status regen (new default 4.1666665, the official common value)
  copyRegionsFrom  int    copy that planet's WarInfo planetRegions definitions (cities) to this one
  regions          [obj]  replace this planet's city regions (WarInfo.planetRegions definitions, and the
                          Status.planetRegions rows of this planet). regionIndex = position in the list.
                          Each item: settingsHash (int, the client region template; reuse an official
                          one), regionSize 0..3, maxHealth, flags, damageMultiplier (defaults copied from
                          an official region with the same settingsHash), label (panel only, never sent),
                          status {owner 1..4, health, regenPerSecond, isAvailable, availabilityFactor}
                          (optional: without it the slot keeps the live Status row if the slot still has
                          the same template, otherwise it has no Status row until a city campaign
                          initialises it). [] = no regions. Overrides copyRegionsFrom.
"""

from __future__ import annotations

import copy
from typing import Any

UNREACHABLE_EFFECT = 1190
DEFAULT_REGEN = 4.1666665
DEFAULT_MAX_HEALTH = 1000000
MAX_INDEX = 100000
U32 = 0xFFFFFFFF
OWNERS = (1, 2, 3, 4)
MODES = ("new", "override")
KEYS = ("index", "mode", "label", "settingsHash", "planetNameId32", "planetBiomeId32", "position", "hidden",
        "unreachable", "sector", "waypoints", "maxHealth", "initialOwner", "disabled", "owner", "health",
        "regenPerSecond", "copyRegionsFrom", "regions", "note")

# WarInfo.planetRegions regionSize (community API labels); official war 801 uses only these four.
REGION_SIZES = {0: "Settlement", 1: "Town", 2: "City", 3: "MegaCity"}
REGION_SIZES_ZH = {0: "聚落", 1: "小镇", 2: "城市", 3: "巨型城市"}
# Most common official maxHealth per size (war 801: 100000/200000/400000/600000).
REGION_DEFAULT_HEALTH = {0: 100000, 1: 200000, 2: 400000, 3: 600000}
REGION_DEFAULT_DAMAGE = 1.5
MAX_REGIONS = 32
REGION_KEYS = ("settingsHash", "regionSize", "maxHealth", "flags", "damageMultiplier", "label", "status")
REGION_STATUS_KEYS = ("owner", "health", "regenPerSecond", "isAvailable", "availabilityFactor")

# Terrain templates (client planet_data rows) without a war index, from HD2-Host-Operations
# src/catalog_data.c generated for game build 25480438. Names from hd2-datamined PLANET-INDEX-26088801
# matched by debug_name. Whether a later build keeps the same rows is unverified.
TERRAIN_PRESETS = [
    {"settingsHash": 721718208, "name": "UVP ALPHA", "zh": "UVP 阿尔法（落叶林·绯红）", "debug": "planet_386", "setup": "forest_deciduous_crimson"},
    {"settingsHash": 3860924039, "name": "UVP BETA", "zh": "UVP 贝塔（原始·死寂）", "debug": "planet_387", "setup": "forest_primordial_dead"},
    {"settingsHash": 3756972388, "name": "UVP GAMMA", "zh": "UVP 伽马（绿洲·荒凉）", "debug": "planet_388", "setup": "desert_oasis_bleak"},
    {"settingsHash": 2621050767, "name": "UVP DELTA", "zh": "UVP 德尔塔（沼泽·幽魂）", "debug": "planet_390", "setup": "forest_swamp_haunted"},
    {"settingsHash": 3843221315, "name": "VOID SOURCE PLANET", "zh": "寂域源头星（rift）", "debug": "planet_dev_10", "setup": "forest_rift_active"},
    {"settingsHash": 3465898597, "name": "rift template", "zh": "rift 地形模板（无名）", "debug": "planet_forest_rift_active", "setup": "forest_rift_active"},
    {"settingsHash": 1893896155, "name": "UNDISCLOSED LOCATION (Mars)", "zh": "教程地形（星图显示为火星）", "debug": "planet_tutorial", "setup": "tutorial"},
    {"settingsHash": 982935642, "name": "UNDISCLOSED LOCATION 2", "zh": "教程地形 2", "debug": "planet_tutorial_02", "setup": "tutorial_02"},
    {"settingsHash": 1321031843, "name": "ANOMALOUS SYSTEM", "zh": "异常星系（冰川）", "debug": "planet_380", "setup": "arctic_glacier_base"},
]
PRESET_SOURCE = "HD2-Host-Operations src/catalog_data.c (game build 25480438); in-game use under HellForge unverified"


def load_terrains(data_dir) -> dict:
    """data/terrains.json (built by tools/build_terrains.py): every hidden planet_data row
    (no war index) plus the terrain of each indexed row. Falls back to TERRAIN_PRESETS."""
    from pathlib import Path
    import json
    path = Path(data_dir) / "terrains.json"
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        hidden = [t for t in body.get("hidden") or [] if isinstance(t, dict) and _is_int(t.get("settingsHash"))]
        indexed = {int(k): v for k, v in (body.get("indexed") or {}).items() if isinstance(v, dict)}
        return {"hidden": hidden, "indexed": indexed, "scope": body.get("scope") or PRESET_SOURCE,
                "hashBuild": body.get("hashBuild"), "nameBuild": body.get("nameBuild")}
    except (OSError, ValueError):
        hidden = [{"settingsHash": t["settingsHash"], "debug": t["debug"], "setup": t["setup"], "region": "",
                   "name": t["name"], "zh": t["zh"], "kind": "featured"} for t in TERRAIN_PRESETS]
        return {"hidden": hidden, "indexed": {}, "scope": PRESET_SOURCE, "hashBuild": "25480438", "nameBuild": None}


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v: Any) -> bool:
    return (isinstance(v, (int, float))) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


def normalize(raw: Any, base_indices: set[int] | None = None) -> dict:
    """Validate one entry (Chinese ValueError messages). Returns a cleaned copy.

    base_indices: indices of the base war; "new" may not reuse one, "override" must use one.
    """
    if not isinstance(raw, dict):
        raise ValueError("自创星球条目必须是对象")
    unknown = [k for k in raw if k not in KEYS]
    if unknown:
        raise ValueError("未知字段：" + ", ".join(map(str, unknown)))
    idx = raw.get("index")
    if not _is_int(idx) or not 0 <= idx <= MAX_INDEX:
        raise ValueError(f"星球编号必须是 0..{MAX_INDEX} 的整数")
    mode = raw.get("mode", "new")
    if mode not in MODES:
        raise ValueError("mode 只能是 new 或 override")
    out: dict = {"index": idx, "mode": mode}
    if base_indices is not None:
        if mode == "new" and idx in base_indices:
            raise ValueError(f"#{idx} 已在底图战局里；要改它请用「覆盖现有星球」模式")
        if mode == "override" and idx not in base_indices:
            raise ValueError(f"#{idx} 不在底图战局里，不能覆盖；新星球请用「新建」模式")
    for key in ("label", "note"):
        if key in raw:
            if not isinstance(raw[key], str):
                raise ValueError(f"{key} 必须是文字")
            out[key] = raw[key][:120]
    for key in ("settingsHash", "planetNameId32", "planetBiomeId32"):
        if key in raw:
            if not _is_int(raw[key]) or not 0 <= raw[key] <= U32:
                raise ValueError(f"{key} 必须是 0..4294967295 的整数")
            out[key] = raw[key]
    if mode == "new" and not out.get("settingsHash"):
        raise ValueError("新星球必须填写地形模板 settingsHash（非 0）")
    if "position" in raw:
        pos = raw["position"]
        if not isinstance(pos, dict) or not _is_num(pos.get("x")) or not _is_num(pos.get("y")):
            raise ValueError("position 必须是 {x, y} 数字")
        if abs(pos["x"]) > 1.0 or abs(pos["y"]) > 1.0:
            raise ValueError("坐标必须在 -1..1 之间")
        out["position"] = {"x": pos["x"], "y": pos["y"]}
    for key in ("hidden", "unreachable", "disabled"):
        if key in raw:
            if not isinstance(raw[key], bool):
                raise ValueError(f"{key} 必须是 true/false")
            out[key] = raw[key]
    if "sector" in raw:
        if not _is_int(raw["sector"]) or not 0 <= raw["sector"] <= 10000:
            raise ValueError("sector 必须是 0..10000 的整数")
        out["sector"] = raw["sector"]
    if "waypoints" in raw:
        wp = raw["waypoints"]
        if not isinstance(wp, list) or any(not _is_int(w) or w < 0 for w in wp):
            raise ValueError("waypoints 必须是星球编号列表")
        if idx in wp:
            raise ValueError("waypoints 不能连到自己")
        out["waypoints"] = list(dict.fromkeys(wp))
    for key, lo in (("maxHealth", 1), ("health", 0)):
        if key in raw:
            if not _is_int(raw[key]) or not lo <= raw[key] <= 2**31 - 1:
                raise ValueError(f"{key} 必须是 {lo}..2147483647 的整数")
            out[key] = raw[key]
    for key in ("initialOwner", "owner"):
        if key in raw:
            if raw[key] not in OWNERS or not _is_int(raw[key]):
                raise ValueError(f"{key} 必须是 1..4")
            out[key] = raw[key]
    if "regenPerSecond" in raw:
        if not _is_num(raw["regenPerSecond"]) or raw["regenPerSecond"] < 0:
            raise ValueError("regenPerSecond 必须是非负数")
        out["regenPerSecond"] = raw["regenPerSecond"]
    if "copyRegionsFrom" in raw:
        if not _is_int(raw["copyRegionsFrom"]) or raw["copyRegionsFrom"] == idx:
            raise ValueError("copyRegionsFrom 必须是另一颗星的编号")
        out["copyRegionsFrom"] = raw["copyRegionsFrom"]
    if "regions" in raw:
        out["regions"] = normalize_regions(raw["regions"])
    return out


def normalize_regions(raw: Any) -> list[dict]:
    """Validate a "regions" list (Chinese ValueError). Keeps integers as integers."""
    if not isinstance(raw, list):
        raise ValueError("regions 必须是列表")
    if len(raw) > MAX_REGIONS:
        raise ValueError(f"一颗星最多 {MAX_REGIONS} 个分区（官方最多 8 个）")
    out = []
    for n, item in enumerate(raw):
        where = f"分区 {n}："
        if not isinstance(item, dict):
            raise ValueError(where + "必须是对象")
        unknown = set(item) - set(REGION_KEYS)
        if unknown:
            raise ValueError(where + "未知字段 " + "、".join(sorted(unknown)))
        r: dict = {}
        h = item.get("settingsHash")
        if not _is_int(h) or not 0 < h <= U32:
            raise ValueError(where + "settingsHash 必须是 1..4294967295 的整数（分区模板）")
        r["settingsHash"] = h
        if "regionSize" in item:
            if not _is_int(item["regionSize"]) or item["regionSize"] not in REGION_SIZES:
                raise ValueError(where + "regionSize 必须是 0..3（聚落 / 小镇 / 城市 / 巨型城市）")
            r["regionSize"] = item["regionSize"]
        if "maxHealth" in item:
            if not _is_int(item["maxHealth"]) or not 2 <= item["maxHealth"] <= 2**31 - 1:
                raise ValueError(where + "maxHealth 必须是 2..2147483647 的整数")
            r["maxHealth"] = item["maxHealth"]
        if "flags" in item:
            if not _is_int(item["flags"]) or not 0 <= item["flags"] <= U32:
                raise ValueError(where + "flags 必须是非负整数")
            r["flags"] = item["flags"]
        if "damageMultiplier" in item:
            if not _is_num(item["damageMultiplier"]) or not 0 < item["damageMultiplier"] <= 100:
                raise ValueError(where + "damageMultiplier 必须是 0..100 的数")
            r["damageMultiplier"] = item["damageMultiplier"]
        if "label" in item:
            if not isinstance(item["label"], str) or len(item["label"]) > 120:
                raise ValueError(where + "label 必须是 120 字以内的文字")
            if item["label"].strip():
                r["label"] = item["label"].strip()
        if "status" in item and item["status"] is not None:
            st = item["status"]
            if not isinstance(st, dict) or set(st) - set(REGION_STATUS_KEYS):
                raise ValueError(where + "status 只能有 " + "、".join(REGION_STATUS_KEYS))
            o: dict = {}
            if "owner" in st:
                if not _is_int(st["owner"]) or st["owner"] not in OWNERS:
                    raise ValueError(where + "status.owner 必须是 1..4")
                o["owner"] = st["owner"]
            if "health" in st:
                if not _is_int(st["health"]) or not 0 <= st["health"] <= 2**31 - 1:
                    raise ValueError(where + "status.health 必须是非负整数")
                if "maxHealth" in r and st["health"] > r["maxHealth"]:
                    raise ValueError(where + "status.health 不能超过 maxHealth")
                o["health"] = st["health"]
            if "regenPerSecond" in st:
                if not _is_num(st["regenPerSecond"]) or st["regenPerSecond"] < 0:
                    raise ValueError(where + "status.regenPerSecond 必须是非负数")
                o["regenPerSecond"] = st["regenPerSecond"]
            if "isAvailable" in st:
                if not isinstance(st["isAvailable"], bool):
                    raise ValueError(where + "status.isAvailable 必须是 true/false")
                o["isAvailable"] = st["isAvailable"]
            if "availabilityFactor" in st:
                if not _is_num(st["availabilityFactor"]) or not 0 <= st["availabilityFactor"] <= 1:
                    raise ValueError(where + "status.availabilityFactor 必须是 0..1")
                o["availabilityFactor"] = st["availabilityFactor"]
            r["status"] = o
        out.append(r)
    return out


def region_templates(info: dict) -> dict[int, dict]:
    """settingsHash -> first official region definition using it (defaults for new regions)."""
    out: dict[int, dict] = {}
    for r in info.get("planetRegions") or []:
        if isinstance(r, dict) and _is_int(r.get("settingsHash")) and r["settingsHash"] not in out:
            out[r["settingsHash"]] = r
    return out


def build_regions(idx: int, specs: list[dict], templates: dict[int, dict], lines: list[str]) -> tuple[list[dict], list[dict]]:
    """(WarInfo definitions, Status rows) for one planet from normalized specs."""
    defs, rows = [], []
    for n, spec in enumerate(specs):
        tpl = templates.get(spec["settingsHash"]) or {}
        size = spec.get("regionSize", tpl.get("regionSize"))
        if size is None:
            size = 2
            lines.append(f"分区 {n}：settingsHash {spec['settingsHash']} 不是官方分区模板，又没填 regionSize，按城市（2）处理")
        max_health = spec.get("maxHealth", tpl.get("maxHealth") if tpl.get("regionSize") == size and _is_int(tpl.get("maxHealth"))
                              else REGION_DEFAULT_HEALTH.get(size, 400000))
        d = {"planetIndex": idx, "regionIndex": n, "settingsHash": spec["settingsHash"], "maxHealth": max_health,
             "regionSize": size, "flags": spec.get("flags", tpl.get("flags", 0)),
             "damageMultiplier": spec.get("damageMultiplier", tpl.get("damageMultiplier", REGION_DEFAULT_DAMAGE))}
        defs.append(d)
        st = spec.get("status")
        if st is not None:
            rows.append({"planetIndex": idx, "regionIndex": n, "owner": st.get("owner", 1),
                         "health": min(st.get("health", max_health), max_health),
                         # official Status spells this field "regerPerSecond"
                         "regerPerSecond": st.get("regenPerSecond", 0),
                         "availabilityFactor": st.get("availabilityFactor", 1),
                         "isAvailable": st.get("isAvailable", True), "players": 0})
    if not templates or any(s["settingsHash"] not in templates for s in specs):
        unknown = [str(s["settingsHash"]) for s in specs if s["settingsHash"] not in templates]
        if unknown:
            lines.append("这些分区 settingsHash 不在官方 WarInfo 里（客户端可能没有这个模板）：" + "、".join(unknown))
    return defs, rows


def normalize_list(raw: Any, base_indices: set[int] | None = None) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("customPlanets 必须是列表")
    out, seen = [], set()
    for item in raw:
        entry = normalize(item, base_indices)
        if entry["index"] in seen:
            raise ValueError(f"customPlanets 里 #{entry['index']} 重复")
        seen.add(entry["index"])
        out.append(entry)
    return out


def effect_additions(entries: Any) -> dict[int, list[int]]:
    """Effects a custom entry adds as part of the planet's base (so the panel can remove them)."""
    out: dict[int, list[int]] = {}
    for e in entries or []:
        if isinstance(e, dict) and _is_int(e.get("index")) and e.get("unreachable") is True:
            out[e["index"]] = [UNREACHABLE_EFFECT]
    return out


def apply(info: dict, status: dict, raw_entries: Any) -> tuple[dict[int, list[str]], set[int]]:
    """Write custom planets into warInfo.planetInfos and status.planetStatus (same index, same position).

    Invalid entries are skipped with a note, never raise. Returns (notes per index, indices applied).
    """
    notes: dict[int, list[str]] = {}
    applied: set[int] = set()
    infos = info.setdefault("planetInfos", [])
    rows = status.setdefault("planetStatus", [])
    by_info = {p.get("index"): p for p in infos if isinstance(p, dict)}
    by_row = {p.get("index"): p for p in rows if isinstance(p, dict)}
    base_indices = set(by_info)
    entries = raw_entries if isinstance(raw_entries, list) else []
    valid: list[dict] = []
    for raw in entries:
        idx = raw.get("index") if isinstance(raw, dict) else None
        try:
            entry = normalize(raw, base_indices)
        except ValueError as error:
            key = idx if _is_int(idx) else -1
            notes.setdefault(key, []).append(f"自创星球设置已忽略：{error}")
            continue
        if entry["index"] in applied:
            notes.setdefault(entry["index"], []).append("重复的自创星球条目，只用第一条")
            continue
        applied.add(entry["index"])
        valid.append(entry)
    all_indices = base_indices | applied
    region_src = [r for r in info.get("planetRegions") or [] if isinstance(r, dict)]
    templates = region_templates(info)
    for entry in valid:
        idx = entry["index"]
        lines = notes.setdefault(idx, [])
        if entry["mode"] == "new":
            max_health = entry.get("maxHealth", DEFAULT_MAX_HEALTH)
            owner0 = entry.get("initialOwner", 1)
            pinfo = {
                "index": idx,
                "settingsHash": entry["settingsHash"],
                "planetNameId32": entry.get("planetNameId32", 0),
                "planetBiomeId32": entry.get("planetBiomeId32", 0),
                "position": {"x": 0, "y": 0},
                "waypoints": [],
                "sector": entry.get("sector", 0),
                "maxHealth": max_health,
                "disabled": entry.get("disabled", False),
                "initialOwner": owner0,
            }
            prow = {
                "index": idx,
                "owner": entry.get("owner", owner0),
                "health": entry.get("health", max_health),
                "regenPerSecond": entry.get("regenPerSecond", DEFAULT_REGEN),
                "players": 0,
                "position": {"x": 0, "y": 0},
            }
            infos.append(pinfo)
            rows.append(prow)
            by_info[idx], by_row[idx] = pinfo, prow
            lines.append("新星球（服务端自创）：HellForge 下游戏是否接受这个编号未经实测")
        else:
            pinfo = by_info[idx]
            prow = by_row.get(idx)
            if prow is None:
                prow = {"index": idx, "owner": pinfo.get("initialOwner", 1), "health": pinfo.get("maxHealth", DEFAULT_MAX_HEALTH),
                        "regenPerSecond": DEFAULT_REGEN, "players": 0, "position": copy.deepcopy(pinfo.get("position") or {"x": 0, "y": 0})}
                rows.append(prow)
                by_row[idx] = prow
            for key in ("settingsHash", "planetNameId32", "planetBiomeId32", "sector", "maxHealth", "disabled", "initialOwner"):
                if key in entry:
                    pinfo[key] = entry[key]
            for key in ("owner", "health", "regenPerSecond"):
                if key in entry:
                    prow[key] = entry[key]
            if "settingsHash" in entry:
                lines.append("地形模板已覆盖（settingsHash）：HellForge 下是否生效未经实测")
        # Position is written to both rows only when the entry sets one (an override without a
        # position keeps the base rows untouched; official data can differ, e.g. a moving planet).
        pos = None
        if entry.get("hidden") is True:
            pos = {"x": 0, "y": 0}
        elif "position" in entry:
            pos = dict(entry["position"])
        if pos is not None:
            pinfo["position"] = pos
            prow["position"] = dict(pos)
        if "waypoints" in entry:
            missing = [w for w in entry["waypoints"] if w not in all_indices]
            if missing:
                lines.append("waypoints 指向不存在的星球，已去掉：" + "、".join("#" + str(w) for w in missing))
            pinfo["waypoints"] = [w for w in entry["waypoints"] if w in all_indices]
        src = entry.get("copyRegionsFrom")
        if "regions" in entry:
            if _is_int(src):
                lines.append(f"同时设置了 regions 和 copyRegionsFrom：用 regions，没有从 #{src} 复制")
            defs, srows = build_regions(idx, entry["regions"], templates, lines)
            old_defs = {r.get("regionIndex"): r for r in info.get("planetRegions") or []
                        if isinstance(r, dict) and r.get("planetIndex") == idx}
            info["planetRegions"] = [r for r in info.get("planetRegions") or []
                                     if not (isinstance(r, dict) and r.get("planetIndex") == idx)] + defs
            old = status.get("planetRegions")
            dropped = [r for r in old or [] if isinstance(r, dict) and r.get("planetIndex") == idx]
            # A region without "status" keeps the live Status row of the same slot when the slot still
            # holds the same template (so editing one city does not freeze or wipe the others).
            written = {r["regionIndex"] for r in srows}
            for r in dropped:
                ri = r.get("regionIndex")
                if ri in written or not _is_int(ri) or ri >= len(defs):
                    continue
                if (old_defs.get(ri) or {}).get("settingsHash") == defs[ri]["settingsHash"]:
                    keep = copy.deepcopy(r)
                    if _is_int(keep.get("health")) and keep["health"] > defs[ri]["maxHealth"]:
                        keep["health"] = defs[ri]["maxHealth"]
                    srows.append(keep)
            srows.sort(key=lambda r: r["regionIndex"])
            status["planetRegions"] = [r for r in old or [] if not (isinstance(r, dict) and r.get("planetIndex") == idx)] + srows
            if dropped and len(dropped) != len(srows):
                lines.append(f"分区已按设置重写：原来 {len(dropped)} 条分区状态换成 {len(srows)} 条")
            lines.append(f"自定义城市分区 {len(defs)} 个（名字、外观、位置由客户端按分区 settingsHash 决定；游戏内效果未经实测）")
        elif _is_int(src):
            own = [r for r in info.get("planetRegions") or [] if isinstance(r, dict) and r.get("planetIndex") == idx]
            donor = [r for r in region_src if r.get("planetIndex") == src]
            if own:
                lines.append(f"已有分区定义，没有从 #{src} 复制")
            elif not donor:
                lines.append(f"#{src} 没有分区定义，没有复制")
            else:
                for r in donor:
                    c = copy.deepcopy(r)
                    c["planetIndex"] = idx
                    info.setdefault("planetRegions", []).append(c)
                lines.append(f"从 #{src} 复制了 {len(donor)} 个城市分区定义（位置和外观由客户端模板决定；实际效果未经实测）")
    return {k: v for k, v in notes.items() if v}, applied
