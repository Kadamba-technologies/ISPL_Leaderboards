"""Builds the data for the ISPL Analytics portal from ISPL_Data_Final.xlsx.

Usage:  python build_analytics_data.py "../ISPL_Data_Final.xlsx"

Writes, next to this script:
  data.json             what page.html loads (the published artifact serves the two together)
  ISPL Analytics.html   page.html with data.json inlined, so it opens straight from disk

The cleaning rules (seasons, match ids, player aliases, 50-50 adjustments, tape-ball detection,
powerplays, team names) are not repeated here: this script runs
../ispl-dashboard/build_dashboard_data.py up to its write step and builds on its tables, so the
dashboard and this portal always agree.

data.json holds innings-level rows; the page adds them up for any filter and seasons.
  bat    one row per player, match and filter: runs, balls, 4s, 6s, street runs, dot balls, out
  bowl   one row per player, match and filter: balls, runs, wickets, maidens, wides, no balls,
         dot balls, 6s conceded, street runs conceded
  team   one row per team batting innings and filter; wd / nb / md are what the other side bowled
  pairs  one row per batter, bowler and match from the ball feed (player head to head)

Sources by filter (0-3; "As captain" is worked out on the page from Overall rows and captains):
  0 Overall          official scorecards (Match wise Batting / Bowling Data, Team Total Match wise
                     data); dot balls, 6s and street runs conceded come from the ball feed
  1 Powerplay        ball feed, overs in the Powerplay tab (overs 1-2 and the nominated over)
  2 Tape ball        ball feed, overs in the tape-ball tab (Detection High / Medium = inferred; since
                     the 26 Nov 2026 workbook every season's are "Recorded")
  3 Double trouble   ball feed, the 50-50 over (team runs include its bonus or penalty)
Super overs are left out everywhere except the match result.
"""
import sys, json, collections, datetime, difflib, re
import pandas as pd
from pathlib import Path

HERE = Path(__file__).resolve().parent
DASH = HERE.parent / "ispl-dashboard" / "build_dashboard_data.py"
SRC = Path(sys.argv[1]).resolve()

code = DASH.read_text(encoding="utf-8")
MARK = "# ---------- write"
assert MARK in code, "build_dashboard_data.py changed: its write section marker is missing"
sys.argv = [str(DASH), str(SRC)]
g = {"__file__": str(DASH), "__name__": "dashboard_build"}
exec(compile(code.split(MARK)[0], str(DASH), "exec"), g)
main, tt = g["main"], g["tt"]
matches, team_innings, batting, bowling, overs = g["matches"], g["team_innings"], g["batting"], g["bowling"], g["overs"]
player, majority, aliases_of = g["player"], g["majority"], g["aliases_of"]

# Seasons come from the workbook itself ("S4 …" match numbers or a Season column of 4 add Season 4).
SEASONS = sorted({m["season"] for m in matches}, key=lambda s: int(s[1:]))
SI = {s: i for i, s in enumerate(SEASONS)}
# Known teams keep their code, colour and place; a team the workbook adds later gets a code and colour
# of its own (listed when the build runs, so they can be set here properly).
KNOWN_TEAMS = [("MUM", "Majhi Mumbai", "#1d6fd1"), ("KOL", "Tigers of Kolkata", "#8a3ffc"), ("SRI", "Srinagar Ke Veer", "#e08a1e"),
               ("CHE", "Chennai Singams", "#e0b400"), ("HYD", "Falcon Risers Hyderabad", "#d6336c"), ("BLR", "Bangalore Strikers", "#2b9348"),
               ("AHM", "Ahmedabad Lions", "#0e9f9a"), ("DEL", "Delhi Superheros", "#a0522d")]
SPARE_COLOURS = ["#5b5bd6", "#c2410c", "#0f766e", "#be185d", "#4d7c0f", "#475569", "#b45309", "#7c3aed"]


CITIES = {"mumbai", "kolkata", "srinagar", "chennai", "hyderabad", "bangalore", "bengaluru", "ahmedabad", "delhi", "lucknow",
          "pune", "jaipur", "kochi", "goa", "indore", "surat", "thane", "nagpur", "patna", "guwahati", "bhopal", "chandigarh",
          "ranchi", "kanpur", "varanasi", "vizag", "visakhapatnam", "punjab", "gujarat", "rajasthan", "kerala", "assam", "bihar",
          "odisha", "haryana", "noida", "gurugram", "mysore", "madurai", "coimbatore", "agra", "amritsar", "ludhiana", "jammu",
          "kashmir", "dehradun", "raipur", "bhubaneswar", "mangalore", "vadodara", "rajkot", "nashik", "aurangabad", "kolhapur"}


def team_code(name, taken):
    """ISPL codes name the city (MUM, KOL, HYD): the city's first three letters, else other letters if taken."""
    words = [w for w in re.split(r"\W+", name) if w]
    city = next((w for w in words if w.lower() in CITIES), None)
    for c in ((city or words[0])[:3].upper(), words[0][:3].upper(), words[-1][:3].upper(), "".join(w[0] for w in words).upper()[:3]):
        if len(c) >= 2 and c not in taken:
            return c
    i = 2
    while f"{words[0][:2].upper()}{i}" in taken:
        i += 1
    return f"{words[0][:2].upper()}{i}"


TEAMS = list(KNOWN_TEAMS)
seen_teams = {m["team_1"] for m in matches} | {m["team_2"] for m in matches} | set(main["batting_team"])
new_teams = sorted(seen_teams - {n for _, n, _ in KNOWN_TEAMS})
for n in new_teams:
    TEAMS.append((team_code(n, {c for c, _, _ in TEAMS}), n, SPARE_COLOURS[(len(TEAMS) - len(KNOWN_TEAMS)) % len(SPARE_COLOURS)]))
TI = {name: i for i, (_, name, _) in enumerate(TEAMS)}
FILTERS = ["Overall", "Powerplay", "Tape ball", "Double trouble", "As captain"]

# ---------- captains (Team Total "Captain", per match and team) ----------------------------
captain = {(r["match_id"], r["Team"]): player(r["Captain"]) for _, r in tt.iterrows()}
on_card = collections.defaultdict(set)
for r in batting + bowling:
    on_card[(r["match_id"], r["team"])].add(r["player"])
cap_fixed = []
for key, cap in captain.items():  # a captain spelled differently from the scorecard ("Prajot" / "Prajyot Ambhire")
    if cap not in on_card[key]:
        close = difflib.get_close_matches(cap, sorted(on_card[key]), n=1, cutoff=0.85)
        if close:
            cap_fixed.append((key[0], cap, close[0]))
            captain[key] = close[0]
scored = {r["player"] for r in batting + bowling}
cap_missing = sorted({c for c in captain.values() if c not in scored})


raw_card = collections.defaultdict(dict)  # (match, team) -> {spelling on the scorecard: merged name}
for df, team_col, name_col in ((g["bat"], "Batting Team", "Batter"), (g["bowl"], "Bowling Team", "Bowler")):
    for mid_, tm_, nm_ in zip(df["match_id"], df[team_col], df[name_col]):
        raw_card[(mid_, tm_)][re.sub(r"\s+", " ", str(nm_)).strip()] = player(nm_)


def new_diag():
    return {k: collections.Counter() for k in ("feed id", "sub", "fuzzy", "off_card", "unmatched")}


_feed_canon = {}


def feed_canon():
    """Every name the ball feed uses for a batter or bowler, mapped through its player id to the scorecard name."""
    if not _feed_canon:
        for col, idc in (("striker", "striker_id"), ("bowler", "bowler_id"), ("non_striker", "non_striker_id")):
            for nm, i in zip(main[col], main[idc]):
                _feed_canon.setdefault(re.sub(r"\s+", " ", str(nm)).strip(), who(i, nm))
    return _feed_canon


def card_name(name, mid, team, diag):
    """A name from the fielder or partnership columns, as that side's scorecard spells it (None if unknown)."""
    raw = re.sub(r"\s+", " ", str(name)).strip()
    if raw in ("", "-", "nan"):
        return None
    sub = re.match(r"^\(sub\s+([^)]+)\)?$", raw, re.I)
    if sub:  # "(sub M Vaity)": the one squad player of that team and season with that initial and surname
        parts = sub.group(1).split()
        cands = sorted({p for (p, s), c in team_by_season.items() if s == mid.split()[0] and team in c
                        and p.split()[-1].lower() == parts[-1].lower() and p[0].lower() == parts[0][0].lower()})
        if len(cands) == 1:
            diag["sub"][(raw, cands[0])] += 1
            return cands[0]
        diag["unmatched"][raw] += 1  # on no scorecard: keep the credit under the name as written
        return " ".join(parts) + " (sub)"
    n = player(raw)
    if n in on_card[(mid, team)]:
        return n
    fc = feed_canon().get(raw)
    if fc and fc in on_card[(mid, team)]:  # the feed's own spelling ("liton Sarkar" is Jonty Sarkar by player id)
        diag["feed id"][(raw, fc)] += 1
        return fc
    if n in scored:  # a known player who neither batted nor bowled that day (e.g. fielding only)
        diag["off_card"][n] += 1
        return n
    # compare with the scorecard's own spellings as well as the merged names
    # ("Piku Patel" is the card's "Piku Paul", whom the player ids merge into Dibyendu Paul)
    card = {**{c: c for c in on_card[(mid, team)]}, **raw_card[(mid, team)]}
    close = difflib.get_close_matches(n, sorted(card), n=1, cutoff=0.75)
    if not close:  # same first name or surname and a fair likeness
        tok = n.lower().split()
        near = [(difflib.SequenceMatcher(None, n.lower(), c.lower()).ratio(), c) for c in card
                if c.lower().split()[0] == tok[0] or c.lower().split()[-1] == tok[-1]]
        near = [x for x in near if x[0] >= 0.6]
        close = [max(near)[1]] if near else []
    if close:
        diag["fuzzy"][(n, card[close[0]])] += 1
        return card[close[0]]
    diag["unmatched"][n] += 1
    return n


# ---------- players and matches -------------------------------------------------------------
names = sorted(scored | set(captain.values()))
PI = {n: i for i, n in enumerate(names)}


def pid(n):
    if n not in PI:
        PI[n] = len(names)
        names.append(n)
    return PI[n]


team_by_season = collections.defaultdict(collections.Counter)
for r in batting + bowling:
    team_by_season[(r["player"], r["season"])][r["team"]] += 1
two_teams = sorted((p, s) for (p, s), c in team_by_season.items() if len(c) > 1)

STAGE_ORDER = {"League": 0, "Semi Final  1": 1, "Semi Final  2": 2, "Qualifier 1": 1, "Eliminator": 2, "Qualifier 2": 3, "Final": 4}
ms = sorted(matches, key=lambda m: (m["date"], STAGE_ORDER.get(m["stage"], 0), m["match_id"]))
MI = {m["match_id"]: i for i, m in enumerate(ms)}
pom_diag = new_diag()


def pom_of(m):
    """Player of the match as a player index and the team they played for (-1 when not recorded)."""
    pom = m["player_of_match"]
    if not pom:
        return -1, -1
    for tm in (m["team_1"], m["team_2"]):
        if pom in on_card[(m["match_id"], tm)]:
            return pid(pom), TI[tm]
    both = {n: tm for tm in (m["team_1"], m["team_2"]) for n in on_card[(m["match_id"], tm)]}
    close = difflib.get_close_matches(pom, sorted(both), n=1, cutoff=0.75)
    if close:
        pom_diag["fuzzy"][(pom, close[0])] += 1
        return pid(close[0]), TI[both[close[0]]]
    pom_diag["unmatched"][pom] += 1
    return pid(pom), -1


out_matches = []
for m in ms:
    pp, pt = pom_of(m)
    out_matches.append({
        "id": m["match_id"], "s": SI[m["season"]], "no": m["match_id"].split(" ", 1)[1] if not m["knockout"] else " ".join(m["stage"].split()),
        "stage": " ".join(m["stage"].split()), "ko": m["knockout"], "date": m["date"], "venue": m["venue"],
        "a": TI[m["team_1"]], "ra": m["runs_1"], "wa": m["wkts_1"], "ba": m["balls_1"],
        "b": TI[m["team_2"]], "rb": m["runs_2"], "wb": m["wkts_2"], "bb": m["balls_2"],
        "w": TI[m["winner"]] if m["winner"] else -1, "res": m["result"], "so": m["super_over"],
        "ca": PI.get(captain.get((m["match_id"], m["team_1"])), -1), "cb": PI.get(captain.get((m["match_id"], m["team_2"])), -1),
        "pom": m["player_of_match"], "pp": pp, "pt": pt,
    })
inn_of = {(r["match_id"], r["team"]): r["innings"] for r in team_innings}

# ---------- one pass over the ball feed -----------------------------------------------------
over_info = {(o["match_id"], o["innings"], o["over"]): o for o in overs}


def filters_of(o):
    f = []
    if o["powerplay"]:
        f.append(1)
    if o["tape_ball"] != "No":
        f.append(2)
    if o["over_type"] == "50-50":
        f.append(3)
    return f


unlinked = collections.Counter()


def who(pid, name):
    if pid in majority:
        return player(majority[pid])
    unlinked[name] += 1
    return player(name)


bat_s = collections.defaultdict(collections.Counter)   # (p, t, m, f)
bowl_s = collections.defaultdict(collections.Counter)  # (p, t, m, f)
team_s = collections.defaultdict(collections.Counter)  # (batting t, m, f)
feed_bat0 = collections.Counter()                        # (match_id, innings, player) -> dot balls faced
feed_bowl0 = collections.defaultdict(collections.Counter)  # (match_id, innings, player) -> db, sc, stc
feed_team0 = collections.Counter()                       # (match_id, innings) -> dot balls
pairs = collections.defaultdict(collections.Counter)    # (batter, bowler, m)
fld = collections.defaultdict(collections.Counter)      # (fielder, fielding t, m, f) -> ct, ro, st
fld_diag = new_diag()
FIELDING = {"Caught": "ct", "Caught & bowled": "ct", "Run out": "ro", "Stumped": "st"}
over_bowl = collections.defaultdict(lambda: [0, 0])     # (bowler, bowling t, batting t, m, inn, over) -> legal, conceded
adj_done = set()
# over by over, for the overs-range filter: batting, bowling and fielding per player, match and over
bov = collections.defaultdict(collections.Counter)      # (batter, batting t, m, over)
wov = collections.defaultdict(collections.Counter)      # (bowler, bowling t, m, over)
fov = collections.defaultdict(collections.Counter)      # (fielder, fielding t, m, over)
ovf = {}                                                 # (m, batting t, over) -> 1 powerplay | 2 tape ball | 4 double trouble
for b in main.itertuples(index=False):
    mid, inn, over = b.match_id, int(b.innings_no), int(b.over_no)
    o = over_info[(mid, inn, over)]
    m, bt, ft = MI[mid], TI[b.batting_team], TI[b.bowling_team]
    striker, bowler = who(b.striker_id, b.striker), who(b.bowler_id, b.bowler)
    wide, nb = b.extra_type == "wd", b.extra_type == "nb"
    faced, legal, dot = int(not wide), int(b.legal), int(bool(b.is_dot))
    four, six, street = int(bool(b.is_four)), int(bool(b.is_six)), int(b.bat_runs) if bool(b.is_street_run) else 0
    team_wkt = int(bool(b.is_wicket) and b.dismissal_type != "Retired")
    out_name = None
    if team_wkt:
        po = str(b.player_out).strip()
        out_name = striker if po == str(b.striker).strip() else who(b.non_striker_id, b.non_striker) if po == str(b.non_striker).strip() else player(po)
    # fielding: caught-and-bowled is the bowler's catch; a run-out credits the fielder the feed names
    fk = FIELDING.get(b.dismissal_type) if team_wkt else None
    if fk:
        fp = bowler if b.dismissal_type == "Caught & bowled" else card_name(b.fielder, mid, b.bowling_team, fld_diag) if isinstance(b.fielder, str) else None
        if fp:
            for f in [0] + filters_of(o):
                fld[(pid(fp), ft, m, f)][fk] += 1
            fov[(pid(fp), ft, m, over)][fk] += 1
    # over by over
    ovf[(m, bt, over)] = sum(1 << (f - 1) for f in filters_of(o))
    if faced:
        bov[(PI[striker], bt, m, over)].update(bf=1, ru=int(b.bat_runs), f4=four, s6=six, st=street, db=dot)
    if out_name:
        bov[(PI[out_name], bt, m, over)]["out"] += 1
    wov[(PI[bowler], ft, m, over)].update(bb=legal, rc=int(b.conceded), wk=int(b.bowler_wkt), wd=int(wide), nb=int(nb), db=legal * dot, sc=six, stc=street)
    # Overall extras the scorecards lack
    feed_bat0[(mid, inn, striker)] += faced * dot
    feed_bowl0[(mid, inn, bowler)].update(db=legal * dot, sc=six, stc=street)
    feed_team0[(mid, inn)] += legal * dot
    # batter v bowler
    pr = pairs[(PI[striker], PI[bowler], m)]
    pr.update(balls=faced, runs=int(b.bat_runs), dot=faced * dot, f4=four, s6=six, st=street,
              out=int(bool(b.bowler_wkt) and out_name == striker))
    for f in filters_of(o):
        a = bat_s[(PI[striker], bt, m, f)]
        a.update(ru=int(b.bat_runs) * faced, bf=faced, f4=four, s6=six, st=street, db=faced * dot, seen=1)
        if out_name:
            bat_s[(PI[out_name], bt, m, f)].update(out=1, seen=1)
        w = bowl_s[(PI[bowler], ft, m, f)]
        w.update(bb=legal, rc=int(b.conceded), wk=int(b.bowler_wkt), wd=int(wide), nb=int(nb), db=legal * dot, sc=six, stc=street, seen=1)
        tb = team_s[(bt, m, f)]
        tb.update(ru=int(b.scored), wk=team_wkt, bf=legal, f4=four, s6=six, st=street, db=legal * dot, wd=int(wide), nb=int(nb))
        if o["adj"] and (mid, inn, over, f) not in adj_done:  # 50-50 bonus / penalty: team totals only
            adj_done.add((mid, inn, over, f))
            tb["ru"] += o["adj"]
        ob = over_bowl[(PI[bowler], ft, bt, m, inn, over, f)]
        ob[0] += legal; ob[1] += int(b.conceded)
for (p, ft, bt, m, inn, over, f), (legal, conceded) in over_bowl.items():
    if legal >= 6 and conceded == 0:
        bowl_s[(p, ft, m, f)]["md"] += 1
        team_s[(bt, m, f)]["md"] += 1

# ---------- balls to reach 50, ball by ball (a batter's fifty; a team's 50 runs) -------------------
# A batter's runs off the bat and balls faced (wides excluded) as they build up; a team's score counts
# extras, with a 50-50 bonus or penalty landing when its over ends, against legal balls.
b50, tb50 = {}, {}
for (mid, inn), grp in main.sort_values(["match_id", "innings_no", "seq_no"]).groupby(["match_id", "innings_no"], sort=False):
    inn = int(inn)
    cum, score, legal_n, cur_over = collections.defaultdict(lambda: [0, 0]), 0, 0, None
    for b in grp.itertuples(index=False):
        over = int(b.over_no)
        if cur_over is not None and over != cur_over:
            score += over_info[(mid, inn, cur_over)]["adj"]
            if score >= 50 and (mid, inn) not in tb50:
                tb50[(mid, inn)] = legal_n
        cur_over = over
        s_name = who(b.striker_id, b.striker)
        c = cum[s_name]
        c[0] += int(b.bat_runs)
        c[1] += int(b.extra_type != "wd")
        if c[0] >= 50 and (mid, inn, s_name) not in b50:
            b50[(mid, inn, s_name)] = c[1]
        score += int(b.scored)
        legal_n += int(b.legal)
        if score >= 50 and (mid, inn) not in tb50:
            tb50[(mid, inn)] = legal_n
    if cur_over is not None:
        score += over_info[(mid, inn, cur_over)]["adj"]
        if score >= 50 and (mid, inn) not in tb50:
            tb50[(mid, inn)] = legal_n

# ---------- hat-tricks: wickets credited to the bowler on consecutive deliveries -----------------
# Overs from the other end don't break a run, and neither does a wide or no-ball (ISPL credited Vivek
# Shelar's S3 Eliminator hat-trick, which had a wide in it); any other ball by the same bowler does.
# bl: the balls (over.ball), out: the batters dismissed, in order.
HAT = ["m", "t", "p", "n", "bl", "out"]
hat_rows = []
for mid, grp in main.sort_values(["match_id", "innings_no", "seq_no"]).groupby("match_id", sort=False):
    hrun, legal_in = collections.defaultdict(list), collections.Counter()
    def close_run(key):
        r = hrun.pop(key, [])
        if len(r) >= 3:
            hat_rows.append([MI[mid], key[1], key[0], len(r), " ".join(x[0] for x in r), [x[1] for x in r]])
    for b in grp.itertuples(index=False):
        inn, over = int(b.innings_no), int(b.over_no)
        key = (PI[who(b.bowler_id, b.bowler)], TI[b.bowling_team])
        label = f"{over - 1}.{legal_in[(inn, over)] + 1}"
        legal_in[(inn, over)] += int(b.legal)
        if bool(b.bowler_wkt):
            hrun[key].append((label, PI[who(b.striker_id, b.striker)]))
        elif int(b.legal):
            close_run(key)
    for key in list(hrun):
        close_run(key)
hat_rows.sort()

# ---------- rows ------------------------------------------------------------------------------
BAT = ["p", "t", "m", "f", "ru", "bf", "f4", "s6", "st", "db", "out", "b50"]
BOWL = ["p", "t", "m", "f", "bb", "rc", "wk", "md", "wd", "nb", "db", "sc", "stc"]
TEAM = ["t", "m", "f", "ru", "wk", "bf", "f4", "s6", "st", "db", "wd", "nb", "md", "b50"]
PAIR = ["b", "w", "m", "balls", "runs", "out", "dot", "f4", "s6", "st"]

bat_rows = []
for r in batting:
    inn = inn_of[(r["match_id"], r["team"])]
    bat_rows.append([PI[r["player"]], TI[r["team"]], MI[r["match_id"]], 0, r["runs"], r["balls"], r["fours"], r["sixes"], 9 * r["nines"],
                     feed_bat0.get((r["match_id"], inn, r["player"]), 0), r["out"], b50.get((r["match_id"], inn, r["player"]), 0)])
for (p, t, m, f), c in sorted(bat_s.items()):
    bat_rows.append([p, t, m, f] + [int(c[k]) for k in BAT[4:]])

bowl_rows = []
for r in bowling:
    inn = 3 - inn_of[(r["match_id"], r["team"])]  # the innings this side bowled in
    x = feed_bowl0.get((r["match_id"], inn, r["player"]), {})
    bowl_rows.append([PI[r["player"]], TI[r["team"]], MI[r["match_id"]], 0, r["balls"], r["runs"], r["wkts"], r["maidens"], r["wides"], r["noballs"],
                      int(x.get("db", 0)), int(x.get("sc", 0)), int(x.get("stc", 0))])
for (p, t, m, f), c in sorted(bowl_s.items()):
    bowl_rows.append([p, t, m, f] + [int(c[k]) for k in BOWL[4:]])

card_bat = collections.defaultdict(collections.Counter)
for r in batting:
    card_bat[(r["match_id"], r["team"])].update(f4=r["fours"], s6=r["sixes"], st=9 * r["nines"])
card_bowl = collections.defaultdict(collections.Counter)
for r in bowling:
    card_bowl[(r["match_id"], r["team"])].update(wd=r["wides"], nb=r["noballs"], md=r["maidens"])
team_rows = []
for r in team_innings:
    cb, cw = card_bat[(r["match_id"], r["team"])], card_bowl[(r["match_id"], r["opponent"])]
    team_rows.append([TI[r["team"]], MI[r["match_id"]], 0, r["runs"], r["wkts"], r["balls"], cb["f4"], cb["s6"], cb["st"],
                      feed_team0.get((r["match_id"], r["innings"]), 0), cw["wd"], cw["nb"], cw["md"], tb50.get((r["match_id"], r["innings"]), 0)])
for (t, m, f), c in sorted(team_s.items()):
    team_rows.append([t, m, f] + [int(c[k]) for k in TEAM[3:]])

pair_rows = [[b, w, m] + [int(c[k]) for k in PAIR[3:]] for (b, w, m), c in sorted(pairs.items()) if c["balls"] or c["out"]]

FLD = ["p", "t", "m", "f", "ct", "ro", "st"]
fld_rows = [[p, t, m, f] + [int(c[k]) for k in FLD[4:]] for (p, t, m, f), c in sorted(fld.items())]

BOV = ["p", "t", "m", "o", "ru", "bf", "f4", "s6", "st", "db", "out"]
WOV = ["p", "t", "m", "o", "bb", "rc", "wk", "md", "wd", "nb", "db", "sc", "stc"]
FOV = ["p", "t", "m", "o", "ct", "ro", "st"]
for c in wov.values():  # the bowler's maiden: a full over with nothing conceded
    c["md"] = int(c["bb"] >= 6 and c["rc"] == 0)
bov_rows = [[p, t, m, o] + [int(c[k]) for k in BOV[4:]] for (p, t, m, o), c in sorted(bov.items())]
wov_rows = [[p, t, m, o] + [int(c[k]) for k in WOV[4:]] for (p, t, m, o), c in sorted(wov.items())]
fov_rows = [[p, t, m, o] + [int(c[k]) for k in FOV[4:]] for (p, t, m, o), c in sorted(fov.items())]
ovf_rows = [[m, t, o, v] for (m, t, o), v in sorted(ovf.items()) if v]
# the over-by-over rows must add up to the per-match feed rows (filter 1, 2, 3 use the same balls)
chk = collections.Counter()
for (p, t, m, o), c in bov.items():
    chk["bov runs"] += c["ru"]
chk["feed runs"] = int(main["bat_runs"].where(main["extra_type"] != "wd", 0).sum())

# ---------- the 50-50 (Double trouble) over: won when the side met its target -------------------
FIFTY = ["m", "t", "o", "ru", "adj", "won", "w"]
fifty_diag = new_diag()
inn_side = {(r["match_id"], r["innings"]): (r["team"], r["opponent"]) for r in team_innings}
fifty_rows = []
for _, r in g["fifty"].iterrows():
    bt_, ft_ = inn_side[(r["match_id"], int(r["Innings"]))]
    won = str(r["Score after addition after over"]).strip() not in ("-", "", "nan")
    bw = card_name(r["Bowler"], r["match_id"], ft_, fifty_diag)
    fifty_rows.append([MI[r["match_id"]], TI[bt_], int(r["Over No"]), int(r["Runs scored in the over"]), int(r["adj"]), int(won), pid(bw) if bw else -1])

# ---------- partnerships (Partnership Match Wise) ---------------------------------------------
PART = ["m", "t", "w", "a", "b", "ru", "bf", "out", "fow"]
part_diag = new_diag()
inn_team = {(r["match_id"], r["innings"]): r["team"] for r in team_innings}
psh = g["rd"]("Partnership Match Wise")
psh = psh[psh["Match no"].astype(str).str.strip() != "Match no"]
part_rows, part_sum = [], collections.Counter()
for _, r in psh.iterrows():
    mid = g["match_id"](r["Match no"], g["season_of"](r["Match no"]))
    team = inn_team[(mid, int(r["Innings"]))]
    a, b = card_name(r["Player A"], mid, team, part_diag), card_name(r["Player B"], mid, team, part_diag)
    part_rows.append([MI[mid], TI[team], int(r["Wicket Order"]), pid(a) if a else -1, pid(b) if b else -1, int(r["Runs"]), int(r["Balls"]),
                      int(str(r["Partnership dismissal"]).strip() == "Out"), str(r["FOW"]).strip() if pd.notna(r["FOW"]) else ""])
    part_sum[(mid, int(r["Innings"]))] += int(r["Runs"])
part_vs_score = collections.Counter("same" if part_sum.get((r["match_id"], r["innings"])) == r["runs"]
                                    else "same before 50-50" if part_sum.get((r["match_id"], r["innings"])) == r["runs"] - r["fifty_adj"]
                                    else "missing" if (r["match_id"], r["innings"]) not in part_sum else "differs" for r in team_innings)

# ---------- players (after every pass, so fielders and partners not on a scorecard are included) --
fld_team = collections.defaultdict(collections.Counter)
for (p, t, m, f), c in fld.items():
    if f == 0:
        fld_team[(p, out_matches[m]["s"])][t] += 1
for i, om in enumerate(out_matches):  # an award winner on neither scorecard: the side they fielded for that season
    if om["pp"] >= 0 and om["pt"] < 0:
        c = fld_team[(om["pp"], om["s"])]
        side = [t for t, _ in c.most_common() if t in (om["a"], om["b"])]
        om["pt"] = side[0] if side else -1
players = []
for n in names:
    ts = []
    for s in SEASONS:
        c = team_by_season[(n, s)]
        if c:
            ts.append(TI[c.most_common(1)[0][0]])
        else:
            c2 = fld_team[(PI[n], SI[s])]
            ts.append(c2.most_common(1)[0][0] if c2 else -1)
    players.append({"n": n, "ts": ts})

# the last over of the latest match, ball by ball
last = out_matches[-1]
lm = main[main.match_id == last["id"]]
li = lm[lm.innings_no == lm.innings_no.max()]
lo = li[li.over_no == li.over_no.max()].sort_values("seq_no")


def token(b):
    if bool(b.is_wicket):
        return ["W", "w"]
    if b.extra_type == "wd":
        return ["wd" if b.total_runs <= 1 else f"{b.total_runs}wd", ""]
    if b.extra_type == "nb":
        return ["nb" if b.total_runs <= 1 else f"{b.total_runs}nb", ""]
    if b.extra_type in ("b", "lb"):
        return [f"{b.extra_runs}{b.extra_type}", ""]
    return [int(b.bat_runs), "z" if b.bat_runs == 0 else ""]


latest = {"id": last["id"], "over": int(lo.over_no.iloc[0]), "bowler": who(lo.bowler_id.iloc[0], lo.bowler.iloc[0]),
          "batting": TI[lo.batting_team.iloc[0]], "balls": [token(b) for b in lo.itertuples(index=False)]}

tape_inferred = sum(1 for o in overs if o["tape_ball"].startswith("Inferred"))
data = {
    "built": datetime.date.today().isoformat(), "source": SRC.name,
    "teams": [list(t) for t in TEAMS], "seasons": [f"Season {s[1:]}" for s in SEASONS], "filters": FILTERS,
    "players": players, "matches": out_matches, "latest": latest,
    "bat": {"cols": BAT, "rows": bat_rows}, "bowl": {"cols": BOWL, "rows": bowl_rows},
    "team": {"cols": TEAM, "rows": team_rows}, "pairs": {"cols": PAIR, "rows": pair_rows},
    "fld": {"cols": FLD, "rows": fld_rows}, "part": {"cols": PART, "rows": part_rows},
    "bov": {"cols": BOV, "rows": bov_rows}, "wov": {"cols": WOV, "rows": wov_rows}, "fov": {"cols": FOV, "rows": fov_rows},
    "ovf": {"cols": ["m", "t", "o", "f"], "rows": ovf_rows}, "fifty": {"cols": FIFTY, "rows": fifty_rows}, "hat": {"cols": HAT, "rows": hat_rows},
    "notes": {"matches": len(matches), "aliases": sum(len(v) for v in aliases_of.values()), "tapeInferred": tape_inferred,
              "partAddsUp": part_vs_score["same"] + part_vs_score["same before 50-50"], "partInnings": len(team_innings), "partMissing": part_vs_score["missing"]},
}
js = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
(HERE / "data.json").write_text(js, encoding="utf-8")

page = (HERE / "page.html").read_text(encoding="utf-8") if (HERE / "page.html").exists() else None
if page:
    inline = '<script id="ispl-data" type="application/json">' + js.replace("</", "<\\/") + "</script>"
    assert "<!--DATA-->" in page
    (HERE / "ISPL Analytics.html").write_text(
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"></head><body>\n'
        + page.replace("<!--DATA-->", inline) + "\n</body></html>\n", encoding="utf-8")

# ---------- the self-hosted version (server/): history, name maps for live names, and the page ----------
SERVER = HERE / "server"
if SERVER.is_dir():
    (SERVER / "history.json").write_text(js, encoding="utf-8")
    raw_bat = g["bb"].loc[main.index, "batting_team"]
    team_alias = {re.sub(r"\s+", " ", str(a)).strip(): b for a, b in zip(raw_bat, main["batting_team"])}
    team_alias.update({n: n for _, n, _ in TEAMS})
    meta = {"alias": {k: v for k, v in g["canon"].items() if k != v},
            "feed_id": {str(int(pid)): player(n) for pid, n in majority.items()},
            "feed_name": {k: v for k, v in feed_canon().items() if k != v},
            "team_alias": team_alias}
    (SERVER / "history_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=0), encoding="utf-8")
    if page:
        (SERVER / "index.html").write_text(
            '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"></head><body>\n'
            + page + "\n</body></html>\n", encoding="utf-8")
    print(f"server/: history.json, history_meta.json ({len(meta['alias'])} spellings, {len(meta['feed_id'])} feed ids, "
          f"{len(meta['team_alias'])} team names), index.html")

print(f"data.json: {len(js) / 1024:.0f} KB · {len(players)} players · {len(out_matches)} matches · "
      f"bat {len(bat_rows)} · bowl {len(bowl_rows)} · team {len(team_rows)} · pairs {len(pair_rows)}")
print(f"fifties reached (ball by ball): {len(b50)}, fastest {min(b50.values()) if b50 else '-'} balls · team 50s: {len(tb50)}, fastest {min(tb50.values()) if tb50 else '-'} legal balls")
print(f"fielding rows {len(fld_rows)} · partnerships {len(part_rows)} · partnership runs v official score: {dict(part_vs_score)}")
for label, dg in (("fielder names", fld_diag), ("player of the match", pom_diag), ("partnership names", part_diag)):
    print(f"{label}: by feed id {dict(dg['feed id']) or 'none'} | subs {dict(dg['sub']) or 'none'} | by spelling {dict(dg['fuzzy']) or 'none'} | known player off the scorecard {sum(dg['off_card'].values())} | unmatched {dict(dg['unmatched']) or 'none'}")
print(f"over by over: bat {len(bov_rows)} · bowl {len(wov_rows)} · field {len(fov_rows)} · flagged overs {len(ovf_rows)} · {dict(chk)}")
print(f"hat-tricks {len(hat_rows)}: " + "; ".join(f"{r[0]}:{r[2]} {r[3]} in a row ({r[4]})" for r in hat_rows))
print(f"50-50 overs {len(fifty_rows)}: won {sum(r[5] for r in fifty_rows)}, lost {sum(1 - r[5] for r in fifty_rows)} · bowler names {dict(fifty_diag['fuzzy']) or 'all on the card'} · unmatched {dict(fifty_diag['unmatched']) or 'none'}")
print(f"seasons: {SEASONS} · teams: {len(TEAMS)}" + (f" · NEW teams given an automatic code and colour: {[t for t in TEAMS if t[1] in new_teams]}" if new_teams else ""))
print("players with two teams in one season:", two_teams or "none")
print("feed players not linked to a scorecard name:", dict(unlinked) or "none")
print("captain spellings matched to the scorecard:", cap_fixed or "none")
print("captains never on a scorecard:", cap_missing or "none")
print("latest:", last["id"], last["res"], "| last over", latest["over"], latest["balls"])
