"""Builds Seasons 1-3 for ISPL Analytics from the ISPL database, read through the scoring API.

Usage:  python build_from_api.py [--seasons 1,2,3]      (ISPL_API_URL and ISPL_API_KEY from the environment)

The finished seasons are read once, with the same reader (server/sources.py, ApiSource) and the same converter
(server/transform.py) the live service uses for the current season, so every season is counted by the same rules
and from the same database. Run it again whenever the finished seasons change in the database (a player merged,
a name or a score corrected); the service picks up the new history.json within a few seconds.

Players are the database's players: one player per PlayerId (merged players are one player), named by their
DisplayName. Two players with the same name get their team's code after it ("Ankit Yadav (MM)"). The name map
(history_meta.json) is keyed by PlayerId, so the live season joins each player's earlier seasons by id.

Teams keep the names, codes and colours the page already has (from the current history.json).

Writes, next to this script: data.json and ISPL Analytics.html (page.html with the data inlined); and for the
self-hosted version: server/history.json and server/history_meta.json (server/index.html is left as it is).
"""
import argparse
import collections
import datetime
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE / "server"
sys.path.insert(0, str(SERVER))
import sources  # noqa: E402
import transform  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--seasons", default="1,2,3")
ap.add_argument("--url", default=os.environ.get("ISPL_API_URL"))
ap.add_argument("--key", default=os.environ.get("ISPL_API_KEY"))
a = ap.parse_args()
seasons = [int(s) for s in a.seasons.split(",") if s.strip()]

old = json.loads((SERVER / "history.json").read_text(encoding="utf-8"))
old_meta = json.loads((SERVER / "history_meta.json").read_text(encoding="utf-8"))

src = sources.ApiSource(a.url, a.key, seasons=seasons, timeout=120)
live = src.fetch()
if src.errors:
    sys.exit("Could not read every match, so nothing was written:\n" + "\n".join(f"  {k}: {v}" for k, v in src.errors.items()))
unfinished = [m for m in live["matches"] if m["status"] != "completed"]
if unfinished:
    sys.exit(f"These matches have no result saved, so nothing was written: {[m['match_id'] for m in unfinished]}")

# every player id the data names, with the name the database gives it
ID_FIELDS = {"striker_id": "striker", "non_striker_id": "non_striker", "bowler_id": "bowler",
             "player_out_id": "player_out", "fielder_id": "fielder"}
name_of = {}
for b in live["balls"]:
    for k, n in ID_FIELDS.items():
        if b.get(k) not in (None, "", 0, "0") and b.get(n):
            name_of.setdefault(str(b[k]), b[n])
for m in live["matches"]:
    for k in ("captain_1", "captain_2", "player_of_match"):
        if m.get(k + "_id") not in (None, "", 0, "0") and m.get(k):
            name_of.setdefault(str(m[k + "_id"]), m[k])

TAG = "\x00id:"  # players are built under their id first, then named
skeleton = {"built": datetime.date.today().isoformat(), "source": "ISPL database (scoring API)", "teams": old["teams"],
            "seasons": [], "filters": old["filters"], "players": [], "matches": [],
            **{k: {"cols": v["cols"], "rows": []} for k, v in old.items() if isinstance(v, dict) and "rows" in v}, "notes": {}}
meta = {"feed_id": {i: TAG + i for i in name_of}, "team_alias": old_meta.get("team_alias", {})}
data = transform.merge(skeleton, meta, live, use_feed_ids=True)
report = data.pop("live")
if report["new_players"]:
    untagged = [n for n in report["new_players"] if not n.startswith(TAG)]
    if untagged:
        sys.exit(f"Players with no id in the data, so nothing was written: {untagged}")

# names: the database's DisplayName; a name two players share gets each one's latest team code
pid = {i: p["n"][len(TAG):] for i, p in enumerate(data["players"])}
latest_team = {i: next((t for t in reversed(p["ts"]) if t >= 0), -1) for i, p in enumerate(data["players"])}
by_name = collections.defaultdict(list)
for i, k in pid.items():
    by_name[name_of[k]].append(i)
final = {}
for n, idx in by_name.items():
    for i in idx:
        final[i] = n if len(idx) == 1 else f"{n} ({data['teams'][latest_team[i]][0] if latest_team[i] >= 0 else pid[i]})"
clash = [n for n, c in collections.Counter(final.values()).items() if c > 1]
for i in list(final):
    if final[i] in clash:
        final[i] = f"{name_of[pid[i]]} ({pid[i]})"
for i, p in enumerate(data["players"]):
    p["n"] = final[i]

# Player of the match is kept as a name: give it the final name of that player's id
pom_id = {m["match_id"]: str(m["player_of_match_id"]) for m in live["matches"] if m.get("player_of_match_id")}
by_id = {k: final[i] for i, k in pid.items()}
for m in data["matches"]:
    if m["id"] in pom_id and pom_id[m["id"]] in by_id:
        m["pom"] = by_id[pom_id[m["id"]]]
data["notes"] = {"matches": len(data["matches"])}
out_meta = {"alias": {}, "feed_id": {k: final[i] for i, k in pid.items()}, "feed_name": {}, "team_alias": meta["team_alias"]}

# ---------- write ----------
js = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
(HERE / "data.json").write_text(js, encoding="utf-8")
head = ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"></head><body>\n')
page = (HERE / "page.html").read_text(encoding="utf-8")
assert "<!--DATA-->" in page
inline = '<script id="ispl-data" type="application/json">' + js.replace("</", "<\\/") + "</script>"
(HERE / "ISPL Analytics.html").write_text(head + page.replace("<!--DATA-->", inline) + "\n</body></html>\n", encoding="utf-8")
(SERVER / "history_meta.json").write_text(json.dumps(out_meta, ensure_ascii=False, indent=0), encoding="utf-8")
(SERVER / "history.json").write_text(js, encoding="utf-8")  # last: the service reloads when this file changes

used = {r[0] for k in ("bat", "bowl", "fld") for r in data[k]["rows"]}
print(f"history.json: {len(js) // 1024} KB · {len(data['matches'])} matches · {report['balls']} balls · seasons {data['seasons']} · {src.calls} API calls")
print(f"players {len(data['players'])} ({len(used)} with figures) · teams {[t[0] for t in data['teams']]} · new teams: {report['new_teams'] or 'none'}")
print("rows: " + " · ".join(f"{k} {len(data[k]['rows'])}" for k in data if isinstance(data[k], dict) and "rows" in data[k]))
print(f"names two players share (team code added): {sorted(n for n, i in by_name.items() if len(i) > 1) or 'none'}")
