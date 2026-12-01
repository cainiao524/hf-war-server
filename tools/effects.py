#!/usr/bin/env python3
"""Look up effect IDs in the bundled catalogue (data/effects-catalog-zh.csv + data/official/galactic-war-effects.json).

  python3 tools/effects.py 腐蚀            # name search (zh / en / community name)
  python3 tools/effects.py 1430 1431       # by id
  python3 tools/effects.py --type 40       # by effectType
  python3 tools/effects.py --planets       # only ids on a planet in the official base now
Names are community/CPV labels (unverified against game localisation); type/hash/values are official.
"""
import argparse, csv, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
RISK = {1408, 1409, 1410, 1411, 1414, 1417, 1418, 1426, 1427, 1428, 1430, 1431, 1432, 1433, 1434}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("terms", nargs="*")
    ap.add_argument("--type", type=int)
    ap.add_argument("--planets", action="store_true")
    a = ap.parse_args()
    gwe = {e["id"]: e for e in json.loads((HERE / "data/official/galactic-war-effects.json").read_text(encoding="utf-8"))}
    names = {}
    with open(HERE / "data/effects-catalog-zh.csv", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            names[int(r["id"])] = r
    on = {}
    status = HERE / "data/official/status.json"
    if status.is_file():
        for row in json.loads(status.read_text(encoding="utf-8")).get("planetActiveEffects", []):
            on.setdefault(row["galacticEffectId"], []).append(row["index"])
    n = 0
    for eid in sorted(gwe):
        e, r = gwe[eid], names.get(eid, {})
        text = " ".join([r.get("name_zh", ""), r.get("name_en", ""), r.get("community_name", "")])
        if a.type is not None and e["effectType"] != a.type:
            continue
        if a.planets and eid not in on:
            continue
        if a.terms and not any(t == str(eid) or (not t.isdigit() and t.lower() in text.lower()) for t in a.terms):
            continue
        n += 1
        flag = " [25480438 未核实]" if eid in RISK else ""
        print(f"{eid:>5} type {e['effectType']:>2} {e['valueTypes']} {e['values']}  {r.get('name_zh','?')} | {r.get('name_en','')}{flag}"
              + (f"  planets {on[eid]}" if eid in on else ""))
    print(f"{n} of {len(gwe)}", file=sys.stderr)


if __name__ == "__main__":
    main()
