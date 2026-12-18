"""Rebuild server/keepers.json: who was marked as wicketkeeper for each side in Seasons 1-3 (dbo.MatchSquad.IsWicketKeeper),
read from the scoring database, for the Player leaderboard's "Fielded as" filter (wicketkeeper / fielder).

    python tools/keepers.py [--server localhost]      (Windows sign-in to SQL Server, through sqlcmd)

The live season's keepers come straight from each match's squads while the service runs; this file is only for the
seasons built from the master workbook. It also puts the same marks into data.json, for the page that works without
the service, so run it again after build_from_master.py. Re-run it too if a keeper is corrected in the database.
Sides with nobody marked are listed: their catches are in neither the wicketkeepers' nor the fielders' figures."""
import json, pathlib, re, subprocess, sys

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import transform  # noqa: E402

server = sys.argv[sys.argv.index("--server") + 1] if "--server" in sys.argv else "localhost"
SQL = """SET NOCOUNT ON;
SELECT m.SeasonId, ISNULL(m.MatchNo, m.MatchKey), s.TeamId, MAX(CASE WHEN s.IsWicketKeeper = 1 THEN s.PlayerId ELSE 0 END),
       SUM(CASE WHEN s.IsWicketKeeper = 1 THEN 1 ELSE 0 END)
FROM dbo.MatchSquad s JOIN dbo.[Match] m ON m.MatchKey = s.MatchKey
WHERE m.SeasonId IN (1, 2, 3)
GROUP BY m.SeasonId, ISNULL(m.MatchNo, m.MatchKey), s.TeamId;"""
out = subprocess.run(["sqlcmd", "-S", server, "-E", "-d", "ISPL", "-b", "-W", "-h", "-1", "-s", "\t", "-Q", SQL],
                     capture_output=True, text=True, check=True).stdout
rows, none = [], []
for line in out.splitlines():
    f = line.strip().split("\t")
    if len(f) != 5:
        continue
    s, mno, team, pid, n = int(f[0]), f[1].strip(), f[2].strip(), int(f[3]), int(f[4])
    mid = f"S{s} " + re.sub(rf"^S{s}[\s-]+", "", mno)
    if n > 1:
        sys.exit(f"{mid} {team}: {n} keepers marked; correct the database first")
    rows.append([mid, team, pid]) if n else none.append(f"{mid} {team}")
src = {"about": "Seasons 1-3: the player marked as wicketkeeper for each side (dbo.MatchSquad.IsWicketKeeper), by the leaderboard's "
                "match id, the team's code and the player's id. Made with tools/keepers.py.",
       "cols": ["match", "team", "player_id"], "rows": sorted(rows)}
(HERE / "keepers.json").write_text(json.dumps(src, separators=(",", ":")), encoding="utf-8")

# the same marks in data.json, and a check that every one finds its match, team and player
meta = json.loads((HERE / "history_meta.json").read_text(encoding="utf-8"))
p = HERE.parent / "data.json"
d = json.loads(p.read_text(encoding="utf-8"))
transform._add_keepers(d, None, {**meta, "keepers": src})
p.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
print(f"{len(rows)} keepers; {len(d['wkp']['rows'])} matched to the leaderboard's matches and players")
print(f"{len(none)} sides with no keeper marked: {', '.join(sorted(none))}")
