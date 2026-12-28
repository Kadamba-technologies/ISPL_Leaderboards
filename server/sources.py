"""Where live data comes from. Every source has fetch() -> {"matches": [...], "balls": [...], "fifty": [...]}
(the fields are listed in README.md, "What the connector supplies") and a `use_feed_ids` flag that says
whether its player ids are the ball-feed ids Seasons 1-3 used.

  ApiSource       the ISPL scoring API, which the scoring app sends every ball to (Season 4 onwards)
  DatabaseSource  a scoring database read directly: fill in the three queries
  ReplaySource    plays matches from replay.json ball by ball, as if live (for testing)
  NoSource        history only
"""
import collections
import datetime
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("ispl")


class NoSource:
    use_feed_ids = False

    def fetch(self):
        return {"matches": [], "balls": [], "fifty": []}


class ReplaySource:
    """Reveals a few balls of replay.json (tools/make_replay.py) every few seconds, one match after another."""
    use_feed_ids = True

    def __init__(self, path, balls_per_step=6, step_seconds=3.0):
        with open(path, encoding="utf-8") as f:
            self.data = json.load(f)
        self.per, self.every, self.start = balls_per_step, step_seconds, time.time()
        order = {m["match_id"]: i for i, m in enumerate(self.data["matches"])}
        self.balls = sorted(self.data["balls"], key=lambda b: (order[b["match_id"]], b["innings"], b["seq"]))

    def fetch(self):
        shown = min(len(self.balls), int((time.time() - self.start) / self.every + 1) * self.per)
        balls = self.balls[:shown]
        last = {}
        for b in balls:
            last[b["match_id"]] = b
        totals = {}
        for b in self.balls:
            totals[b["match_id"]] = totals.get(b["match_id"], 0) + 1
        counts = {}
        for b in balls:
            counts[b["match_id"]] = counts.get(b["match_id"], 0) + 1
        matches = []
        for m in self.data["matches"]:
            if m["match_id"] not in counts:
                continue
            m = dict(m)
            if counts[m["match_id"]] < totals[m["match_id"]]:
                m.update(status="live", winner=None, result=None, player_of_match=None)
            matches.append(m)
        done = {(b["match_id"], b["innings"], b["over"]) for b in balls}
        cur = {(b["match_id"], b["innings"], b["over"]) for b in balls[-1:]} if shown < len(self.balls) else set()
        fifty = [f for f in self.data["fifty"] if (f["match_id"], f["innings"], f["over"]) in done - cur]
        return {"matches": matches, "balls": balls, "fifty": fifty}


class ApiError(RuntimeError):
    pass


def _col(row, *names, what="row"):
    """row[name] for the first name the row has; a clear error naming what the API did send if it has none."""
    for n in names:
        if n in row:
            return row[n]
    raise ApiError(f"the API's {what} has no {' / '.join(names)} (it has: {', '.join(sorted(row)) or 'nothing'})")


def _int(v):
    return 0 if v in (None, "") else int(float(v))


def _bit(v):
    """SQL Server bits arrive as true / false; 1 / 0 and "1" / "true" work too."""
    return 1 if (not isinstance(v, str) and v is not None and v == 1) or str(v).strip().lower() in ("1", "true", "yes") else 0


def _txt(v):
    return re.sub(r"\s+", " ", "" if v is None else str(v)).strip()


class ApiSource:
    """The live season from the ISPL scoring API, which the scoring app sends every ball to.

    Settings (environment):
      ISPL_API_URL      the API's address, ending in /api (staging: http://staging.cricket-21.com/ISPL_API/api)
      ISPL_API_KEY      the X-API-Key the API expects
      ISPL_LIVE_SEASON  the season(s) to read: 4, or "4,5"
    The API's player ids are the ball feed's ids that Seasons 1-3 use, so a player's new matches join their old ones.

    Every refresh lists the season's matches (one call). A match is read again only when it needs to be:
      - started and not finished, or scheduled from yesterday to tomorrow: its innings totals every refresh, and
        the whole match when they change, or at least every LIVE_FULL seconds to pick up corrections
      - finished (a result is saved): totals every DONE seconds, the whole match at least every DONE_FULL seconds
      - not started and not due: totals every IDLE seconds
    If reading one match fails, it keeps what was read before and the error is logged once.
    """
    use_feed_ids = True
    LIVE_FULL, DONE, DONE_FULL, IDLE, TEAMS = 60, 120, 900, 300, 600

    def __init__(self, url=None, key=None, seasons=None, timeout=20, clock=time.time, today=datetime.date.today):
        self.url = (url or os.environ.get("ISPL_API_URL") or "").rstrip("/")
        self.key = key or os.environ.get("ISPL_API_KEY")
        if not self.url:
            raise SystemExit("Set ISPL_API_URL to the scoring API's address, ending in /api "
                             "(staging: http://staging.cricket-21.com/ISPL_API/api).")
        if not self.key:
            raise SystemExit("Set ISPL_API_KEY to the scoring API's key (sent as the X-API-Key header).")
        seasons = seasons or os.environ.get("ISPL_LIVE_SEASON", "4")
        self.seasons = [int(s) for s in (seasons if isinstance(seasons, (list, tuple)) else re.split(r"[,\s]+", str(seasons))) if str(s).strip()]
        self.timeout, self.clock, self.today = timeout, clock, today
        self.cache, self.errors = {}, {}  # match key -> what was last read; match key -> the last error logged
        self.teams, self.teams_at = {}, None
        self.squads, self.squads_at = [], None  # the live seasons' registered squads (the Player leaderboard's Squad filter)
        self.merged, self.merged_at = [], None  # player ids merged in the database (dbo.PlayerOldId), so Seasons 1-3 follow them
        self.calls = 0

    def _get(self, path):
        req = urllib.request.Request(self.url + path, headers={"X-API-Key": self.key, "Accept": "application/json"})
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise ApiError(f"GET {path}: {e.code} {e.read().decode('utf-8', 'replace')[:300]}") from None

    def fetch(self):
        now = self.clock()
        if self.teams_at is None or now - self.teams_at >= self.TEAMS:
            self.teams = {_col(t, "TeamId", what="team"): t for t in self._get("/teams")}
            self.teams_at = now
        out = {"matches": [], "balls": [], "fifty": [], "squads": self._squads(now), "merged": self._merged(now)}
        listed = set()
        for season in self.seasons:
            for row in self._get(f"/matches?seasonId={season}"):
                key = _col(row, "MatchKey", what="match list")
                listed.add(key)
                try:
                    self.cache[key] = self._refresh(key, row, self.cache.get(key), now)
                    self.errors.pop(key, None)
                except (ApiError, OSError, ValueError, KeyError, TypeError) as e:
                    msg = f"{type(e).__name__}: {e}"
                    if self.errors.get(key) != msg:
                        log.warning("%s: %s (keeping what was read before)", key, msg)
                        self.errors[key] = msg
                data = (self.cache.get(key) or {}).get("data")
                if data:
                    out["matches"].append(data["match"])
                    out["balls"] += data["balls"]
                    out["fifty"] += data["fifty"]
        for key in set(self.cache) - listed:
            del self.cache[key]
        return out

    def _merged(self, now):
        """The database's merged player ids (GET /players/merged), read as often as the teams; a failed read (an older
        API without it) keeps the last ones."""
        if self.merged_at is None or now - self.merged_at >= self.TEAMS:
            try:
                self.merged = [{"old": str(r["OldPlayerId"]), "new": str(r["PlayerId"]),
                                "name": _txt(r.get("DisplayName")) or _txt(r.get("PlayerName"))} for r in self._get("/players/merged")]
            except (ApiError, OSError, ValueError, KeyError) as e:
                log.warning("merged players: %s (keeping what was read before)", e)
            self.merged_at = now
        return self.merged

    def _squads(self, now):
        """Each live season's registered squads, read as often as the teams; a failed read keeps the last ones."""
        if self.squads_at is None or now - self.squads_at >= self.TEAMS:
            try:
                rows = []
                for season in self.seasons:
                    for r in self._get(f"/seasons/{season}/squads"):
                        rows.append({"season": season, "team": _txt(r.get("TeamId")), "team_name": _txt(r.get("TeamName")),
                                     "pid": r.get("PlayerId"), "name": _txt(r.get("DisplayName")) or _txt(r.get("PlayerName"))})
                self.squads, self.squads_at = rows, now
            except (ApiError, OSError, ValueError) as e:
                log.warning("season squads: %s (keeping what was read before)", e)
                self.squads_at = now
        return self.squads

    @staticmethod
    def _done(m):
        return any(_txt(m.get(k)) for k in ("WinnerId", "ResultType", "ResultText"))

    def _due(self, m):
        try:
            day = datetime.date.fromisoformat(str(m.get("MatchDate") or "")[:10])
        except ValueError:
            return False
        return abs((day - self.today()).days) <= 1

    def _refresh(self, key, row, c, now):
        done = self._done(row)
        if c is not None:
            every = self.DONE if done else 0 if (c["data"] or self._due(row)) else self.IDLE
            if now - c["probe_at"] < every:
                return c
        q = urllib.parse.quote(key, safe="")
        probe = self._get(f"/matches/{q}")  # the match and its innings totals: they change with every ball
        fp = json.dumps(probe, sort_keys=True, default=str)
        if not probe.get("innings"):
            return {"fp": fp, "probe_at": now, "full_at": now, "data": None}
        if c is not None and c["data"] and c["fp"] == fp and now - c["full_at"] < (self.DONE_FULL if done else self.LIVE_FULL):
            c["probe_at"] = now
            return c
        full = self._get(f"/matches/{q}/full")
        squads = self._get(f"/matches/{q}/squads")  # the same players with their display names
        return {"fp": fp, "probe_at": now, "full_at": now, "data": self._convert(row, full, squads)}

    @staticmethod
    def match_id(m, season):
        """The page's match id, as the master build makes it: "S4 12", "S4 Qualifier 1", "S4 Final"."""
        no = _txt(m.get("MatchNo"))
        if not no:
            no = re.sub(r"^M0*(\d+)$", r"\1", re.sub(rf"^S{season}-", "", _txt(m.get("MatchKey"))))
        no = re.sub(rf"^S{season}\s+", "", no)
        return f"S{season} {int(no) if no.isdigit() else no}"

    def _convert(self, row, full, squads):
        m = full.get("match") or row
        season = _int(_col(m, "SeasonId", what="match"))
        mid = self.match_id(m, season)
        listed = {row.get("Team1Id"): row.get("Team1Name"), row.get("Team2Id"): row.get("Team2Name")}
        tname = lambda code: _txt((self.teams.get(code) or {}).get("TeamName")) or _txt(listed.get(code)) or _txt(code)
        names, captain = {}, {}
        for s in (full.get("squads") or []) + (squads or []):  # /squads comes second: its DisplayName wins
            n = _txt(s.get("DisplayName")) or _txt(s.get("PlayerName"))
            if s.get("PlayerId") is not None and n:
                names[str(s["PlayerId"])] = n
            if _bit(s.get("IsCaptain")):
                captain[s.get("TeamId")] = s.get("PlayerId")
        pn = lambda pid: "" if pid in (None, 0, "0") else names.get(str(pid), "")
        ids = lambda pid: None if pid in (None, 0, "0", "") else pid

        balls, fifty, so = [], [], []
        done = self._done(m)
        for inn in full.get("innings") or []:
            n = _int(_col(inn, "InningsNo", what="innings"))
            sup = bool(_bit(inn.get("IsSuperOver")) or n > 2)
            bt, ft = _col(inn, "BattingTeamId", what="innings"), _col(inn, "BowlingTeamId", what="innings")
            overs = {_int(_col(o, "OverNo", what="over")): o for o in inn.get("overs") or []}
            rows = inn.get("balls") or []
            if rows and not any("IsFiftyFiftyOver" in x for x in list(overs.values()) + rows):
                cols = sorted(next(iter(overs.values()), {})) or sorted(rows[0])
                raise ApiError(f"innings {n}: no over flags (IsFiftyFiftyOver ...) in the over or ball rows; the over rows have: {', '.join(cols)}")
            beyond, ff, runs, wkts = collections.Counter(), {}, 0, 0
            for b in rows:
                ov = _int(_col(b, "OverNo", what="ball"))
                o = overs.get(ov, {})
                flag = lambda name: _bit(o[name] if name in o else b.get(name))
                bat, ext = _int(_col(b, "BatRuns", what="ball")), _int(b.get("ExtraRuns"))
                pen = _int(b["PenaltyRuns"]) if "PenaltyRuns" in b else max(0, _int(b.get("TotalRuns")) - bat - ext)
                ff[ov] = ff.get(ov) or flag("IsFiftyFiftyOver")
                beyond[ov] += pen
                runs, wkts = runs + bat + ext + pen, wkts + _bit(b.get("IsWicket"))
                sid, nid, wid = _col(b, "StrikerId", what="ball"), _col(b, "NonStrikerId", what="ball"), _col(b, "BowlerId", what="ball")
                balls.append({
                    "match_id": mid, "innings": n, "over": ov, "seq": _int(_col(b, "SeqNo", what="ball")),
                    "batting_team": tname(bt), "batting_team_id": bt, "bowling_team": tname(ft), "bowling_team_id": ft,
                    "striker": pn(sid), "striker_id": sid, "non_striker": pn(nid), "non_striker_id": nid, "bowler": pn(wid), "bowler_id": wid,
                    "bat_runs": bat, "extra_type": _txt(b.get("ExtraType")), "extra_runs": ext,
                    "is_legal": _bit(b["IsLegal"]) if "IsLegal" in b else None,
                    "is_four": _bit(b.get("IsFour")), "is_six": _bit(b.get("IsSix")), "is_street": _bit(b.get("IsStreetRun")),
                    "is_wicket": _bit(b.get("IsWicket")), "dismissal_type": _txt(b.get("DismissalType")),
                    "player_out": pn(b.get("PlayerOutId")), "player_out_id": ids(b.get("PlayerOutId")),
                    "fielder": pn(b.get("FielderId")), "fielder_id": ids(b.get("FielderId")),
                    "powerplay": flag("IsBowlingPowerplay") or flag("IsBattingPowerplay"),
                    "tape_ball": flag("IsTapeBallOver"), "fifty_over": ff[ov], "is_super_over": int(sup)})
            if sup:
                so.append((bt, runs, wkts))
                continue
            # a 50-50 over counts once its bonus or penalty is saved. Penalty runs, and an adjustment saved on any
            # other over (Season 3 match 28 has 5 such runs), count for the team only.
            for ov in sorted(set(overs) | set(beyond)):
                o, pen = overs.get(ov, {}), beyond[ov]
                adj = None if o.get("AdjustmentRuns") in (None, "") else _int(o["AdjustmentRuns"])
                if adj is None and done and ff.get(ov):
                    adj = 0  # a finished match's 50-50 over with nothing saved: no bonus or penalty
                if (ff.get(ov) or _bit(o.get("IsFiftyFiftyOver"))) and adj is not None:
                    fifty.append({"match_id": mid, "innings": n, "over": ov, "won": adj > 0, "adj": adj, "team_adj": adj + pen, "fifty_over": True})
                elif pen or adj:
                    fifty.append({"match_id": mid, "innings": n, "over": ov, "won": False, "adj": 0, "team_adj": pen + (adj or 0), "fifty_over": False})

        winner = _txt(m.get("WinnerId"))
        if done and not winner and len(so) == 2 and so[0][1] != so[1][1]:
            winner = max(so, key=lambda t: t[1])[0]  # a super-over match saved without a winner, as the master build reads it
        result = _txt(m.get("ResultText"))
        if done and not result:
            rt, margin = _txt(m.get("ResultType")), _int(m.get("WinMargin"))
            unit = {"runs": "run", "wickets": "wicket"}.get(rt.lower())
            result = f"{tname(winner)} won by {margin} {unit}{'s' if margin != 1 else ''}" if (unit and winner and margin) else rt
        t1, t2, mom = m.get("Team1Id"), m.get("Team2Id"), m.get("ManOfMatchId")
        match = {"match_id": mid, "season": season, "stage": _txt(m.get("Stage")) or "League", "date": str(m.get("MatchDate") or "")[:10],
                 "venue": _txt(row.get("VenueName")), "team_1": tname(t1), "team_1_id": t1, "team_2": tname(t2), "team_2_id": t2,
                 "status": "completed" if done else "live", "winner": tname(winner) if winner else "", "winner_id": winner or None,
                 "result": result, "super_over": ", ".join(f"{tname(t)} {r}/{w}" for t, r, w in so) or None,
                 "captain_1": pn(captain.get(t1)), "captain_1_id": ids(captain.get(t1)),
                 "captain_2": pn(captain.get(t2)), "captain_2_id": ids(captain.get(t2)),
                 "player_of_match": pn(mom), "player_of_match_id": ids(mom)}
        # each batter's stored batting order (MatchSquad.BattingOrder), for the Player leaderboard's batting position
        order, seen = [], set()
        for s in (full.get("squads") or []) + (squads or []):
            pid = s.get("PlayerId")
            if pid is None or pid in seen or not _bit(s.get("DidBat")) or not _int(s.get("BattingOrder")):
                continue
            seen.add(pid)
            order.append({"pid": pid, "name": pn(pid), "team": _txt(s.get("TeamId")), "bo": _int(s.get("BattingOrder"))})
        match["batting_order"] = order
        # the player marked as wicketkeeper for each side (MatchSquad.IsWicketKeeper), for the "Fielded as" filter
        keep = {(s["PlayerId"], _txt(s.get("TeamId"))) for s in (full.get("squads") or []) + (squads or [])
                if s.get("PlayerId") is not None and _bit(s.get("IsWicketKeeper"))}
        match["keepers"] = [{"pid": pid, "name": pn(pid), "team": t} for pid, t in sorted(keep)]
        match["played"] = [{"pid": pid, "name": pn(pid), "team": t} for pid, t in self._played(full)]
        return {"match": match, "balls": balls, "fifty": fifty}

    @staticmethod
    def _played(full):
        """Who played, as (player, team), whether or not they have figures: each side's first 11 in the squad order, and
        everyone in an Impact swap. The score app lists the batters first, then the rest of the XI, then the players who
        weren't used, so an Impact Player who bats pushes a starter below 11th: Impact Players don't use up one of the 11.
        A player whose first swap of the match takes them off started it; one whose first swap brings them on didn't."""
        first = {}
        swaps = sorted(full.get("impactSubs") or [], key=lambda x: (_int(x.get("InningsNo")), _int(x.get("AfterBalls"))))
        for x in swaps:
            first.setdefault(x.get("PlayerOutId"), "off")
            first.setdefault(x.get("PlayerInId"), "on")
        out, xi = [], collections.Counter()
        for s in sorted(full.get("squads") or [], key=lambda s: _int(s.get("BattingOrder")) or 999):
            pid, t = s.get("PlayerId"), _txt(s.get("TeamId"))
            if pid is None:
                continue
            if first.get(pid) != "on":
                xi[t] += 1
                if xi[t] > 11 and pid not in first:
                    continue
            out.append((pid, t))
        return sorted(out)


class DatabaseSource:
    """Reads the live season from the scoring database. The connection string comes from the server's
    environment (ISPL_DB_URL), never from code. Fill in the three queries below so that each returns the
    columns README.md lists, with the same names (alias them in SQL: `SELECT x AS striker ...`)."""
    use_feed_ids = os.environ.get("ISPL_DB_IDS_MATCH_HISTORY") == "1"

    MATCHES_SQL = """-- one row per match of the live season(s)
-- SELECT ... AS match_id, ... AS season, ... AS stage, ... AS date, ... AS venue, ... AS team_1, ... AS team_2,
--        ... AS status, ... AS winner, ... AS result, ... AS super_over, ... AS captain_1, ... AS captain_2,
--        ... AS player_of_match FROM ... WHERE season = %(season)s"""
    BALLS_SQL = """-- one row per ball bowled, including wides and no-balls
-- SELECT ... AS match_id, ... AS innings, ... AS over, ... AS seq, ... AS batting_team, ... AS bowling_team,
--        ... AS striker, ... AS striker_id, ... AS non_striker, ... AS non_striker_id, ... AS bowler, ... AS bowler_id,
--        ... AS bat_runs, ... AS extra_type, ... AS extra_runs, ... AS is_legal, ... AS is_four, ... AS is_six,
--        ... AS is_street, ... AS is_wicket, ... AS dismissal_type, ... AS player_out, ... AS fielder,
--        ... AS powerplay, ... AS tape_ball, ... AS fifty_over, ... AS is_super_over FROM ... WHERE season = %(season)s"""
    FIFTY_SQL = """-- one row per 50-50 (Double trouble) over once it is complete
-- SELECT ... AS match_id, ... AS innings, ... AS over, ... AS won, ... AS adj FROM ... WHERE season = %(season)s"""

    def __init__(self, url=None, season=None):
        self.url = url or os.environ.get("ISPL_DB_URL")
        self.season = int(season or os.environ.get("ISPL_LIVE_SEASON", "4"))
        if not self.url:
            raise SystemExit("Set ISPL_DB_URL on the server (the scoring database's read-only connection string).")

    def _query(self, sql):
        raise NotImplementedError("Connect with your database's driver (psycopg, mysqlclient, pyodbc ...) and run `sql` "
                                  "with {'season': self.season}, returning a list of dicts.")

    def fetch(self):
        return {"matches": self._query(self.MATCHES_SQL), "balls": self._query(self.BALLS_SQL), "fifty": self._query(self.FIFTY_SQL)}
