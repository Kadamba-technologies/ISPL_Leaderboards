"""Testing only: a stand-in for the ISPL scoring API that serves the matches in ISPL_DB_Master_Tables.xlsx in the
API's shapes, so the API source can be tried without the real API. Column names follow the API's tables
(Match, MatchSquad, Innings, InningsOver, Delivery); the real API's views may carry more columns.

  python -I tools/mock_api.py "../../ISPL_DB_Master_Tables.xlsx" --key test --port 8799
  then: python -I tools/check_api_source.py --season 3 --url http://127.0.0.1:8799/api --key test

A pretend Season 4 (Season 3 relabelled) with one match played out ball by ball, for the service and the page:
  python -I tools/mock_api.py "../../ISPL_DB_Master_Tables.xlsx" --season 3 --as-season 4 --live S4-M05 --balls 6 --every 3
  ISPL_SOURCE=api ISPL_API_URL=http://127.0.0.1:8799/api ISPL_API_KEY=test python service.py

Season 1 is approximate: its feed put some 50-50 runs into the balls, which the API's tables don't do.
"""
import argparse
import json
import re
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument("master")
ap.add_argument("--key", default="test")
ap.add_argument("--port", type=int, default=8799)
ap.add_argument("--season", type=int, help="serve only this season")
ap.add_argument("--as-season", type=int, help="relabel it as this season (S3-M05 becomes S4-M05)")
ap.add_argument("--live", help="this match key is played out ball by ball, with no result until its last ball")
ap.add_argument("--balls", type=int, default=6, help="--live: balls revealed per step")
ap.add_argument("--every", type=float, default=3, help="--live: seconds per step")
a = ap.parse_args()
x = pd.read_excel(a.master, sheet_name=["Player_Master", "Team_Master", "Matches", "Lineup", "Ball_by_Ball"])
PM, TM, MA, LU, BB = (x[k] for k in ("Player_Master", "Team_Master", "Matches", "Lineup", "Ball_by_Ball"))
if a.season:
    MA, BB = MA[MA.season == a.season].copy(), BB[BB.season == a.season].copy()
    LU = LU[LU.match_key.isin(set(MA.match_key))].copy()
    if a.as_season:
        rk = lambda k: re.sub(rf"^S{a.season}-", f"S{a.as_season}-", k)
        MA["match_key"], BB["match_key"], LU["match_key"] = MA.match_key.map(rk), BB.match_key.map(rk), LU.match_key.map(rk)
        MA["season"] = BB["season"] = a.as_season
        MA["match_no"] = MA.match_no.map(lambda s: re.sub(rf"^S{a.season}\s+", f"S{a.as_season} ", str(s)))
START = time.time()


def v(c):
    if c is None or (isinstance(c, float) and c != c):
        return None
    return c.item() if hasattr(c, "item") else c


def i(c):
    c = v(c)
    return None if c is None else int(c)


def t(c):
    c = v(c)
    return None if c is None or str(c).strip() == "" else re.sub(r"\s+", " ", str(c)).strip()


def b(c):
    return bool(i(c) or 0)


TEAMS = [{"TeamId": t(r.team_id), "TeamName": t(r.team_name), "FirstSeasonId": i(r.first_season),
          "aliases": [s.strip() for s in (t(r.alternate_names) or "").split(",") if s.strip()]} for r in TM.itertuples(index=False)]
TNAME = {x["TeamId"]: x["TeamName"] for x in TEAMS}
PLAYER = {i(r.player_id): (t(r.player_name), t(r.display_name)) for r in PM.itertuples(index=False)}

BALLS, INNINGS, OVERS = {}, {}, {}
for (mk, inn), g in BB.groupby(["match_key", "innings"], sort=True):
    g = g.sort_values("seq_no")
    f = g.iloc[0]
    INNINGS.setdefault(mk, []).append({"MatchKey": mk, "InningsNo": int(inn), "BattingTeamId": t(f.batting_team_id),
                                       "BowlingTeamId": t(f.bowling_team_id), "IsSuperOver": b(f.is_super_over)})
    rows, score, wk = [], 0, 0
    ff_over = {int(o) for o in g[g.is_fifty_fifty_over == 1].over_no.dropna()}
    for r in g.itertuples(index=False):
        inside = b(r.adjustment_in_total_runs) and i(r.over_no) in ff_over  # Season 1: 50-50 runs inside the balls
        bat, ext, tot = i(r.bat_runs) or 0, i(r.extra_runs) or 0, i(r.total_runs) or 0
        score, wk = score + tot, wk + (i(r.is_wicket) or 0)
        rows.append({"MatchKey": mk, "InningsNo": int(inn), "SeqNo": i(r.seq_no), "OverNo": i(r.over_no), "BallLabel": v(r.ball_label),
                     "LegalBallNo": i(r.legal_ball_no), "IsLegal": b(r.is_legal), "IsFreeHit": b(r.is_free_hit),
                     "BowlerId": i(r.bowler_id), "StrikerId": i(r.striker_id), "NonStrikerId": i(r.non_striker_id),
                     "BatRuns": bat, "ExtraType": t(r.extra_type), "ExtraRuns": ext, "PenaltyRuns": 0 if inside else tot - bat - ext,
                     "TotalRuns": tot, "IsDot": b(r.is_dot), "IsFour": b(r.is_four), "IsSix": b(r.is_six), "IsStreetRun": b(r.is_street_run),
                     "IsWicket": b(r.is_wicket), "DismissalType": t(r.dismissal_type), "PlayerOutId": i(r.player_out_id),
                     "FielderId": i(r.fielder_id), "Commentary": t(r.commentary), "TeamScore": score, "TeamWickets": wk})
    BALLS.setdefault(mk, []).append(rows)
    for ov, og in g.groupby("over_no", sort=True):
        ff = b(og.is_fifty_fifty_over.max())
        OVERS.setdefault((mk, int(inn)), []).append({
            "MatchKey": mk, "InningsNo": int(inn), "OverNo": int(ov), "IsBowlingPowerplay": b(og.is_bowling_powerplay.max()),
            "IsBattingPowerplay": b(og.is_batting_powerplay.max()), "IsTapeBallOver": b(og.is_tape_ball_over.max()),
            "IsFiftyFiftyOver": ff, "AdjustmentRuns": int(og.over_adjustment_runs.fillna(0).sum()) if ff or og.over_adjustment_runs.fillna(0).sum() else None,
            "RawRuns": int(og.bat_runs.fillna(0).sum() + og.extra_runs.fillna(0).sum()), "LegalBalls": int(og.is_legal.fillna(0).sum())})

MATCH, LIST, SQUADS = {}, {}, {}
for r in MA.itertuples(index=False):
    mk = t(r.match_key)
    first = (INNINGS.get(mk) or [{}])[0].get("BattingTeamId")
    t1, t2 = (t(r.team1_id), t(r.team2_id)) if first in (None, t(r.team1_id)) else (t(r.team2_id), t(r.team1_id))
    m = {"MatchKey": mk, "SeasonId": i(r.season), "MatchNo": t(r.match_no), "Stage": t(r.stage), "IsKnockout": b(r.is_knockout),
         "MatchDate": f"{str(v(r.match_date))[:10]}T00:00:00.000Z", "StartTime": t(r.start_time), "VenueId": None,
         "FeedMatchId": i(r.feed_match_id), "Team1Id": t1, "Team2Id": t2, "TossWinnerId": t(r.toss_winner_id),
         "TossDecision": t(r.toss_decision), "Target": i(r.target), "WinnerId": t(r.winner_id), "ResultType": t(r.result_type),
         "WinMargin": i(r.win_margin), "ResultText": t(r.result), "ManOfMatchId": i(r.man_of_the_match_id)}
    MATCH[mk] = m
    LIST.setdefault(m["SeasonId"], []).append({**m, "Team1Name": TNAME.get(t1), "Team2Name": TNAME.get(t2), "VenueName": t(r.venue)})
    caps = {i(r.team1_captain_id), i(r.team2_captain_id)}
    seen, sq = set(), []
    for l in LU[LU.match_key == mk].sort_values(["team_id", "batting_order"]).itertuples(index=False):
        pid = i(l.player_id)
        if pid in seen:
            continue
        seen.add(pid)
        sq.append({"MatchKey": mk, "TeamId": t(l.team_id), "PlayerId": pid, "BattingOrder": i(l.batting_order),
                   "IsCaptain": pid in caps, "IsWicketKeeper": b(l.is_wk), "DidBat": b(l.did_bat), "DidBowl": b(l.did_bowl),
                   "DidField": b(l.did_field), "TookPart": b(l.took_part)})
    SQUADS[mk] = sq


def view(mk):
    """The match as stored right now: all of it, or for the --live match the balls bowled so far, no result yet,
    and no 50-50 adjustment on an over still being bowled."""
    total = sum(len(r) for r in BALLS.get(mk, []))
    shown = total if mk != a.live else min(total, a.balls * (1 + int((time.time() - START) / a.every)))
    match, inns, left = MATCH[mk], [], shown
    if shown < total:
        match = {**match, **{k: None for k in ("WinnerId", "ResultType", "WinMargin", "ResultText", "ManOfMatchId")}}
    for inn, rows in zip(INNINGS.get(mk, []), BALLS.get(mk, [])):
        if left <= 0:
            break
        cut, left = rows[:left], left - len(rows)
        overs = [o for o in OVERS.get((mk, inn["InningsNo"]), []) if o["OverNo"] <= cut[-1]["OverNo"]]
        if len(cut) < len(rows) and overs:
            overs[-1] = {**overs[-1], "AdjustmentRuns": None}
        inns.append((inn, cut, overs))
    return match, inns


def summary(mk):
    return [{"MatchKey": mk, "InningsNo": inn["InningsNo"], "Runs": sum(x["TotalRuns"] for x in rows),
             "Wickets": sum(1 for x in rows if x["IsWicket"]), "LegalBalls": sum(1 for x in rows if x["IsLegal"])}
            for inn, rows, _ in view(mk)[1]]


def squads(mk, display):
    out = []
    for s in SQUADS.get(mk, []):
        pname, dname = PLAYER.get(s["PlayerId"], (None, None))
        out.append({**s, "PlayerName": pname, **({"DisplayName": dname} if display else {})})
    return out


def full(mk):
    match, view_inns = view(mk)
    inns = [{**inn, "summary": None, "live": None, "overs": overs, "balls": rows, "batting": [], "bowling": []} for inn, rows, overs in view_inns]
    return {"match": match, "squads": squads(mk, False), "innings": inns, "reconciliation": []}


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p, q = urllib.parse.unquote(u.path), urllib.parse.parse_qs(u.query)
        if p == "/api/health":
            return self.send(200, {"ok": True, "DatabaseName": "mock"})
        if self.headers.get("X-API-Key") != a.key:
            return self.send(401, {"error": "Missing or wrong X-API-Key header"})
        if p == "/api/teams":
            return self.send(200, TEAMS)
        if p == "/api/matches":
            rows = LIST.get(int(q["seasonId"][0]), []) if "seasonId" in q else [m for s in LIST.values() for m in s]
            return self.send(200, [{**r, **view(r["MatchKey"])[0]} for r in rows])
        m = re.match(r"^/api/matches/([^/]+)(/full|/squads)?$", p)
        if m and m.group(1) in MATCH:
            mk = m.group(1)
            body = full(mk) if m.group(2) == "/full" else squads(mk, True) if m.group(2) == "/squads" else {"match": view(mk)[0], "innings": summary(mk)}
            return self.send(200, body)
        return self.send(404, {"error": "Not found"})

    def send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


print(f"mock ISPL API on http://127.0.0.1:{a.port}/api: {len(MATCH)} matches, seasons {sorted(LIST)}" + (f", {a.live} played live" if a.live else ""), flush=True)
ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()
