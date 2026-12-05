"""Testing only: turns Season 3 matches from the Excel's ball feed into a pretend live Season 4 (replay.json),
in exactly the shape the scoring-database connector must return. The service's ReplaySource then plays it
ball by ball. Also writes replay_map.json (Season 4 test match -> the Season 3 match it copies).

  python -I tools/make_replay.py "../../ISPL_Data_Final.xlsx" [match ids, default: every Season 3 match]
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent
DASH = SERVER.parent.parent / "ispl-dashboard" / "build_dashboard_data.py"
SRC = Path(sys.argv[1]).resolve()
pick = sys.argv[2:]

code = DASH.read_text(encoding="utf-8")
sys.argv = [str(DASH), str(SRC)]
g = {"__file__": str(DASH), "__name__": "dashboard_build"}
exec(compile(code.split("# ---------- write")[0], str(DASH), "exec"), g)
main, matches, overs, tt, fifty = g["main"], g["matches"], g["overs"], g["tt"], g["fifty"]
player = g["player"]

over_info = {(o["match_id"], o["innings"], o["over"]): o for o in overs}
cap = {(r["match_id"], r["Team"]): player(r["Captain"]) for _, r in tt.iterrows()}
won = {(r["match_id"], int(r["Innings"]), int(r["Over No"])): str(r["Score after addition after over"]).strip() not in ("-", "", "nan")
       for _, r in fifty.iterrows()}
src = [m for m in matches if m["season"] == "S3" and (not pick or m["match_id"] in pick)]
src.sort(key=lambda m: m["date"])
out = {"matches": [], "balls": [], "fifty": []}
mapping = {}
for k, m in enumerate(src, 1):
    new_id = f"S4 {k}" if not m["knockout"] else f"S4 {m['stage']}"
    mapping[new_id] = m["match_id"]
    out["matches"].append({
        "match_id": new_id, "season": 4, "stage": m["stage"], "date": "2027" + m["date"][4:], "venue": m["venue"],
        "team_1": m["team_1"], "team_2": m["team_2"], "status": "completed", "winner": m["winner"], "result": m["result"],
        "super_over": m["super_over"], "captain_1": cap.get((m["match_id"], m["team_1"])), "captain_2": cap.get((m["match_id"], m["team_2"])),
        "player_of_match": m["player_of_match"]})
    for b in main[main.match_id == m["match_id"]].sort_values(["innings_no", "seq_no"]).itertuples(index=False):
        o = over_info[(b.match_id, int(b.innings_no), int(b.over_no))]
        out["balls"].append({
            "match_id": new_id, "innings": int(b.innings_no), "over": int(b.over_no), "seq": int(b.seq_no),
            "batting_team": b.batting_team, "bowling_team": b.bowling_team,
            "striker": b.striker, "striker_id": int(b.striker_id), "non_striker": b.non_striker, "non_striker_id": int(b.non_striker_id),
            "bowler": b.bowler, "bowler_id": int(b.bowler_id), "bat_runs": int(b.bat_runs),
            "extra_type": b.extra_type if isinstance(b.extra_type, str) else None, "extra_runs": int(b.extra_runs), "is_legal": bool(b.is_legal),
            "is_four": bool(b.is_four), "is_six": bool(b.is_six), "is_street": bool(b.is_street_run), "is_wicket": bool(b.is_wicket),
            "dismissal_type": b.dismissal_type if isinstance(b.dismissal_type, str) else None,
            "player_out": b.player_out if isinstance(b.player_out, str) else None, "fielder": b.fielder if isinstance(b.fielder, str) else None,
            "powerplay": bool(o["powerplay"]), "tape_ball": o["tape_ball"] != "No", "fifty_over": o["over_type"] == "50-50", "is_super_over": False})
        if o["over_type"] == "50-50" and not any(f["match_id"] == new_id and f["innings"] == int(b.innings_no) and f["over"] == int(b.over_no) for f in out["fifty"]):
            out["fifty"].append({"match_id": new_id, "innings": int(b.innings_no), "over": int(b.over_no),
                                 "won": won.get((b.match_id, int(b.innings_no), int(b.over_no)), o["adj"] > 0), "adj": int(o["adj"])})
(SERVER / "replay.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
(SERVER / "replay_map.json").write_text(json.dumps(mapping, indent=1), encoding="utf-8")
print(f"replay.json: {len(out['matches'])} matches, {len(out['balls'])} balls, {len(out['fifty'])} 50-50 overs")
