"""Live seasons for ISPL Analytics.

merge(history, meta, live) returns the page's data (the same shape as data.json) with the live season(s)
added after the history that the Excel build produced. `live` is what a source returns; README.md,
"What the connector supplies", describes every field.

The rules follow build_analytics_data.py, so a live season is counted exactly like Seasons 1-3:
wides are not balls faced, byes and leg byes are not charged to the bowler, run-outs and retirements are
not the bowler's wickets, a caught-and-bowled is the bowler's catch, and 50-50 bonus or penalty runs count
for the team only. Filters: 0 Overall, 1 Powerplay, 2 Tape ball, 3 Double trouble ("As captain" is worked
out on the page). A match still being played counts in player figures but not in results or tables.
"""
import collections
import difflib
import re

FIELDING = {"caught": "ct", "caught & bowled": "ct", "run out": "ro", "stumped": "st"}
NOT_BOWLERS = {"run out", "retired", "retired hurt", "retired out", "obstructing the field", "obstructing field",
               "hit the ball twice", "timed out"}
RETIRED = {"retired", "retired hurt"}
STAGE_ORDER = {"league": 0, "semi final 1": 1, "semi final 2": 2, "qualifier 1": 1, "eliminator": 2, "qualifier 2": 3, "final": 4}
SPARE_COLOURS = ["#5b5bd6", "#c2410c", "#0f766e", "#be185d", "#4d7c0f", "#475569", "#b45309", "#7c3aed"]
CITIES = {"mumbai", "kolkata", "srinagar", "chennai", "hyderabad", "bangalore", "bengaluru", "ahmedabad", "delhi", "lucknow",
          "pune", "jaipur", "kochi", "goa", "indore", "surat", "thane", "nagpur", "patna", "guwahati", "bhopal", "chandigarh",
          "ranchi", "kanpur", "varanasi", "vizag", "visakhapatnam", "punjab", "gujarat", "rajasthan", "kerala", "assam", "bihar",
          "odisha", "haryana", "noida", "gurugram", "mysore", "madurai", "coimbatore", "agra", "amritsar", "ludhiana", "jammu",
          "kashmir", "dehradun", "raipur", "bhubaneswar", "mangalore", "vadodara", "rajkot", "nashik", "aurangabad", "kolhapur"}


def _clean(s):
    return re.sub(r"\s+", " ", "" if s is None else str(s)).strip()


def _low(s):
    return _clean(s).lower()


def _team_code(name, taken):
    """ISPL codes name the city (MUM, KOL, HYD): the city's first three letters, else other letters if taken."""
    words = [w for w in re.split(r"\W+", name) if w] or ["Team"]
    city = next((w for w in words if w.lower() in CITIES), None)
    for c in ((city or words[0])[:3].upper(), words[0][:3].upper(), words[-1][:3].upper(), "".join(w[0] for w in words).upper()[:3]):
        if len(c) >= 2 and c not in taken:
            return c
    i = 2
    while f"{words[0][:2].upper()}{i}" in taken:
        i += 1
    return f"{words[0][:2].upper()}{i}"


class _Names:
    """Turns the source's team and player names into the page's team and player numbers."""

    def __init__(self, d, meta, use_feed_ids):
        self.d, self.meta, self.use_ids = d, meta or {}, use_feed_ids
        self.pi = {p["n"]: i for i, p in enumerate(d["players"])}
        self.ti = {t[1]: i for i, t in enumerate(d["teams"])}
        self.tc = {t[0]: i for i, t in enumerate(d["teams"])}
        self.new_players, self.new_teams = [], []
        self.ids = {}  # player id (text) -> player number, once seen
        self.id_of = {n: k for k, n in self.meta.get("feed_id", {}).items()}  # player name -> the id it belongs to
        self.roster = collections.defaultdict(set)  # team -> players who have played for it
        for i, p in enumerate(d["players"]):
            for t in p["ts"]:
                if t >= 0:
                    self.roster[t].add(i)

    def _key(self, pid):
        """A player id the converter may trust: only with use_feed_ids, and never 0 (the API's Unknown Player)."""
        return str(pid) if self.use_ids and pid not in (None, "", 0, "0") else None

    def loose(self, name, teams, pid=None):
        """A name typed by hand (fielder, captain, award): the exact name, else a substitute's "(sub M Vaity)",
        else the closest name among the team's players, else a new player. With a trusted id, the id decides."""
        if self._key(pid):
            return self.player(name, pid, teams[0] if teams else None)
        n = _clean(name)
        if not n:
            return -1
        c = self.meta.get("feed_name", {}).get(n) or self.meta.get("alias", {}).get(n) or n
        if c in self.pi:
            return self.pi[c]
        cands = sorted({i for t in teams for i in self.roster[t]})
        names = {self.d["players"][i]["n"]: i for i in cands}
        sub = re.match(r"^\(?\s*sub\s+([^)]+)\)?$", n, re.I)
        if sub:
            parts = sub.group(1).split()
            hit = [i for nme, i in names.items() if nme.split()[-1].lower() == parts[-1].lower() and nme[0].lower() == parts[0][0].lower()]
            if len(hit) == 1:
                return hit[0]
            return self.player(" ".join(parts) + " (sub)")
        close = difflib.get_close_matches(c, list(names), n=1, cutoff=0.75)
        if not close:
            tok = c.lower().split()
            near = [(difflib.SequenceMatcher(None, c.lower(), x.lower()).ratio(), x) for x in names
                    if x.lower().split()[0] == tok[0] or x.lower().split()[-1] == tok[-1]]
            near = [x for x in near if x[0] >= 0.6]
            close = [max(near)[1]] if near else []
        return names[close[0]] if close else self.player(n)

    def team(self, name, code=None):
        """A team from its name, or from its code (MM, TOK) when the source gives one: the code wins."""
        n, c = _clean(name), _clean(code)
        alias = self.meta.get("team_alias", {})
        if c and c in alias:
            n = alias[c]
        elif c and c in self.tc:
            return self.tc[c]
        else:
            n = alias.get(n, n) or c
        if n not in self.ti:
            taken = {t[0] for t in self.d["teams"]}
            self.d["teams"].append([c if c and c not in taken else _team_code(n, taken), n,
                                    SPARE_COLOURS[len(self.new_teams) % len(SPARE_COLOURS)]])
            self.ti[n] = len(self.d["teams"]) - 1
            self.tc.setdefault(self.d["teams"][-1][0], self.ti[n])
            self.new_teams.append(n)
        return self.ti[n]

    def player(self, name, pid=None, team=None):
        """A player from the id (with use_feed_ids) or the name. A new id whose name another player already has
        (two Sunil Kumars) gets the team's code after the name, as the master does: "Sunil Kumar (TOK)"."""
        n, key = _clean(name), self._key(pid)
        if key in self.ids:
            return self.ids[key]
        c = self.meta.get("feed_id", {}).get(key) if key else None
        if not c:
            if not n:
                return -1
            c = self.meta.get("feed_name", {}).get(n) or self.meta.get("alias", {}).get(n) or n
            if key and self.id_of.get(c, key) != key:
                code = self.d["teams"][team][0] if team is not None and team >= 0 else key
                c = f"{n} ({code})"
                if self.id_of.get(c, key) != key:
                    c = f"{n} ({key})"
        if c not in self.pi:
            self.d["players"].append({"n": c, "ts": [-1] * len(self.d["seasons"])})
            self.pi[c] = len(self.d["players"]) - 1
            self.new_players.append(c)
        if key:
            self.ids[key] = self.pi[c]
            self.id_of.setdefault(c, key)
        return self.pi[c]


def _copy(history):
    d = {k: v for k, v in history.items()}
    for k, v in history.items():
        if isinstance(v, dict) and "rows" in v and "cols" in v:
            d[k] = {"cols": v["cols"], "rows": list(v["rows"])}
    d["seasons"] = list(history["seasons"])
    d["teams"] = [list(t) for t in history["teams"]]
    d["players"] = [{"n": p["n"], "ts": list(p["ts"])} for p in history["players"]]
    d["matches"] = list(history["matches"])
    d["notes"] = dict(history.get("notes", {}))
    return d


def merge(history, meta, live, use_feed_ids=False):
    """history: data.json from the Excel build; meta: history_meta.json (name maps); live: a source snapshot.
    use_feed_ids: True only when the source's player ids are the ball feed's ids that Seasons 1-3 used."""
    d = _copy(history)
    report = {"skipped_seasons": [], "new_players": [], "new_teams": [], "live_matches": [], "matches": 0, "balls": 0}
    meta, report["merged_players"] = _apply_merges(d, meta, live.get("merged"))
    _add_over_totals(d, meta)
    hist_seasons = {int(s.split()[-1]) for s in d["seasons"]}
    matches = []
    for m in live.get("matches", []):
        s = int(m["season"])
        if s in hist_seasons:  # the Excel already has this season: the history wins, so nothing is counted twice
            if s not in report["skipped_seasons"]:
                report["skipped_seasons"].append(s)
            continue
        matches.append(m)
    balls_by = collections.defaultdict(list)
    for b in live.get("balls", []):
        if not b.get("is_super_over"):
            balls_by[_clean(b["match_id"])].append(b)
    matches = [m for m in matches if balls_by.get(_clean(m["match_id"]))]  # a match appears once its first ball is bowled
    if not matches:
        nm = _Names(d, meta, use_feed_ids)
        _add_squads(d, nm, live)
        _add_positions(d, nm, meta)
        _add_keepers(d, nm, meta)
        _add_played(d, nm, meta)
        d["live"] = report
        return d
    for s in sorted({int(m["season"]) for m in matches}):
        d["seasons"].append(f"Season {s}")
    S = len(d["seasons"])
    for p in d["players"]:
        p["ts"] += [-1] * (S - len(p["ts"]))
    SI = {int(lab.split()[-1]): i for i, lab in enumerate(d["seasons"])}
    nm = _Names(d, meta, use_feed_ids)
    matches.sort(key=lambda m: (_clean(m.get("date")), STAGE_ORDER.get(_low(m.get("stage") or "league"), 0), _clean(m["match_id"])))
    MI = {_clean(m["match_id"]): len(d["matches"]) + k for k, m in enumerate(matches)}
    # (won, adj shown for the 50-50 over, listed as a 50-50 over, runs the team's total gets at the over's end).
    # fifty_over false: a team-only adjustment outside a 50-50 over (5 penalty runs, say), counted but not listed.
    # team_adj: when the balls already hold the bonus or penalty (Season 1's feed), what the total still needs.
    fifty_of = {(_clean(f["match_id"]), int(f["innings"]), int(f["over"])):
                (bool(f["won"]), int(f["adj"]), f.get("fifty_over", True) is not False, int(f.get("team_adj", f["adj"])))
                for f in live.get("fifty", [])}
    NO_ADJ = (None, 0, False, 0)

    C = collections.Counter
    bat, bowl, team, fld = (collections.defaultdict(C) for _ in range(4))
    pairs, bov, wov, fov = (collections.defaultdict(C) for _ in range(4))
    tov = collections.defaultdict(C)  # (batting team, match, over): the over's full total, every extra included
    ovf, over_bowl, innings_tot, sides = {}, collections.defaultdict(lambda: [0, 0]), collections.defaultdict(C), {}
    played = collections.defaultdict(set)  # (player, season) -> teams
    part_rows, fifty_rows, adj_done = [], [], set()
    cur_mid = [None]
    hat_rows = []

    def close_run(hrun, key, mi):
        """A bowler's run of wickets has ended: three or more is a hat-trick."""
        r = hrun.pop(key, [])
        if len(r) >= 3 and key[0] >= 0:
            hat_rows.append([mi, key[1], key[0], len(r), " ".join(x[0] for x in r), [x[1] for x in r]])

    tb50 = {}  # (match, innings) -> legal balls the team took to reach 50

    def team50(pair, balls):
        if pair["score"] >= 50 and (pair["m"], pair["inn"]) not in tb50:
            tb50[(pair["m"], pair["inn"])] = balls

    def close_innings(pair):
        """The innings is over (or still going): add its last over's 50-50 adjustment; an unbroken stand is listed."""
        pair["score"] += fifty_of.get((cur_mid[0], pair["inn"], pair["over"]), NO_ADJ)[3]
        team50(pair, innings_tot[(pair["m"], pair["inn"])]["balls"])
        if pair["last"] and (pair["score"] > pair["start"] or pair["bf"]):
            a, b = pair["last"]
            part_rows.append({"m": pair["m"], "t": pair["t"], "w": pair["wk"] + 1, "a": a, "b": b, "ru": pair["score"] - pair["start"],
                              "bf": pair["bf"], "out": 0, "fow": ""})

    for m in matches:
        mid = _clean(m["match_id"])
        mi, s = MI[mid], SI[int(m["season"])]
        balls = sorted(balls_by[mid], key=lambda b: (int(b["innings"]), int(b["seq"])))
        report["balls"] += len(balls)
        pair = None  # the innings in progress, for partnerships
        cur_mid[0] = mid
        hrun, legal_in = collections.defaultdict(list), C()  # hat-tricks: each bowler's current run of wickets
        for b in balls:
            inn, over = int(b["innings"]), int(b["over"])
            bt, ft = nm.team(b.get("batting_team"), b.get("batting_team_id")), nm.team(b.get("bowling_team"), b.get("bowling_team_id"))
            sides[(mi, inn)] = (bt, ft)
            st_ = nm.player(b.get("striker"), b.get("striker_id"), bt)
            ns_ = nm.player(b.get("non_striker"), b.get("non_striker_id"), bt)
            bw_ = nm.player(b.get("bowler"), b.get("bowler_id"), ft)
            for p, t in ((st_, bt), (ns_, bt), (bw_, ft)):
                if p >= 0:
                    played[(p, s)].add(t)
                    nm.roster[t].add(p)
            if ns_ >= 0:
                bat[(ns_, bt, mi, 0)]  # at the crease: an innings, 0 not out if they never face a ball (as the scorecard)
            et = _low(b.get("extra_type"))
            wide, nb = et in ("wd", "wide", "wides"), et in ("nb", "noball", "no ball", "no-ball")
            bat_runs, extra = int(b.get("bat_runs") or 0), int(b.get("extra_runs") or 0)
            legal = int(b["is_legal"]) if b.get("is_legal") is not None else int(not wide and not nb)
            faced, scored = int(not wide), bat_runs + extra
            conceded = scored - (extra if et in ("b", "lb", "bye", "byes", "leg bye", "leg byes") else 0)
            dot = int(legal and scored == 0)
            four, six = int(bool(b.get("is_four"))), int(bool(b.get("is_six")))
            street = bat_runs if b.get("is_street") else 0
            how = _low(b.get("dismissal_type"))
            team_wkt = int(bool(b.get("is_wicket")) and how not in RETIRED)
            bowler_wkt = int(bool(b.get("is_wicket")) and how not in NOT_BOWLERS)
            out_p = -1
            if team_wkt:
                po, poid = _clean(b.get("player_out")), nm._key(b.get("player_out_id"))
                if poid:
                    out_p = st_ if poid == nm._key(b.get("striker_id")) else ns_ if poid == nm._key(b.get("non_striker_id")) else nm.loose(po, [bt], poid)
                else:
                    out_p = st_ if po in (_clean(b.get("striker")), "") else ns_ if po == _clean(b.get("non_striker")) else nm.loose(po, [bt])
            fs = [0] + [f for f, flag in ((1, b.get("powerplay")), (2, b.get("tape_ball")), (3, b.get("fifty_over"))) if flag]
            ovf[(mi, bt, over)] = sum(1 << (f - 1) for f in fs if f)
            fk = FIELDING.get(how) if team_wkt else None
            fp = (bw_ if how == "caught & bowled" else nm.loose(b.get("fielder"), [ft], b.get("fielder_id"))) if fk else -1
            adj = fifty_of.get((mid, inn, over), NO_ADJ)[3]
            # hat-tricks, as the Excel build counts them: a wide or no-ball in between doesn't break the run
            label = f"{over - 1}.{legal_in[(inn, over)] + 1}"
            legal_in[(inn, over)] += legal
            if bowler_wkt:
                hrun[(bw_, ft)].append((label, st_))
            elif legal:
                close_run(hrun, (bw_, ft), mi)
            for f in fs:
                a = bat[(st_, bt, mi, f)]
                a["seen"] += 1
                if faced:
                    a.update(bf=1, ru=bat_runs, f4=four, s6=six, st=street, db=dot)
                if f == 0 and a["ru"] >= 50 and not a["b50"]:  # balls faced to reach 50
                    a["b50"] = a["bf"]
                if out_p >= 0:
                    bat[(out_p, bt, mi, f)].update(out=1, seen=1)
                w = bowl[(bw_, ft, mi, f)]
                w.update(bb=legal, rc=conceded, wk=bowler_wkt, wd=int(wide), nb=int(nb), db=dot, sc=six, stc=street, seen=1)
                tb = team[(bt, mi, f)]
                tb.update(ru=scored, wk=team_wkt, bf=legal, f4=four, s6=six, st=street, db=dot, wd=int(wide), nb=int(nb))
                if adj and (mi, inn, over, f) not in adj_done:
                    adj_done.add((mi, inn, over, f))
                    tb["ru"] += adj
                ob = over_bowl[(bw_, ft, bt, mi, inn, over, f)]
                ob[0] += legal
                ob[1] += conceded
                if fp >= 0:
                    fld[(fp, ft, mi, f)][fk] += 1
            if fp >= 0:
                fov[(fp, ft, mi, over)][fk] += 1
            pr = pairs[(st_, bw_, mi)]
            pr.update(balls=faced, runs=bat_runs, dot=faced * dot, f4=four, s6=six, st=street, out=int(bowler_wkt and out_p == st_))
            if faced:
                bov[(st_, bt, mi, over)].update(bf=1, ru=bat_runs, f4=four, s6=six, st=street, db=dot)
            if out_p >= 0:
                bov[(out_p, bt, mi, over)]["out"] += 1
            tov[(bt, mi, over)].update(ru=scored, bb=legal, wk=team_wkt, ex=extra, s6=six, stc=street)
            wov[(bw_, ft, mi, over)].update(bb=legal, rc=conceded, wk=bowler_wkt, wd=int(wide), nb=int(nb), db=dot, sc=six, stc=street)
            it = innings_tot[(mi, inn)]
            it.update(runs=scored, wkts=team_wkt, balls=legal)
            if adj and (mi, inn, over, "tot") not in adj_done:
                adj_done.add((mi, inn, over, "tot"))
                it["runs"] += adj
            # partnerships, as the Partnership sheet counts them: runs between falls of wicket (a 50-50 bonus or
            # penalty lands when its over ends), legal balls, and the two batters on the ball that ended the stand
            prev = pair and pair.get("last")
            if pair is None or pair["inn"] != inn:
                if pair is not None:
                    close_innings(pair)
                pair = {"m": mi, "t": bt, "inn": inn, "score": 0, "wk": 0, "start": 0, "bf": 0, "last": None, "over": over}
            if pair["over"] != over:  # the previous over has ended: its 50-50 adjustment counts now
                pair["score"] += fifty_of.get((mid, inn, pair["over"]), NO_ADJ)[3]
                pair["over"] = over
                team50(pair, it["balls"] - legal)
            pair["score"] += scored
            team50(pair, it["balls"])
            pair["bf"] += legal
            pair["last"] = (st_, ns_)
            if b.get("is_wicket"):
                pair["wk"] += team_wkt
                part_rows.append({"m": mi, "t": bt, "w": pair["wk"] + (1 - team_wkt), "a": st_, "b": ns_, "ru": pair["score"] - pair["start"],
                                  "bf": pair["bf"], "out": team_wkt, "fow": f"{pair['score']}/{pair['wk']}" if team_wkt else ""})
                pair["start"], pair["bf"] = pair["score"], 0
        if pair is not None:
            close_innings(pair)
        for k in list(hrun):
            close_run(hrun, k, mi)
        # the 50-50 overs decided so far
        for (fm, inn, over), (won, adj, listed, _) in sorted(fifty_of.items()):
            if fm != mid or (mi, inn) not in sides or not listed:
                continue
            bt, ft = sides[(mi, inn)]
            runs = sum(int(b.get("bat_runs") or 0) + int(b.get("extra_runs") or 0) for b in balls if int(b["innings"]) == inn and int(b["over"]) == over)
            bws = [k[0] for k in wov if k[1] == ft and k[2] == mi and k[3] == over]
            fifty_rows.append([mi, bt, over, runs, adj, int(won), bws[0] if bws else -1])

    for (p, ft, bt, mi, inn, over, f), (legal, conceded) in over_bowl.items():
        if legal >= 6 and conceded == 0:
            bowl[(p, ft, mi, f)]["md"] += 1
            team[(bt, mi, f)]["md"] += 1
    for c in wov.values():
        c["md"] = int(c["bb"] >= 6 and c["rc"] == 0)

    for (mi, inn), v in tb50.items():
        team[(sides[(mi, inn)][0], mi, 0)]["b50"] = v

    def put(key, rows, kcols):
        cols = d[key]["cols"]
        for k, c in sorted(rows.items()):
            if min(k[:2]) < 0:  # a ball with no batter, bowler or fielder named: nothing to credit
                continue
            r = dict(zip(kcols, k))
            r.update({x: int(c.get(x, 0)) for x in cols if x not in r})
            d[key]["rows"].append([r[x] for x in cols])

    put("bat", bat, ["p", "t", "m", "f"])
    put("bowl", bowl, ["p", "t", "m", "f"])
    put("team", team, ["t", "m", "f"])
    put("fld", fld, ["p", "t", "m", "f"])
    put("bov", bov, ["p", "t", "m", "o"])
    put("wov", wov, ["p", "t", "m", "o"])
    put("tov", tov, ["t", "m", "o"])
    put("fov", fov, ["p", "t", "m", "o"])
    d["pairs"]["rows"] += [[b_, w_, m_] + [int(c[x]) for x in d["pairs"]["cols"][3:]] for (b_, w_, m_), c in sorted(pairs.items()) if c["balls"] or c["out"]]
    d["ovf"]["rows"] += [[m_, t_, o_, v] for (m_, t_, o_), v in sorted(ovf.items()) if v]
    d["part"]["rows"] += [[r[x] if x != "out" else int(r["out"]) for x in d["part"]["cols"]] for r in part_rows if r["a"] >= 0]
    d["fifty"]["rows"] += fifty_rows
    d.setdefault("hat", {"cols": ["m", "t", "p", "n", "bl", "out"], "rows": []})["rows"] += sorted(hat_rows)

    for (p, s), ts in played.items():
        d["players"][p]["ts"][s] = sorted(ts)[0] if len(ts) == 1 else max(ts, key=lambda t: sum(1 for k in bat if k[0] == p and k[1] == t))

    for m in matches:
        mid = _clean(m["match_id"])
        mi, s = MI[mid], SI[int(m["season"])]
        stage = _clean(m.get("stage")) or "League"
        ko = _low(stage) != "league"
        given = _clean(m.get("team_1")) or _clean(m.get("team_1_id"))
        t1n, t2n = (nm.team(m.get("team_1"), m.get("team_1_id")), nm.team(m.get("team_2"), m.get("team_2_id"))) if given else (None, None)
        a, b_ = sides.get((mi, 1), (t1n, t2n))
        t1n, t2n = (t1n, t2n) if given else (a, b_)
        t1, t2 = innings_tot[(mi, 1)], innings_tot[(mi, 2)]
        done = _low(m.get("status")) in ("completed", "complete", "finished", "result")
        w = nm.team(m.get("winner"), m.get("winner_id")) if done and (_clean(m.get("winner")) or _clean(m.get("winner_id"))) else -1
        ca = nm.loose(m.get("captain_1"), [t1n], m.get("captain_1_id")) if (m.get("captain_1") or nm._key(m.get("captain_1_id"))) else -1
        cb = nm.loose(m.get("captain_2"), [t2n], m.get("captain_2_id")) if (m.get("captain_2") or nm._key(m.get("captain_2_id"))) else -1
        if ca >= 0 and t1n != a:
            ca, cb = cb, ca  # captains follow the batting order
        pp = pt = -1
        if done and (_clean(m.get("player_of_match")) or nm._key(m.get("player_of_match_id"))):
            pp = nm.loose(m.get("player_of_match"), [a, b_], m.get("player_of_match_id"))
            pt = next((t for t in (a, b_) if any(k[0] == pp and k[1] == t and k[2] == mi for k in list(bat) + list(bowl))), -1)
        no = mid.split(" ", 1)[1] if (" " in mid and not ko) else stage
        d["matches"].append({
            "id": mid, "s": s, "no": no, "stage": stage, "ko": ko, "date": _clean(m.get("date")), "venue": _clean(m.get("venue")),
            "a": a, "ra": int(t1["runs"]), "wa": int(t1["wkts"]), "ba": int(t1["balls"]),
            "b": b_, "rb": int(t2["runs"]), "wb": int(t2["wkts"]), "bb": int(t2["balls"]),
            "w": w, "res": _clean(m.get("result")) if done else "In progress", "so": _clean(m.get("super_over")) or None,
            "ca": ca, "cb": cb, "pom": (_clean(m.get("player_of_match")) or (d["players"][pp]["n"] if pp >= 0 else "")) if done else None,
            "pp": pp, "pt": pt, "live": not done,
        })
        if not done:
            report["live_matches"].append(mid)
    _add_squads(d, nm, live)
    _add_positions(d, nm, meta, matches, MI)
    _add_keepers(d, nm, meta, matches, MI)
    _add_played(d, nm, meta, matches, MI)
    report.update(matches=len(matches), new_players=nm.new_players, new_teams=nm.new_teams)
    d["live"] = report
    return d


TOV_COLS = ["t", "m", "o", "ru", "bb", "wk", "ex", "s6", "stc"]


def _add_over_totals(d, meta):
    """d["tov"]: each over's full total for the batting side (bat runs and every extra), for the team over records.
    A history built from the master workbook has it already; the older history.json gets Seasons 1-3's from
    over_totals.json (meta["over_totals"], by match id and team code). The live season's are added from its balls."""
    if "tov" in d:
        return
    rows, src = [], meta.get("over_totals") or {}
    mi = {m["id"]: i for i, m in enumerate(d["matches"])}
    ti = {t[0]: i for i, t in enumerate(d["teams"])}
    for r in src.get("rows", []):
        r = dict(zip(src["cols"], r))
        if r["match"] in mi and r["team"] in ti:
            rows.append([ti[r["team"]], mi[r["match"]]] + [int(r[c]) for c in TOV_COLS[2:]])
    d["tov"] = {"cols": list(TOV_COLS), "rows": rows}


def _apply_merges(d, meta, merged):
    """Follow the players merged in the database (dbo.PlayerOldId: old id -> the id it now belongs to, with that player's
    current name). Seasons 1-3 know players by the ids they had when built (meta feed_id), so for each merge:
      - the new id is linked to the old id's player, so the live season's balls (under the new id) add to the same player;
      - that player takes the database's current name (unless another player already has it);
      - when both ids are Seasons 1-3 players, the old one's rows move to the new one's player.
    Returns a copy of meta with the links, and what was applied (for /healthz)."""
    meta = dict(meta or {})
    fid = dict(meta.get("feed_id", {}))
    meta["feed_id"] = fid
    pi = {p["n"]: i for i, p in enumerate(d["players"])}
    done, move = [], {}
    for m in merged or []:
        old, new, name = m["old"], m["new"], _clean(m.get("name"))
        a, b = pi.get(fid.get(old, "")), pi.get(fid.get(new, ""))
        if a is None:
            continue  # not a Seasons 1-3 id: nothing of the old id to follow
        keep = a
        if b is not None and b != a:  # both in Seasons 1-3: the old id's player joins the new id's
            move[a], keep = b, b
            ts = d["players"][b]["ts"]
            for s, t in enumerate(d["players"][a]["ts"]):
                if s < len(ts) and ts[s] < 0:
                    ts[s] = t
        cur = d["players"][keep]["n"]
        if name and name != cur and name not in pi:
            d["players"][keep]["n"] = name
            pi[name] = pi.pop(cur)
            for k, v in list(fid.items()):
                if v == cur:
                    fid[k] = name
            cur = name
        fid[new] = cur
        if a != keep:
            for k, v in list(fid.items()):
                if v == d["players"][a]["n"]:
                    fid[k] = cur
        done.append(f"{old} -> {new} ({cur})")
    if move:
        r = lambda p: move.get(p, p)
        for key, cols in (("bat", "p"), ("bowl", "p"), ("fld", "p"), ("bov", "p"), ("wov", "p"), ("fov", "p"),
                          ("pairs", "bw"), ("part", "ab"), ("fifty", "w"), ("hat", "p")):
            t = d.get(key)
            if not t:
                continue
            t["rows"] = [list(row) for row in t["rows"]]  # the history's own rows are shared: change copies
            ix = [t["cols"].index(c) for c in ({"bw": ("b", "w"), "ab": ("a", "b")}.get(cols, (cols,)))]
            for row in t["rows"]:
                for i in ix:
                    row[i] = r(row[i])
            if key == "hat":
                o = t["cols"].index("out")
                for row in t["rows"]:
                    row[o] = [r(p) for p in row[o]]
        d["matches"] = [dict(mt) for mt in d["matches"]]
        for mt in d["matches"]:
            for k in ("ca", "cb", "pp"):
                if mt.get(k) is not None and mt[k] >= 0:
                    mt[k] = r(mt[k])
    return meta, done


def _add_positions(d, nm, meta, matches=(), MI=None):
    """d["pos"]: each batter's stored batting order, [match, player, order]. Seasons 1-3 from batting_order.json
    (MatchSquad.BattingOrder, by match id and player id, loaded into meta by the service); the live season from each
    match's squads. The page works positions out from the partnerships where none is stored."""
    rows = set()
    mix = {m["id"]: i for i, m in enumerate(d["matches"])}
    pix = {p["n"]: i for i, p in enumerate(d["players"])}
    fid = meta.get("feed_id", {}) if meta else {}
    for mid, pid, bo in ((meta or {}).get("batting_order") or {}).get("rows", []):
        m, p = mix.get(mid), pix.get(fid.get(str(pid), ""))
        if m is not None and p is not None:
            rows.add((m, p, int(bo)))
    for mt in matches:
        mi = (MI or {}).get(_clean(mt["match_id"]))
        for o in mt.get("batting_order") or []:
            p = nm.player(o.get("name"), o.get("pid"), nm.team(o.get("team"), o.get("team")))
            if mi is not None and p >= 0 and o.get("bo"):
                rows.add((mi, p, int(o["bo"])))
    d["pos"] = {"cols": ["m", "p", "bo"], "rows": [list(r) for r in sorted(rows)]}


def _add_keepers(d, nm, meta, matches=(), MI=None):
    """d["wkp"]: the player marked as wicketkeeper for each side, [match, team, player]. Seasons 1-3 from keepers.json
    (MatchSquad.IsWicketKeeper, by match id, team code and player id, loaded into meta by the service); the live season
    from each match's squads. A side with nobody marked has no row: the page then can't tell its keeper from its fielders."""
    rows = set()
    mix = {m["id"]: i for i, m in enumerate(d["matches"])}
    tix = {t[0]: i for i, t in enumerate(d["teams"])}
    pix = {p["n"]: i for i, p in enumerate(d["players"])}
    fid = meta.get("feed_id", {}) if meta else {}
    for mid, team, pid in ((meta or {}).get("keepers") or {}).get("rows", []):
        m, t, p = mix.get(mid), tix.get(team), pix.get(fid.get(str(pid), ""))
        if m is not None and t is not None and p is not None:
            rows.add((m, t, p))
    for mt in matches:
        mi = (MI or {}).get(_clean(mt["match_id"]))
        for o in mt.get("keepers") or []:
            t = nm.team(o.get("team"), o.get("team"))
            p = nm.player(o.get("name"), o.get("pid"), t)
            if mi is not None and p >= 0:
                rows.add((mi, t, p))
    d["wkp"] = {"cols": ["m", "t", "p"], "rows": [list(r) for r in sorted(rows)]}


def _add_played(d, nm, meta, matches=(), MI=None):
    """d["xi"]: players who were in the lineup but have no figures in the match, [match, team, player], so the match still
    counts for them. Seasons 1-3 from played.json (MatchSquad, loaded into meta by the service); the live season from
    each match's squads and Impact swaps. Players with figures are left out: the page counts those matches already.
    d["subf"]: substitute fielders, [match, player]: a dismissal, but no batting or bowling and not in the lineup (Seasons
    1-3: listed below 11th, also from played.json; the live season: not in the XI or an Impact swap). Their dismissals
    count, the match doesn't."""
    rows, lineup, subs = set(), set(), set()
    mix = {m["id"]: i for i, m in enumerate(d["matches"])}
    tix = {t[0]: i for i, t in enumerate(d["teams"])}
    pix = {p["n"]: i for i, p in enumerate(d["players"])}
    fid = meta.get("feed_id", {}) if meta else {}
    for mid, team, pid, name in ((meta or {}).get("played") or {}).get("rows", []):
        m, t, p = mix.get(mid), tix.get(team), pix.get(fid.get(str(pid), ""))
        if m is None or t is None:
            continue
        if p is None:  # in a lineup, but never batted, bowled or made a dismissal: not in the history's players yet
            p = nm.player(name, pid, t)
        rows.add((m, t, p))
    for mid, pid in ((meta or {}).get("played") or {}).get("subs", []):
        m, p = mix.get(mid), pix.get(fid.get(str(pid), ""))
        if m is not None and p is not None:
            subs.add((m, p))
    for mt in matches:
        mi = (MI or {}).get(_clean(mt["match_id"]))
        for o in mt.get("played") or []:
            t = nm.team(o.get("team"), o.get("team"))
            p = nm.player(o.get("name"), o.get("pid"), t)
            if mi is not None and p >= 0:
                rows.add((mi, t, p))
                lineup.add((mi, t))
    has = {}
    named = {(m, p) for m, _, p in rows}
    for key in ("bat", "bowl", "fld"):
        ip, im = d[key]["cols"].index("p"), d[key]["cols"].index("m")
        has[key] = {(r[im], r[ip]) for r in d[key]["rows"]}
        rows = {r for r in rows if (r[0], r[2]) not in has[key]}
    c = d["fld"]["cols"]
    d["subf"] = {"cols": ["m", "p"], "rows": [list(r) for r in sorted(
        (subs | {(r[c.index("m")], r[c.index("p")]) for r in d["fld"]["rows"] if (r[c.index("m")], r[c.index("t")]) in lineup})
        - named - has["bat"] - has["bowl"])]}
    for m, t, p in rows:  # their team that season, for someone with no figures in it at all
        ts, s = d["players"][p]["ts"], d["matches"][m]["s"]
        if s < len(ts) and ts[s] < 0:
            ts[s] = t
    d["xi"] = {"cols": ["m", "t", "p"], "rows": [list(r) for r in sorted(rows)]}


def _add_squads(d, nm, live):
    """d["squad"]: the latest live season's registered squads as [team, player] pairs (players who haven't played yet
    are added with no matches), for the Player leaderboard's Squad filter. None when the source has no squads."""
    rows = live.get("squads") or []
    if not rows:
        d["squad"] = None
        return
    season = max(int(r["season"]) for r in rows)
    pairs = set()
    for r in rows:
        if int(r["season"]) != season:
            continue
        t = nm.team(r.get("team_name"), r.get("team"))
        p = nm.player(r.get("name"), r.get("pid"), t)
        if p >= 0:
            pairs.add((t, p))
    d["squad"] = {"season": f"Season {season}", "rows": sorted(pairs)}
