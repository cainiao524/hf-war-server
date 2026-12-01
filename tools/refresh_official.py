#!/usr/bin/env python3
"""Read the official Helldivers 2 war (read-only GETs) and save it as the war server's "official" base.

Writes data/official/{status,warinfo,galactic-war-effects,assignments,news,meta}.json.
Every file is checked first and written beside, then moved over the old one, so a failed
or partial fetch leaves the last good base in place. The running server notices the new
meta.json within one snapshot request and raises its sequence.

Endpoints (no login needed, verified 2026-12-01):
  GET {base}/WarSeason/801/Status
  GET {base}/WarSeason/801/WarInfo
  GET {base}/WarSeason/GalacticWarEffects        (315 definitions on 2026-12-01)
  GET {base}/v2/Assignment/War/801              (optional)
  GET {base}/NewsFeed/801                       (optional)
base = https://api.live.prod.thehelldiversgame.com/api

--mirror falls back to the community mirror https://api.helldivers2.dev/raw/api for
Status/WarInfo (it has no GalacticWarEffects; the existing GWE file is then kept).

Usage:
  python3 tools/refresh_official.py                 # data/ beside this tools/ folder
  python3 tools/refresh_official.py --data-dir /opt/hf-war-server/data --mirror
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

OFFICIAL = "https://api.live.prod.thehelldiversgame.com/api"
MIRROR = "https://api.helldivers2.dev/raw/api"
WAR_ID = 801
UA = "hf-war-server-refresh/1.0 (self-hosted HellForge war server; read-only)"


def utc_iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_json(url: str, timeout: float, extra: dict | None = None):
    headers = {"Accept": "application/json", "Accept-Language": "en-US", "User-Agent": UA}
    headers.update(extra or {})
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
    if not raw:
        raise ValueError(f"{url}: empty body")
    return json.loads(raw.decode("utf-8"))


def is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def check_war(info, live) -> None:
    if not isinstance(info, dict) or not isinstance(live, dict):
        raise ValueError("WarInfo/Status are not objects")
    if info.get("warId") != WAR_ID or live.get("warId") != WAR_ID:
        raise ValueError(f"not war {WAR_ID}")
    if not is_int(live.get("time")) or live["time"] <= 0:
        raise ValueError("Status has no war time")
    if not isinstance(info.get("planetInfos"), list) or not info["planetInfos"]:
        raise ValueError("WarInfo has no planetInfos")
    for name in ("planetStatus", "campaigns", "planetActiveEffects"):
        if not isinstance(live.get(name), list):
            raise ValueError(f"Status has no {name}")


def check_gwe(gwe) -> None:
    if not isinstance(gwe, list) or not gwe:
        raise ValueError("GalacticWarEffects is not a non-empty array")
    for e in gwe:
        if not isinstance(e, dict) or not is_int(e.get("id")) or not is_int(e.get("effectType")):
            raise ValueError("a GalacticWarEffects record has no integer id/effectType")


def write_atomic(path: Path, body) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    # separators keep the file small; json keeps ints as ints and floats as floats.
    tmp.write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    tmp.replace(path)


def main(argv=None) -> int:
    here = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description="Save the official war as the war server's official base (read-only).")
    ap.add_argument("--data-dir", type=Path, default=here / "data")
    ap.add_argument("--base-url", default=OFFICIAL)
    ap.add_argument("--mirror", action="store_true", help="fall back to api.helldivers2.dev for Status/WarInfo")
    ap.add_argument("--timeout", type=float, default=20.0)
    args = ap.parse_args(argv)

    out = args.data_dir / "official"
    out.mkdir(parents=True, exist_ok=True)
    base = args.base_url.rstrip("/")
    sources = {}
    fetched = time.time()

    try:
        live = get_json(f"{base}/WarSeason/{WAR_ID}/Status", args.timeout)
        info = get_json(f"{base}/WarSeason/{WAR_ID}/WarInfo", args.timeout)
        check_war(info, live)
        sources["status"] = sources["warinfo"] = base
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as error:
        if not args.mirror:
            print(f"error: official Status/WarInfo failed ({error}); nothing written. Try --mirror.", file=sys.stderr)
            return 1
        print(f"warning: official Status/WarInfo failed ({error}); using {MIRROR}", file=sys.stderr)
        hdr = {"X-Super-Client": "hf-war-server", "X-Super-Contact": "self-hosted"}
        live = get_json(f"{MIRROR}/WarSeason/{WAR_ID}/Status", args.timeout, hdr)
        info = get_json(f"{MIRROR}/WarSeason/{WAR_ID}/WarInfo", args.timeout, hdr)
        check_war(info, live)
        sources["status"] = sources["warinfo"] = MIRROR
        fetched = time.time()

    gwe = None
    try:
        gwe = get_json(f"{base}/WarSeason/GalacticWarEffects", args.timeout)
        check_gwe(gwe)
        sources["galactic-war-effects"] = base
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as error:
        print(f"warning: GalacticWarEffects failed ({error}); keeping the existing file.", file=sys.stderr)
        gwe = None

    optional = {}
    for name, path in (("assignments", f"/v2/Assignment/War/{WAR_ID}"), ("news", f"/NewsFeed/{WAR_ID}")):
        try:
            body = get_json(base + path, args.timeout)
            if isinstance(body, list):
                optional[name] = body
                sources[name] = base
        except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as error:
            print(f"warning: {name} failed ({error}); keeping the existing file.", file=sys.stderr)

    gwe_path = out / "galactic-war-effects.json"
    if gwe is None and not gwe_path.is_file():
        print("error: no GalacticWarEffects and no existing file; nothing written.", file=sys.stderr)
        return 1
    defined = {e["id"] for e in (gwe if gwe is not None else json.loads(gwe_path.read_text(encoding="utf-8")))}
    on_planets = {r.get("galacticEffectId") for r in live.get("planetActiveEffects") or [] if isinstance(r, dict)}
    undefined = sorted(i for i in on_planets if i not in defined)

    write_atomic(out / "status.json", live)
    write_atomic(out / "warinfo.json", info)
    if gwe is not None:
        write_atomic(gwe_path, gwe)
    for name, body in optional.items():
        write_atomic(out / f"{name}.json", body)
    meta = {
        "fetchedUtc": utc_iso(fetched),
        "warTime": live["time"],
        "sources": sources,
        "counts": {
            "planets": len(info["planetInfos"]),
            "planetActiveEffects": len(live["planetActiveEffects"]),
            "galacticWarEffects": len(defined),
            "assignments": len(optional.get("assignments", [])),
            "news": len(optional.get("news", [])),
        },
        "undefinedPlanetEffectIds": undefined,
        "note": "Read-only copy of the official war. Written last: the server reloads when this file changes.",
    }
    write_atomic(out / "meta.json", meta)  # last, so the server sees a complete set
    print(json.dumps(meta, ensure_ascii=False))
    if undefined:
        print(f"warning: planet effect ids without a definition: {undefined} (the server leaves them out)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
