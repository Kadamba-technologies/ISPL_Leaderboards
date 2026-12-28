"""Rebuild server/played.json: Seasons 1-3 players who were in the lineup but have no figures in the match (didn't bat, bowl
or make a dismissal), so the leaderboard counts the match for them. Read from the scoring database (dbo.MatchSquad):
batting order 11 or below, TookPart = 0. (Anyone who took part is counted from the match figures.)
Also its substitute fielders: listed below 11th with a dismissal but no batting or bowling. The match isn't counted for them.

    python tools/played.py [--server localhost]      (Windows sign-in to SQL Server, through sqlcmd)

The live season's come from each match's squads and Impact swaps while the service runs. This also puts the rows into
data.json, for the page that works without the service, so run it again after build_from_master.py."""
import json, pathlib, re, subprocess, sys

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import transform  # noqa: E402

server = sys.argv[sys.argv.index("--server") + 1] if "--server" in sys.argv else "localhost"
SQL = """SET NOCOUNT ON;
SELECT m.SeasonId, ISNULL(m.MatchNo, m.MatchKey), s.TeamId, s.PlayerId, ISNULL(p.DisplayName, p.PlayerName), 1 * s.TookPart
FROM dbo.MatchSquad s JOIN dbo.[Match] m ON m.MatchKey = s.MatchKey JOIN dbo.Player p ON p.PlayerId = s.PlayerId
WHERE m.SeasonId IN (1, 2, 3) 
  AND ((s.TookPart = 0 AND s.BattingOrder <= 11) OR (s.DidField = 1 AND s.DidBat = 0 AND s.DidBowl = 0 AND s.BattingOrder > 11));"""
out = subprocess.run(["sqlcmd", "-S", server, "-E", "-d", "ISPL", "-b", "-W", "-h", "-1", "-s", "\t", "-Q", SQL],
                     capture_output=True, text=True, check=True).stdout
rows, subs = [], []
for line in out.splitlines():
    f = line.strip().split("\t")
    if len(f) == 6:
        s, mno = int(f[0]), f[1].strip()
        mid = f"S{s} " + re.sub(rf"^S{s}[\s-]+", "", mno)
        if int(f[5]):
            subs.append([mid, int(f[3])])
        else:
            rows.append([mid, f[2].strip(), int(f[3]), f[4].strip()])
src = {"about": "Seasons 1-3: players in the lineup (dbo.MatchSquad, batting order 11 or below) with no figures in the match, by "
                "the leaderboard's match id, the team's code, the player's id and name. Made with tools/played.py.",
       "cols": ["match", "team", "player_id", "player"], "rows": sorted(rows),
       "about_subs": "Substitute fielders, by match id and player id: a dismissal only, listed below 11th. The match isn't counted for them.",
       "subs": sorted(subs)}
(HERE / "played.json").write_text(json.dumps(src, separators=(",", ":")), encoding="utf-8")

# the same rows in data.json, and a check that every one finds its match, team and player
meta = json.loads((HERE / "history_meta.json").read_text(encoding="utf-8"))
p = HERE.parent / "data.json"
d = json.loads(p.read_text(encoding="utf-8"))
transform._add_played(d, transform._Names(d, meta, False), {**meta, "played": src})
p.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
new = sorted({r[3] for r in src["rows"] if str(r[2]) not in meta["feed_id"]})
print(f"{len(rows)} lineup places with no figures; {len(d['xi']['rows'])} matched to the leaderboard's matches and players")
print(f"{len(subs)} substitute fielders; {len(d['subf']['rows'])} matched")
print("players with no figures in any match, added:", ", ".join(new) or "none")
