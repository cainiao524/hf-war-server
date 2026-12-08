#!/usr/bin/env python3
"""Build the admin name catalogue from game build 25480438's extracted strings.

Run with the directory containing strings-cn.json, strings-tc.json and strings-us.json.
The input string dumps are external to this repository.
"""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LANGS = {"zh-CN": "cn", "zh-TW": "tc", "en": "us"}
TERM_HASHES = {
    "superEarth": 777106965, "terminids": 1152525653, "automatons": 1045534823,
    "illuminate": 815856735, "galacticWar": 1012438182, "sector": 3820768900,
    "majorOrder": 3517530400, "personalOrder": 1400878407, "liberation": 2311243214,
    "defense": 3589166843, "settlement": 904306987, "town": 4129291016,
    "city": 2852239993, "megaCity": 3910555043, "dss": 2353206665,
    "void": 1608266009, "planet": 2621267569, "mission": 225116831,
    "operation": 828430095,
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("strings", type=Path)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    data = args.data_dir
    strings = {lang: read(args.strings / f"strings-{suffix}.json") for lang, suffix in LANGS.items()}
    by_english = defaultdict(list)
    for key, text in strings["en"].items():
        by_english[text.strip().casefold()].append(key)

    def entry(key):
        key = str(key)
        names = {lang: loc.get(key, "").strip() for lang, loc in strings.items()}
        if not all(names.values()):
            return None
        return {"hash": int(key), **names}

    def exact(english):
        candidates = [row for key in by_english[english.strip().casefold()] if (row := entry(key))]
        if len({(row["zh-CN"], row["zh-TW"]) for row in candidates}) == 1:
            return candidates[0]
        return None

    def matched(items):
        return {str(key): row for key, name in items if name and (row := exact(name))}

    planets = read(data / "planet-names.json")["planets"]
    regions = read(data / "planet-region-names.json")["names"]
    terrains = read(data / "terrains.json")["hidden"]
    with (data / "effects-catalog-zh.csv").open(encoding="utf-8-sig", newline="") as fh:
        effects = list(csv.DictReader(fh))
    terms = {key: entry(value) for key, value in TERM_HASHES.items()}
    if not all(terms.values()):
        raise ValueError("Missing game terminology. Check the game build and language dumps.")
    # Many planets share a generic planetNameId32 in WarInfo, so match their
    # individual English names. A name that maps to multiple translations is skipped.
    groups = {
        "terms": terms,
        "planets": matched((p["index"], p["en"]) for p in planets),
        "sectors": matched((s, s + " Sector") for s in sorted({p["sector"] for p in planets if p.get("sector")})),
        "regions": matched((key, r.get("en")) for key, r in regions.items()),
        "terrains": matched((t["settingsHash"], t.get("name")) for t in terrains),
        # The Void's title is from the game. The BGM suffix is an editor label
        # based on the reported effect.
        "effectLabels": {
            "1408": {"zh-TW": terms["void"]["zh-TW"] + "（特殊 BGM）"},
            "1426": {"zh-CN": "飞鹰掠过", "zh-TW": "飛鷹掠空秀", "en": "EAGLE FLY BY"},
            "1427": {"zh-CN": "轨道彩纸秀", "zh-TW": "軌道彩紙秀", "en": "ORBITAL CONFETTI"},
            "1428": {"zh-CN": "轨道炮攻击", "zh-TW": "軌道電磁炮攻擊", "en": "ORBITAL RAILCANNON STRIKE"},
        },
        "effects": {},
    }
    for effect in effects:
        title = entry(effect["nameHash"])
        if not title:
            # Earlier catalogue work supplied matched F11 names as aliases.
            # Require both Chinese texts to agree with the same English key.
            labels = set((effect.get("aliases") or "").split(" | "))
            labels.update((effect["name_zh"], effect["name_en"]))
            for label in sorted(labels):
                candidate = exact(label)
                if candidate and {candidate["zh-CN"], candidate["zh-TW"]} <= labels:
                    title = candidate
                    break
        if title:
            groups["effects"][effect["id"]] = title
    # Keep one line per record to make changes to individual names easy to review.
    lines = ['{', '  "gameBuild": "25480438",']
    for group, rows in groups.items():
        lines.append(f"  {json.dumps(group)}: {{")
        lines.extend(
            f"    {json.dumps(key, ensure_ascii=False)}: {json.dumps(row, ensure_ascii=False)}"
            + ("," if i < len(rows) else "")
            for i, (key, row) in enumerate(rows.items(), 1)
        )
        lines.append("  }," if group != "effects" else "  }")
    lines.append("}")
    (data / "game-names.json").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(", ".join(f"{key}: {len(value)}" for key, value in groups.items()))


if __name__ == "__main__":
    main()
