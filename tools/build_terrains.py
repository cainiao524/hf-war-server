#!/usr/bin/env python3
"""Build data/terrains.json: every client planet_data row (settingsHash -> terrain).

Sources (local files only, nothing fetched):
  * HD2-Host-Operations src/catalog_data.c  (biomes[] table, game build 25480438)
      -> settingsHash, debug_name, setup, region, native index (or NO_INDEX = hidden row)
  * hd2-datamined docs/tables/PLANET-INDEX-26088801.md  (build 26088801)
      -> display name / planet type / table row, joined by debug_name ONLY when the
         debug_name is unique in both files AND the setup string agrees.

settingsHash values come only from catalog_data.c. Names joined from the other build are
labelled with their build; nothing is guessed.

Usage: python3 tools/build_terrains.py [--hostops DIR] [--datamined DIR] [--out data/terrains.json]
"""
from __future__ import annotations

import argparse
import collections
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
ROW = re.compile(r'\{\s*(\d+)u,\s*(HOST_OPERATIONS_NO_INDEX|\d+u),\s*"([^"]*)",\s*"([^"]*)",\s*"([^"]*)"\s*\}')

# Hand-written Chinese labels for the well-known hidden rows (names themselves come from datamined).
FEATURED = {
    721718208: ("uvp", "UVP 阿尔法（落叶林·绯红）"),
    3860924039: ("uvp", "UVP 贝塔（原始·死寂）"),
    3756972388: ("uvp", "UVP 伽马（绿洲·荒凉）"),
    2621050767: ("uvp", "UVP 德尔塔（沼泽·幽魂）"),
    3843221315: ("void", "寂域源头星（rift）"),
    3465898597: ("void", "rift 地形模板（无名）"),
    1893896155: ("tutorial", "教程地形（星图显示为火星）"),
    982935642: ("tutorial", "教程地形 2"),
    1321031843: ("anomalous", "异常星系（冰川）"),
}


def parse_catalog(path: Path) -> tuple[str, list[dict]]:
    text = path.read_text(encoding="utf-8")
    m = re.search(r"game build (\d+)", text)
    build = m.group(1) if m else "?"
    body = text.split("const BiomeEntry biomes[] = {", 1)[1].split("};", 1)[0]
    rows = []
    for h, idx, label, setup, region in ROW.findall(body):
        hidden = idx == "HOST_OPERATIONS_NO_INDEX"
        rows.append({
            "settingsHash": int(h),
            "index": None if hidden else int(idx[:-1]),
            # for indexed rows the label is the planet name; for hidden rows it is the debug_name
            "debug": label if hidden else "",
            "catalogName": "" if hidden else label,
            "setup": setup,
            "region": region,
        })
    return build, rows


def parse_datamined(path: Path) -> tuple[str, list[dict]]:
    text = path.read_text(encoding="utf-8")
    m = re.search(r"build (\d+)", text)
    build = m.group(1) if m else "?"
    out = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 8 or not cells[0].isdigit():
            continue
        row, idx, name, ptype, setup, region, _presence, debug = cells
        out.append({"row": int(row), "index": None if idx in ("—", "-", "") else int(idx),
                    "name": name, "type": ptype, "setup": "" if setup in ("—", "-") else setup,
                    "region": region, "debug": debug.strip("`")})
    return build, out


def build(hostops: Path, datamined: Path) -> dict:
    cbuild, crows = parse_catalog(hostops / "src" / "catalog_data.c")
    dbuild, drows = parse_datamined(datamined / "docs" / "tables" / f"PLANET-INDEX-26088801.md")
    cdebug = collections.Counter(r["debug"] for r in crows if r["debug"])
    ddebug = collections.Counter(r["debug"] for r in drows)
    dby = {r["debug"]: r for r in drows}
    hidden = []
    for r in crows:
        if r["index"] is not None:
            continue
        t = {"settingsHash": r["settingsHash"], "debug": r["debug"], "setup": r["setup"], "region": r["region"]}
        d = dby.get(r["debug"])
        if d and cdebug[r["debug"]] == 1 and ddebug[r["debug"]] == 1 and d["index"] is None:
            if not d["setup"] or d["setup"] == r["setup"]:
                if d["name"] not in ("—", "-", ""):
                    t["name"] = d["name"]
                t["type"] = d["type"]
                t["row"] = d["row"]
            else:
                t["note"] = f"datamined {dbuild} 同名行 setup={d['setup']} 与 catalog 不一致，未取名字"
        elif r["debug"] and cdebug[r["debug"]] > 1:
            t["note"] = f"debug_name 在 catalog 里出现 {cdebug[r['debug']]} 次，无法按名字对应"
        if r["settingsHash"] in FEATURED:
            t["group"], t["zh"] = FEATURED[r["settingsHash"]]
            t["kind"] = "featured"
        elif r["debug"].startswith("planet_dev_"):
            t["kind"] = "dev"
        elif re.fullmatch(r"planet_\d+", r["debug"]):
            t["kind"] = "unused"
        else:
            t["kind"] = "template"
        hidden.append(t)
    order = {"featured": 0, "dev": 1, "template": 2, "unused": 3}
    feat = list(FEATURED)
    hidden.sort(key=lambda t: (order[t["kind"]], feat.index(t["settingsHash"]) if t["kind"] == "featured" else 0,
                               t["region"], t["debug"], t["settingsHash"]))
    indexed = {r["index"]: {"settingsHash": r["settingsHash"], "setup": r["setup"], "region": r["region"]}
               for r in crows if r["index"] is not None}
    return {
        "scope": "Client planet_data rows. settingsHash/setup/region from HD2-Host-Operations src/catalog_data.c "
                 f"(game build {cbuild}); names/type from hd2-datamined PLANET-INDEX ({dbuild}) joined by unique "
                 "debug_name with matching setup. Whether HellForge/the current game build accepts each row is unverified.",
        "hashBuild": cbuild,
        "nameBuild": dbuild,
        "hidden": hidden,
        "indexed": {str(k): v for k, v in sorted(indexed.items())},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hostops", default="/workspace/repos/HD2-Host-Operations")
    ap.add_argument("--datamined", default="/workspace/repos/hd2-datamined")
    ap.add_argument("--out", default=str(HERE / "data" / "terrains.json"))
    a = ap.parse_args()
    data = build(Path(a.hostops), Path(a.datamined))
    Path(a.out).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    named = sum(1 for t in data["hidden"] if t.get("name"))
    print(f"hidden rows {len(data['hidden'])} (named {named}), indexed rows {len(data['indexed'])} -> {a.out}")


if __name__ == "__main__":
    main()
