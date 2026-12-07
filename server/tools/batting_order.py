"""Rebuild server/batting_order.json: every Seasons 1-3 batter's stored batting order (dbo.MatchSquad.BattingOrder,
DidBat = 1), read from the scoring API, for the Player leaderboard's batting position filter.

    python tools/batting_order.py            (ISPL_API_URL and ISPL_API_KEY set, as for the service)

The live season's batting orders come straight from the API while the service runs; this file is only for the
seasons built from the master workbook. Re-run it if Seasons 1-3's batting orders are corrected in the database."""
import json, os, pathlib, re, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import sources  # noqa: E402

SEASONS = (1, 2, 3)
api = sources.ApiSource(seasons=list(SEASONS))
rows = []
for s in SEASONS:
    for m in api._get(f"/matches?seasonId={s}"):
        key, mno = m["MatchKey"], str(m.get("MatchNo") or "").strip()
        mid = f"S{s} " + re.sub(rf"^S{s}\s+", "", mno)
        for p in api._get(f"/matches/{key}/squads"):
            if p.get("DidBat") and p.get("BattingOrder"):
                rows.append([mid, int(p["PlayerId"]), int(p["BattingOrder"])])
out = pathlib.Path(__file__).resolve().parents[1] / "batting_order.json"
out.write_text(json.dumps({"about": "Seasons 1-3 batting orders: dbo.MatchSquad.BattingOrder of every batter (DidBat = 1), by the "
                           "leaderboard's match id and the player's id. Made with tools/batting_order.py.",
                           "cols": ["match", "player_id", "batting_order"], "rows": sorted(rows)}, separators=(",", ":")),
               encoding="utf-8")
print(f"{len(rows)} batting orders written to {out}")
