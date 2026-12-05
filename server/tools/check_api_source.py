"""Checks the API source against the Excel build: reads a season the history already holds (Season 3, say)
through ApiSource, runs it through the live converter, and compares every row with the history's rows for that
season. Everything should match; a difference means the API's data or the source's reading of it differs.

  python -I tools/check_api_source.py --season 3                  (ISPL_API_URL and ISPL_API_KEY from the environment)
  python -I tools/check_api_source.py --season 3 --url http://127.0.0.1:8799/api --key test      (tools/mock_api.py)
"""
import argparse
import collections
import json
import os
import sys
import time
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVER))
import sources  # noqa: E402
import transform  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--season", type=int, default=3)
ap.add_argument("--url", default=os.environ.get("ISPL_API_URL"))
ap.add_argument("--key", default=os.environ.get("ISPL_API_KEY"))
ap.add_argument("--show", type=int, default=3, help="examples to show per difference")
a = ap.parse_args()

src = sources.ApiSource(a.url, a.key, seasons=[a.season])
t0 = time.time()
live = src.fetch()
first, secs = src.calls, time.time() - t0
again = src.fetch()
print(f"API {src.url}: season {a.season}: {len(live['matches'])} matches, {len(live['balls'])} balls, {len(live['fifty'])} 50-50 / penalty overs")
print(f"calls: first read {first} ({secs:.1f} s); a second refresh straight after {src.calls - first}, same data: {again == live}")
if src.errors:
    print("errors:", json.dumps(src.errors, indent=1))

load = lambda n: json.load(open(SERVER / n, encoding="utf-8"))
hist, meta = load("history.json"), load("history_meta.json")
label = f"Season {a.season}"
if label not in hist["seasons"]:
    sys.exit(f"The history has no {label} to compare with; it has {hist['seasons']}")
si = hist["seasons"].index(label)
# the history with every season taken out: the API's season is then added as new, by the same converter
skel = {k: ({"cols": v["cols"], "rows": []} if isinstance(v, dict) and "rows" in v else v) for k, v in hist.items()}
skel.update(seasons=[], matches=[], players=[{"n": p["n"], "ts": []} for p in hist["players"]])
d = transform.merge(skel, meta, live, use_feed_ids=True)
print(f"new players: {d['live']['new_players'] or 'none'} | new teams: {d['live']['new_teams'] or 'none'} | still live: {d['live']['live_matches'] or 'none'}")

PL = {"bat": "p", "bowl": "p", "fld": "p", "pairs": "bw", "part": "ab", "bov": "p", "wov": "p", "fov": "p", "fifty": "w", "hat": "p"}


def named(data, key, keep):
    cols = data[key]["cols"]
    out = collections.Counter()
    for r in data[key]["rows"]:
        r = dict(zip(cols, r))
        if not keep(r["m"]):
            continue
        r["m"] = data["matches"][r["m"]]["id"]
        if "t" in r:
            r["t"] = data["teams"][r["t"]][1] if r["t"] >= 0 else "-"
        for c in PL.get(key, ""):
            r[c] = data["players"][r[c]]["n"] if r[c] >= 0 else "-"
        if key == "hat":
            r["out"] = tuple(data["players"][p]["n"] for p in r["out"])
        out[tuple((c, r[c]) for c in cols)] += 1
    return out


hm = {i for i, m in enumerate(hist["matches"]) if m["s"] == si}
bad = 0
for key in ("bat", "bowl", "team", "fld", "pairs", "part", "bov", "wov", "fov", "ovf", "fifty", "hat"):
    old, new = named(hist, key, lambda m: m in hm), named(d, key, lambda m: True)
    only_old, only_new = old - new, new - old
    bad += bool(only_old or only_new)
    print(f"{key:6} {'MATCH' if not (only_old or only_new) else 'differs':8} rows {sum(old.values())} v {sum(new.values())}"
          + (f" | only in history {sum(only_old.values())}, only from the API {sum(only_new.values())}" if only_old or only_new else ""))
    for r in list(only_old)[:a.show]:
        print("    history:", dict(r))
    for r in list(only_new)[:a.show]:
        print("    API:    ", dict(r))

TEAM, PLAYER = ("a", "b", "w", "pt"), ("ca", "cb", "pp")
show = lambda data, m, k: (data["teams"][m[k]][1] if m[k] >= 0 else "-") if k in TEAM else (data["players"][m[k]]["n"] if m[k] >= 0 else "-") if k in PLAYER else m[k]
newm = {m["id"]: m for m in d["matches"]}
diff = []
for m in (hist["matches"][i] for i in sorted(hm)):
    n = newm.get(m["id"])
    if n is None:
        diff.append((m["id"], "missing from the API"))
        continue
    ks = [k for k in m if k not in ("s", "live") and show(hist, m, k) != show(d, n, k)]
    if ks:
        diff.append((m["id"], {k: (show(hist, m, k), show(d, n, k)) for k in ks}))
extra = sorted(set(newm) - {hist["matches"][i]["id"] for i in hm})
bad += bool(diff or extra)
print(f"matches {'MATCH' if not (diff or extra) else 'differs':8} {len(hm) - len(diff)}/{len(hm)} identical" + (f" | only from the API: {extra}" if extra else ""))
for x in diff[:a.show * 3]:
    print("   ", x)
print("ALL MATCH" if not bad else "DIFFERENCES FOUND")
