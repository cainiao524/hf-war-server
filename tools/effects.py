#!/usr/bin/env python3
"""Look up effect IDs in the bundled catalogue (data/effects-catalog-zh.csv + data/official/galactic-war-effects.json).

  python3 tools/effects.py 腐蚀            # name and alias search
  python3 tools/effects.py 1430 1431       # by id
  python3 tools/effects.py --type 40       # by effectType
  python3 tools/effects.py --planets       # only ids on a planet in the official base now
See verification_v2 for display-name sources. Type, hashes and values come from the official data.
"""
import argparse, csv, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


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
        text = " ".join(r.get(key, "") for key in ("name_zh", "name_en", "community_name", "aliases"))
        if a.type is not None and e["effectType"] != a.type:
            continue
        if a.planets and eid not in on:
            continue
        if a.terms and not any(t == str(eid) or (not t.isdigit() and t.lower() in text.lower()) for t in a.terms):
            continue
        n += 1
        print(f"{eid:>5} type {e['effectType']:>2} {e['valueTypes']} {e['values']}  {r.get('name_zh','?')} | {r.get('name_en','')}"
              + (f"  planets {on[eid]}" if eid in on else ""))
    print(f"{n} of {len(gwe)}", file=sys.stderr)


if __name__ == "__main__":
    main()
