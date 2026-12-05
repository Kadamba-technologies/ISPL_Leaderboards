"""Builds the data for ISPL Analytics from ISPL_DB_Master_Tables.xlsx, the database-style master tables.

Usage:  python build_from_master.py "../ISPL_DB_Master_Tables.xlsx" [--batting-card "../ISPL_Data_Final.xlsx"]

Every figure comes from the Matches and Ball_by_Ball tables, run through the converter the live service uses
(server/transform.py), so Seasons 1-3 and any later season are counted by the same rules. Player names are
Player_Master's display_name (ball rows are matched by player id); team codes and names are Team_Master's.

Writes, next to this script: data.json and ISPL Analytics.html (page.html with the data inlined); and for the
self-hosted version: server/history.json, server/history_meta.json and server/index.html.

How the tables are read:
  - A 50-50 over's bonus or penalty is over_adjustment_runs (on the over's last ball). Where
    adjustment_in_total_runs is 1 (Season 1) the balls' total_runs already hold it, so the team's total takes
    total_runs as they are: the runs beyond bat_runs + extra_runs are added for the team only, and the official
    bonus or penalty is what the 50-50 over shows. Elsewhere it is added to the total at the over's end.
    With these rules every innings adds up to the Matches table's score.
  - Captains come from Matches (team1_captain_id, team2_captain_id); fielders from fielder_id.
  - A batter Lineup marks did_bat who faced no ball and wasn't out gets a 0 not out innings, as on the scorecard.
  - With --batting-card, Season 1 batters' runs, balls, 4s and 6s (Overall) come from that workbook's
    "Match wise Batting Data", as the master's README says: the S1 feed put some 50-50 runs into bat_runs.
  - Powerplay = is_bowling_powerplay (overs 1-2) or is_batting_powerplay (the nominated over).
  - A super-over match with no winner_id takes the winner from the super-over balls.
"""
import collections
import datetime
import json
import re
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
SERVER = HERE / "server"
sys.path.insert(0, str(SERVER))
import transform  # noqa: E402

SRC = Path(sys.argv[1]).resolve()
CARD = Path(sys.argv[sys.argv.index("--batting-card") + 1]).resolve() if "--batting-card" in sys.argv else None
CARD_SEASONS = {1}
x = pd.read_excel(SRC, sheet_name=["Player_Master", "Team_Master", "Matches", "Lineup", "Ball_by_Ball"])
PM, TM, MA, LU, BB = (x[k] for k in ("Player_Master", "Team_Master", "Matches", "Lineup", "Ball_by_Ball"))


def v(a):
    """A cell as plain Python: blanks become None, numpy numbers become int / float."""
    if a is None or (isinstance(a, float) and a != a):
        return None
    return a.item() if hasattr(a, "item") else a


def txt(a):
    a = v(a)
    return "" if a is None else re.sub(r"\s+", " ", str(a)).strip()


def num(a):
    a = v(a)
    return 0 if a is None else int(a)


# ---------- teams: Team_Master's codes, in the page's usual order and colours ----------
COLOURS = {"Majhi Mumbai": "#1d6fd1", "Tigers of Kolkata": "#8a3ffc", "Srinagar Ke Veer": "#e08a1e", "Chennai Singams": "#e0b400",
           "Falcon Risers Hyderabad": "#d6336c", "Bangalore Strikers": "#2b9348", "Ahmedabad Lions": "#0e9f9a", "Delhi Superheros": "#a0522d"}
team_rows = [(txt(r.team_id), txt(r.team_name), txt(r.alternate_names)) for r in TM.itertuples(index=False)]
order = list(COLOURS)
team_rows.sort(key=lambda t: (order.index(t[1]) if t[1] in order else len(order), t[1]))
teams = [[code, name, COLOURS.get(name, transform.SPARE_COLOURS[i % len(transform.SPARE_COLOURS)])] for i, (code, name, _) in enumerate(team_rows)]
team_alias = {}
for code, name, alt in team_rows:
    for a in [name, code] + [s.strip() for s in alt.split(",") if s.strip()]:
        team_alias[a] = name

# ---------- players: Player_Master's display names; ball rows are matched by id ----------
pname = {num(r.player_id): txt(r.display_name) for r in PM.itertuples(index=False)}
assert len(set(pname.values())) == len(pname), "Player_Master display_name must be unique"
# each player's team per season from teams_by_season ("S1: MM; S2: BS"): it seeds the team rosters that
# fielder and substitute names are matched against; the balls then set the teams players actually played for
SEASONS = sorted({num(r.season) for r in MA.itertuples(index=False)})
code_ix = {t[0]: i for i, t in enumerate(teams)}
players = []
for r in PM.itertuples(index=False):
    ts = [-1] * len(SEASONS)
    for part in txt(r.teams_by_season).split(";"):
        m = re.match(r"\s*S(\d+)\s*:\s*(\w+)", part)
        if m and int(m.group(1)) in SEASONS and m.group(2) in code_ix:
            ts[SEASONS.index(int(m.group(1)))] = code_ix[m.group(2)]
    players.append({"n": txt(r.display_name), "ts": ts})
spell = collections.defaultdict(set)  # another spelling -> the players it names
for r in PM.itertuples(index=False):
    for a in [txt(r.player_name)] + [s.strip() for s in txt(r.other_names).split(",") if s.strip()]:
        if a and a != txt(r.display_name):
            spell[a].add(txt(r.display_name))
alias = {a: next(iter(ns)) for a, ns in spell.items() if len(ns) == 1 and a not in set(pname.values())}
clash = {a: sorted(ns) for a, ns in spell.items() if len(ns) > 1}
meta = {"alias": alias, "feed_id": {str(k): n for k, n in pname.items()}, "feed_name": {}, "team_alias": team_alias}

# ---------- matches ----------
def match_id(r):
    s = num(r.season)
    return f"S{s} " + re.sub(rf"^S{s}\s+", "", txt(r.match_no))


MID = {txt(r.match_key): match_id(r) for r in MA.itertuples(index=False)}
so_balls = BB[BB.is_super_over == 1]
super_over = {}
for mk, g in so_balls.groupby("match_key", sort=False):
    inns = [(txt(t), int(gg.total_runs.sum()), int(gg.is_wicket.sum())) for (i, t), gg in g.groupby(["innings", "batting_team"], sort=True)]
    super_over[txt(mk)] = inns
matches, derived_winner = [], []
for r in MA.itertuples(index=False):
    mk = txt(r.match_key)
    winner = txt(r.winner_name)
    so = super_over.get(mk)
    if not winner and so and len(so) == 2 and so[0][1] != so[1][1]:
        winner = max(so, key=lambda t: t[1])[0]
        derived_winner.append((mk, winner))
    pom = pname.get(num(r.man_of_the_match_id)) if v(r.man_of_the_match_id) is not None else txt(r.man_of_the_match)
    cap = lambda c: pname.get(num(c), "") if v(c) is not None else ""
    matches.append({"captain_1": cap(r.team1_captain_id), "captain_2": cap(r.team2_captain_id),
                    "match_id": MID[mk], "season": num(r.season), "date": txt(r.match_date)[:10], "stage": txt(r.stage) or "League",
                    "team_1": txt(r.team1_name), "team_2": txt(r.team2_name), "winner": winner, "status": "completed",
                    "result": txt(r.result), "super_over": ", ".join(f"{t} {ru}/{w}" for t, ru, w in so) if so else None,
                    "player_of_match": pom, "venue": txt(r.venue)})

# ---------- balls ----------
balls = []
for b in BB.itertuples(index=False):
    balls.append({
        "match_id": MID[txt(b.match_key)], "innings": num(b.innings), "seq": num(b.seq_no), "over": num(b.over_no),
        "batting_team": txt(b.batting_team), "bowling_team": txt(b.bowling_team),
        "striker": txt(b.striker_name), "striker_id": num(b.striker_id), "non_striker": txt(b.non_striker_name),
        "non_striker_id": num(b.non_striker_id), "bowler": txt(b.bowler_name), "bowler_id": num(b.bowler_id),
        "extra_type": txt(b.extra_type), "bat_runs": num(b.bat_runs), "extra_runs": num(b.extra_runs), "is_legal": num(b.is_legal),
        "is_four": num(b.is_four), "is_six": num(b.is_six), "is_street": num(b.is_street_run), "is_wicket": num(b.is_wicket),
        "dismissal_type": txt(b.dismissal_type), "player_out": txt(b.player_out),
        "fielder": pname.get(num(b.fielder_id)) if v(b.fielder_id) is not None and num(b.fielder_id) in pname else txt(b.fielder),
        "powerplay": num(b.is_bowling_powerplay) or num(b.is_batting_powerplay), "tape_ball": num(b.is_tape_ball_over),
        "fifty_over": num(b.is_fifty_fifty_over), "is_super_over": num(b.is_super_over)})

# ---------- 50-50 overs and other team-only runs ----------
reg = BB[BB.is_super_over == 0].copy()
reg["beyond"] = reg.total_runs.fillna(0) - reg.bat_runs.fillna(0) - reg.extra_runs.fillna(0)
ov = reg.groupby(["match_key", "innings", "over_no"]).agg(ff=("is_fifty_fifty_over", "max"), adj=("over_adjustment_runs", "sum"),
                                                          inside=("adjustment_in_total_runs", "max"), beyond=("beyond", "sum")).reset_index()
fifty = []
for r in ov.itertuples(index=False):
    adj = int(r.adj or 0)
    team_adj = int(r.beyond) if r.inside else adj + int(r.beyond)
    if r.ff or adj or team_adj:
        fifty.append({"match_id": MID[txt(r.match_key)], "innings": int(r.innings), "over": int(r.over_no), "won": adj > 0,
                      "adj": adj, "team_adj": team_adj, "fifty_over": bool(r.ff)})

# ---------- build ----------
cur = json.loads((HERE / "data.json").read_text(encoding="utf-8")) if (HERE / "data.json").exists() else {}
TABLES = {"bat": ["p", "t", "m", "f", "ru", "bf", "f4", "s6", "st", "db", "out", "b50"],
          "bowl": ["p", "t", "m", "f", "bb", "rc", "wk", "md", "wd", "nb", "db", "sc", "stc"],
          "team": ["t", "m", "f", "ru", "wk", "bf", "f4", "s6", "st", "db", "wd", "nb", "md", "b50"],
          "pairs": ["b", "w", "m", "balls", "runs", "out", "dot", "f4", "s6", "st"], "fld": ["p", "t", "m", "f", "ct", "ro", "st"],
          "part": ["m", "t", "w", "a", "b", "ru", "bf", "out", "fow"], "bov": ["p", "t", "m", "o", "ru", "bf", "f4", "s6", "st", "db", "out"],
          "wov": ["p", "t", "m", "o", "bb", "rc", "wk", "md", "wd", "nb", "db", "sc", "stc"], "fov": ["p", "t", "m", "o", "ct", "ro", "st"],
          "ovf": ["m", "t", "o", "f"], "fifty": ["m", "t", "o", "ru", "adj", "won", "w"], "hat": ["m", "t", "p", "n", "bl", "out"]}
skeleton = {"built": datetime.date.today().isoformat(), "source": SRC.name, "teams": teams, "seasons": [],
            "filters": ["Overall", "Powerplay", "Tape ball", "Double trouble", "As captain"], "players": players, "matches": [],
            **{k: {"cols": c, "rows": []} for k, c in TABLES.items()}, "notes": {}}
data = transform.merge(skeleton, meta, {"matches": matches, "balls": balls, "fifty": fifty}, use_feed_ids=True)
report = data.pop("live")

# batters who came in but faced no ball and weren't out: Lineup has them (did_bat), the balls don't
pix = {p["n"]: i for i, p in enumerate(data["players"])}
tix = {t[1]: i for i, t in enumerate(data["teams"])}
mix = {m["id"]: i for i, m in enumerate(data["matches"])}
bat_cols = data["bat"]["cols"]
have = {tuple(r[:3]) for r in data["bat"]["rows"] if r[3] == 0}
no_ball = []
for r in LU.itertuples(index=False):
    if num(r.did_bat):
        k = (pix[pname[num(r.player_id)]], tix[team_alias[txt(r.team_name)]], mix[MID[txt(r.match_key)]])
        if k not in have:
            have.add(k)
            data["bat"]["rows"].append([dict(zip(("p", "t", "m"), k)).get(c, 0) for c in bat_cols])
            no_ball.append(f"{MID[txt(r.match_key)]} {pname[num(r.player_id)]}")
data["bat"]["rows"].sort(key=lambda r: r[:4])

# Season 1 batters from the scorecard (--batting-card): runs, balls, 4s and 6s of the Overall rows
card_changed, card_missing, card_id_fixed = [], [], []
if CARD:
    C = pd.read_excel(CARD, sheet_name="Match wise Batting Data", header=1)
    bix = {tuple(r[:4]): r for r in data["bat"]["rows"]}
    ci = {c: bat_cols.index(c) for c in ("ru", "bf", "f4", "s6")}
    # the batter is the one Lineup has at that batting order (the card's Player ID has slips)
    mkey = {(num(r.season), txt(r.match_no)): txt(r.match_key) for r in MA.itertuples(index=False)}
    at = {(txt(r.match_key), team_alias[txt(r.team_name)], num(r.batting_order)): num(r.player_id)
          for r in LU.itertuples(index=False) if num(r.did_bat)}
    for r in C.to_dict("records"):
        sn = num(r["Season"])
        if sn not in CARD_SEASONS:
            continue
        mid, team = f"S{sn} {txt(r['Match no'])}", team_alias[txt(r["Batting Team"])]
        pid = at.get((mkey[(sn, txt(r["Match no"]))], team, num(r["Batting Order"])))
        if pid is None:
            card_missing.append(f"{mid} {txt(r['Batter'])} (batting order {num(r['Batting Order'])} not in Lineup)")
            continue
        if pid != num(r["Player ID"]):
            card_id_fixed.append(f"{mid} {txt(r['Batter'])}: card id {num(r['Player ID'])}, Lineup id {pid}")
        who = pname[pid]
        row = bix.get((pix[who], tix[team], mix[mid], 0))
        if row is None:
            card_missing.append(f"{mid} {who}")
            continue
        new = {"ru": num(r["Runs"]), "bf": num(r["Balls"]), "f4": num(r["4s"]), "s6": num(r["6s"])}
        if any(row[ci[c]] != n for c, n in new.items()):
            card_changed.append(f"{mid} {who} {row[ci['ru']]}({row[ci['bf']]}) -> {new['ru']}({new['bf']})")
            for c, n in new.items():
                row[ci[c]] = n
data["notes"] = {"matches": len(data["matches"])}

# every innings must add up to the Matches table's score
bad = []
for r, m in zip(sorted(MA.itertuples(index=False), key=lambda r: MID[txt(r.match_key)]), sorted(data["matches"], key=lambda m: m["id"])):
    want = (txt(r.team1_name), num(r.team1_runs), num(r.team1_wickets), txt(r.team2_name), num(r.team2_runs), num(r.team2_wickets))
    got = (data["teams"][m["a"]][1], m["ra"], m["wa"], data["teams"][m["b"]][1], m["rb"], m["wb"])
    if want != got:
        bad.append((m["id"], want, got))

# ---------- write ----------
js = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
(HERE / "data.json").write_text(js, encoding="utf-8")
head = ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"></head><body>\n')
page = (HERE / "page.html").read_text(encoding="utf-8")
assert "<!--DATA-->" in page
inline = '<script id="ispl-data" type="application/json">' + js.replace("</", "<\\/") + "</script>"
(HERE / "ISPL Analytics.html").write_text(head + page.replace("<!--DATA-->", inline) + "\n</body></html>\n", encoding="utf-8")
if SERVER.is_dir():
    (SERVER / "history.json").write_text(js, encoding="utf-8")
    (SERVER / "history_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=0), encoding="utf-8")
    (SERVER / "index.html").write_text(head + page + "\n</body></html>\n", encoding="utf-8")

used = {r[0] for k in ("bat", "bowl", "fld") for r in data[k]["rows"]}
print(f"data.json: {len(js) // 1024} KB · {len(data['matches'])} matches · {report['balls']} balls · seasons {data['seasons']}")
print(f"players {len(data['players'])} ({len(used)} with figures) · teams {[t[0] for t in data['teams']]}")
print(f"rows: " + " · ".join(f"{k} {len(data[k]['rows'])}" for k in TABLES))
print(f"50-50 overs {sum(1 for f in fifty if f['fifty_over'])} (won {sum(1 for f in fifty if f['fifty_over'] and f['won'])}, "
      f"lost {sum(1 for f in fifty if f['fifty_over'] and not f['won'])}, of them with no penalty {sum(1 for f in fifty if f['fifty_over'] and not f['won'] and f['adj'] == 0)}) · "
      f"team-only runs outside 50-50 overs {[(f['match_id'], f['innings'], f['over'], f['team_adj']) for f in fifty if not f['fifty_over']]}")
print(f"captains: {sum(1 for m in data['matches'] if m['ca'] >= 0)} + {sum(1 for m in data['matches'] if m['cb'] >= 0)} of {len(data['matches'])} matches each side")
print(f"names not in Player_Master: {report['new_players'] or 'none'} · new teams: {report['new_teams'] or 'none'}")
print(f"spellings naming two players (left to the team-roster match): {clash or 'none'}")
print(f"0 not out innings added from Lineup (did_bat, no ball faced): {len(no_ball)}")
if CARD:
    print(f"S1 batters from the scorecard: {len(card_changed)} innings changed · not found in the build: {card_missing or 'none'}"
          f" · card Player IDs that disagree with Lineup: {card_id_fixed or 'none'}")
print(f"winners taken from the super over: {derived_winner or 'none'}")
print(f"innings that don't match the Matches table: {bad or 'none'}")
