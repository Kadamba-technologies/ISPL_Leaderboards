"""Rebuild server/over_totals.json: every Seasons 1-3 over's full total for the batting side (off the bat plus every
extra: wides, no balls, byes, leg byes), read from the scoring database, for the Records page's team over records
("Most runs in an over", each team's biggest over). Seasons 1-3's history.json only has the bowlers' runs per over,
which leave out byes and leg byes.

    python tools/over_totals.py [--server localhost]      (Windows sign-in to SQL Server, through sqlcmd)

The live season's overs come straight from the balls while the service runs; this file is only for the seasons
built from the master workbook. Super overs are left out, as everywhere else on the page. Re-run it if Seasons 1-3's
balls are corrected in the database. It checks every over against history.json's bowler runs plus the byes."""
import json, pathlib, re, subprocess, sys

HERE = pathlib.Path(__file__).resolve().parents[1]
server = sys.argv[sys.argv.index("--server") + 1] if "--server" in sys.argv else "localhost"
SQL = """SET NOCOUNT ON;
SELECT m.SeasonId, ISNULL(m.MatchNo, m.MatchKey), i.BattingTeamId, d.OverNo,
       SUM(d.BatRuns + d.ExtraRuns), SUM(CASE WHEN d.IsLegal = 1 THEN 1 ELSE 0 END),
       SUM(CASE WHEN d.IsWicket = 1 AND ISNULL(d.DismissalType, '') NOT IN ('Retired', 'Retired hurt') THEN 1 ELSE 0 END),
       SUM(d.ExtraRuns), SUM(CASE WHEN d.ExtraType IN ('b', 'lb') THEN d.ExtraRuns ELSE 0 END),
       SUM(CASE WHEN d.IsSix = 1 THEN 1 ELSE 0 END), SUM(CASE WHEN d.IsStreetRun = 1 THEN d.BatRuns ELSE 0 END)
FROM dbo.Delivery d
JOIN dbo.Innings i ON i.MatchKey = d.MatchKey AND i.InningsNo = d.InningsNo
JOIN dbo.[Match] m ON m.MatchKey = d.MatchKey
WHERE m.SeasonId IN (1, 2, 3) AND i.IsSuperOver = 0
GROUP BY m.SeasonId, ISNULL(m.MatchNo, m.MatchKey), i.BattingTeamId, d.OverNo;"""
out = subprocess.run(["sqlcmd", "-S", server, "-E", "-d", "ISPL", "-b", "-W", "-h", "-1", "-s", "\t", "-Q", SQL],
                     capture_output=True, text=True, check=True).stdout
rows, byes = [], {}
for line in out.splitlines():
    f = line.strip().split("\t")
    if len(f) != 11:
        continue
    s, mno, team, over = int(f[0]), f[1].strip(), f[2].strip(), int(f[3])
    mid = f"S{s} " + re.sub(rf"^S{s}[\s-]+", "", mno)
    ru, bb, wk, ex, by, s6, stc = (int(x) for x in f[4:])
    rows.append([mid, team, over, ru, bb, wk, ex, s6, stc])
    byes[(mid, team, over)] = by

# check: each over's total = the bowlers' runs in history.json (wov) + the byes and leg byes
h = json.loads((HERE / "history.json").read_text(encoding="utf-8"))
mid_of = {i: m["id"] for i, m in enumerate(h["matches"])}
code = [t[0] for t in h["teams"]]
side = {}  # (match id, bowling team) -> batting team, from the matches
for i, m in enumerate(h["matches"]):
    side[(m["id"], code[m["a"]])], side[(m["id"], code[m["b"]])] = code[m["b"]], code[m["a"]]
bowled = {}
c = h["wov"]["cols"]
for r in h["wov"]["rows"]:
    r = dict(zip(c, r))
    mid = mid_of[r["m"]]
    k = (mid, side.get((mid, code[r["t"]])), r["o"])
    bowled[k] = bowled.get(k, 0) + r["rc"]
have = {(r[0], r[1], r[2]): r[3] for r in rows}
off = [(k, have.get(k), bowled.get(k, 0) + byes.get(k, 0)) for k in sorted(set(have) | set(bowled))
       if have.get(k) != bowled.get(k, 0) + byes.get(k, 0)]
unknown = sorted({r[0] for r in rows} - set(mid_of.values()))
print(f"{len(rows)} overs; {len(have) - len(off)} agree with history.json's bowler runs + byes; {len(off)} differ")
for k, a, b in off[:15]:
    print("  differs:", k, "database", a, "history + byes", b)
if unknown:
    print("  match ids history.json doesn't have:", unknown)
(HERE / "over_totals.json").write_text(json.dumps({
    "about": "Seasons 1-3: each over's full total for the batting side (bat runs + all extras), by the leaderboard's match id, "
             "the batting team's code and the over. Made with tools/over_totals.py.",
    "cols": ["match", "team", "o", "ru", "bb", "wk", "ex", "s6", "stc"], "rows": sorted(rows)}, separators=(",", ":")),
    encoding="utf-8")
print(f"written to {HERE / 'over_totals.json'}")
