# ISPL Analytics, self-hosted with live data

The ISPL Analytics page served from your own server. Seasons 1–3 come from the ISPL database (built once by `build_from_api.py`);
the live season comes from the ISPL scoring API (which the scoring app sends every ball to) and updates while
a match is played.

```
ISPL scoring API ──► service.py ──► the page in each viewer's browser
 (X-API-Key)          every few seconds: reads the live season,     asks /api/version every 4 s during a live
                      applies the same rules as the Excel build,    match (every minute otherwise) and reloads
                      adds it after Seasons 1–3                     /api/data when something changed
```

Python 3.11 or later, standard library only (a database driver only if you read a database directly).
Seasons 1–3 are built from the ISPL database (see "Updating Seasons 1–3"); the table above shows the live season.

## Files

| File | What it is |
|---|---|
| `service.py` | The web service: serves the page, `/api/data`, `/api/version` and `/healthz` |
| `transform.py` | Turns live balls into the rows the page reads, with the same rules as the Excel build |
| `sources.py` | Where live data comes from: `ApiSource` (the scoring API), `DatabaseSource` (a database read directly; to finish), `ReplaySource` (testing), `NoSource` |
| `index.html` | The page (written by the Excel build) |
| `history.json` | Seasons 1–3 (written by `../build_from_api.py` from the ISPL database) |
| `history_meta.json` | Name maps keyed by PlayerId, so live players reach their earlier seasons (written with `history.json`) |
| `played.json` | Seasons 1–3's lineup players with no figures in a match, so it still counts as played, and substitute fielders, for whom it doesn't (written by `tools/played.py`, which also adds them to `../data.json`: run it after a rebuild) |
| `keepers.json` | Seasons 1–3's marked wicketkeepers, for the "Fielded as" filter (written by `tools/keepers.py`, which also adds them to `../data.json`: run it after a rebuild) |
| `tools/make_replay.py` | Testing: turns Season 3 matches into a pretend live season (`replay.json`) |
| `tools/check_transform.py` | Testing: checks the live converter against the Excel build's Season 3 |
| `tools/check_api_source.py` | Checks the API source: reads a season the history holds through the API and compares every row |
| `tools/mock_api.py` | Testing: a stand-in for the scoring API, serving the master workbook's matches in the API's shapes |

## Run it

```
python service.py                                  # Seasons 1-3 only
python service.py --source api --port 8080         # the ISPL scoring API (needs ISPL_API_URL and ISPL_API_KEY)
python service.py --source replay --port 8080      # pretend-live replay of Season 3 as Season 4
python service.py --source database --port 8080    # a scoring database read directly (after DatabaseSource is finished)
```

Start it with plain `python` from this folder, not `python -I`: `-I` stops Python finding `sources.py` and `transform.py`.

Settings can also come from the environment:

| Setting | Meaning |
|---|---|
| `ISPL_SOURCE` | `none`, `api`, `replay` or `database` |
| `ISPL_API_URL` | The scoring API's address, ending in `/api`. Staging: `http://staging.cricket-21.com/ISPL_API/api` |
| `ISPL_API_KEY` | The scoring API's key (sent as `X-API-Key`). Keep it in the environment file, never in code |
| `ISPL_PORT`, `ISPL_HOST` | Where the service listens (default `0.0.0.0:8080`) |
| `ISPL_POLL_SECONDS` | How often it checks the source (default 3) |
| `ISPL_DB_URL` | The scoring database's read-only connection string |
| `ISPL_LIVE_SEASON` | The season the API or database supplies (default 4); `4,5` reads two |
| `ISPL_DB_IDS_MATCH_HISTORY` | `1` only if the database's player ids are the ball feed ids used in Seasons 1–3 |

Put it behind your web server (nginx, IIS, Caddy) for HTTPS. Point a health check at `/healthz`: it returns
`200` with the last refresh, or `503` before the first one.

Example systemd unit:

```
[Service]
WorkingDirectory=/opt/ispl-analytics/server
Environment=ISPL_SOURCE=api ISPL_PORT=8080 ISPL_LIVE_SEASON=4
EnvironmentFile=/etc/ispl-analytics.env      # holds ISPL_API_URL=... and ISPL_API_KEY=..., readable by the service user only
ExecStart=/usr/bin/python3 service.py
Restart=always
```

## Updating Seasons 1–3

Seasons 1–3 come from the ISPL database, read once through the scoring API with the same reader and converter
as the live season. Run this whenever the finished seasons change in the database (a player merged, a name or a
score corrected), with `ISPL_API_URL` and `ISPL_API_KEY` set:

```
python -I ../build_from_api.py
```

It rewrites `history.json` and `history_meta.json` here (and `../data.json`, `../ISPL Analytics.html`). Players are
the database's players, one per PlayerId, named by their DisplayName; the name map is keyed by PlayerId, so the
live season joins each player's earlier seasons by id. It writes nothing if a match can't be read or has no result.
Season 1's 50-50 overs show the official adjustment (`AdjustmentRuns`), not the 50-50 sheet's figure.

The older build from the master workbook still works, on any machine with pandas and openpyxl:

```
python -I ../build_from_master.py "../../ISPL_DB_Master_Tables.xlsx"
```

It rewrites `history.json`, `history_meta.json` and `index.html` here. Copy those three files to the server.
The service notices a new `history.json` within a few seconds; it doesn't need a restart.

If the Excel itself ever holds the live season (for example, Season 4 once it is over), the Excel wins.
The service then ignores that season from the API or database, so nothing is counted twice, and logs it.

## The ISPL scoring API (`ApiSource`)

The scoring app sends each ball to the API, which stores it in the ISPL database. `ApiSource` reads it back:

| Call | Used for |
|---|---|
| `GET /api/teams` | Team names (every 10 minutes) |
| `GET /api/matches?seasonId=4` | The season's matches and whether a result is saved (every refresh) |
| `GET /api/matches/{key}` | The innings totals: when they change, the match is read again |
| `GET /api/matches/{key}/full` | Over flags, 50-50 adjustments and every ball |
| `GET /api/matches/{key}/squads` | Display names and captains |

How often a match is read:
- **Being played** (started with no result saved, or scheduled from yesterday to tomorrow): totals every refresh,
  the whole match when they change, and at least every minute to pick up corrections that leave the totals alone.
- **Finished:** totals every 2 minutes, the whole match at least every 15 minutes.
- **Not started:** totals every 5 minutes.

During a live match that's about two small calls every 3 seconds, plus two larger ones after each ball. If reading
one match fails, the page keeps what it last had for that match and the service logs the error once.

How the API's data is counted:
- Player ids are the ball feed's ids that Seasons 1–3 use, so a player's Season 4 matches join their earlier ones.
  A new player whose name an existing player already has gets the team's code after the name, as the master
  does ("Sunil Kumar (TOK)").
- A match with no result saved is live: it counts in player figures, not in results or the points table.
- A 50-50 over's bonus or penalty counts once the scorer saves it (the adjustment call), at the over's end.
  Penalty runs, and an adjustment saved on any other over, count for the team only.
- A batter at the non-striker's end who never faces a ball gets a 0 not out innings, as on the scorecard.
- Fielder `0` (Unknown Player) credits no one with the catch or run-out.

To check the source, read a season the history already holds through it and compare every row:

```
python -I tools/check_api_source.py --season 3        # ISPL_API_URL and ISPL_API_KEY from the environment
```

Without the real API, `tools/mock_api.py` serves the master workbook in the API's shapes. Seasons 2 and 3 match
the build in every row; Season 1 can't, because its feed put some 50-50 runs inside the balls. It can also replay a
match ball by ball as a pretend Season 4, for the service and the page:

```
python -I tools/mock_api.py "../../ISPL_DB_Master_Tables.xlsx" --season 3 --as-season 4 --live S4-M05 --balls 6 --every 6
```

## What the connector supplies (a database read directly)

`DatabaseSource.fetch()` returns three lists of plain dicts. Write the three queries in `sources.py` so each
returns these column names (alias them in SQL: `SELECT x AS striker`). Then fill in `_query()` with
your database's driver.

### `matches`: one row per match of the live season

| Field | Type | Notes |
|---|---|---|
| `match_id` | text | Unique, e.g. `S4 12`, `S4 Qualifier 1`, `S4 Final` |
| `season` | int | 4 |
| `stage` | text | `League`, `Qualifier 1`, `Eliminator`, `Qualifier 2`, `Final` … |
| `date` | text | `YYYY-MM-DD` |
| `venue` | text | |
| `team_1`, `team_2` | text | Full team names. `team_1` bats first, if known before the toss |
| `status` | text | `live` while being played, `completed` once over |
| `winner` | text | Full team name, when completed; empty for no result |
| `result` | text | e.g. `Chennai Singams won by 29 runs` |
| `super_over` | text | Optional, e.g. `BLR 14/1, MUM 9/2` |
| `captain_1`, `captain_2` | text | Captains of `team_1` and `team_2` |
| `player_of_match` | text | When completed |

A match appears on the page from its first ball. A match that isn't completed counts in player figures but
not in results, the points table or head to head.

### `balls`: one row per ball bowled, wides and no-balls included

| Field | Type | Notes |
|---|---|---|
| `match_id`, `innings`, `over`, `seq` | text, int, int, int | `over` 1–10; `seq` orders the balls within an innings |
| `batting_team`, `bowling_team` | text | Full team names |
| `striker`, `non_striker`, `bowler` | text | Player names as scored |
| `striker_id`, `non_striker_id`, `bowler_id` | int or text | The scoring system's player ids |
| `bat_runs` | int | Runs off the bat, a street 9 included |
| `extra_type` | text | `wd`, `nb`, `b`, `lb` or empty |
| `extra_runs` | int | |
| `is_legal` | bool | Counts as one of the six. If missing: not a wide or a no-ball |
| `is_four`, `is_six`, `is_street` | bool | `is_street` is a 9 into the crowd |
| `is_wicket` | bool | Retirements too (they aren't counted as wickets) |
| `dismissal_type` | text | `Caught`, `Caught & bowled`, `Bowled`, `LBW`, `Run out`, `Stumped`, `Hit wicket`, `Retired` … |
| `player_out` | text | Who was out (the non-striker can be run out) |
| `fielder` | text | Catcher, run-out fielder or keeper; a substitute as `(sub M Vaity)` works |
| `powerplay` | bool | Overs 1–2 and the nominated batting powerplay over |
| `tape_ball` | bool | A tape-ball over |
| `fifty_over` | bool | The 50-50 (Double trouble) over |
| `is_super_over` | bool | Super overs are left out of the figures |

### `fifty`: one row per 50-50 over, once it is complete

| Field | Type | Notes |
|---|---|---|
| `match_id`, `innings`, `over` | text, int, int | |
| `won` | bool | The batting side met its target |
| `adj` | int | Runs added (bonus, positive) or taken off (penalty, negative); half the over's runs |
| `fifty_over` | bool, optional | Leave out (or true) for a 50-50 over. False for any other team-only adjustment, such as 5 penalty runs: it counts in the team's total but isn't listed as a Double trouble over |
| `team_adj` | int, optional | Leave out normally. When the balls' runs already include the bonus or penalty (Season 1's feed did), the runs the team's total still needs for this over; `adj` is then only what's shown |

### Rules the converter applies (the same as the Excel build)

- Wides aren't balls faced.
- Byes and leg byes aren't charged to the bowler.
- Run-outs and retirements aren't the bowler's wickets. "Retired out" is a team wicket (as in the official scores); "retired" and "retired hurt" aren't.
- A caught-and-bowled is the bowler's catch.
- A 50-50 bonus or penalty counts for the team only, never for a batter or bowler.
- Partnerships run from one fall of wicket to the next and count legal balls.

### Names

- **Teams:** spellings the ball feed used ("Tiigers Of Kolkata") map to the official names. A new franchise
  gets a code from its city (Lucknow → LUC) and a colour of its own, and the service logs it.
- **Players:** a player reaches their Seasons 1–3 record through their name, a known alternative spelling, or,
  with `ISPL_DB_IDS_MATCH_HISTORY=1`, their id. Hand-typed names (fielders, captains, Player of the match) are
  also matched to the closest name among that team's players. Anyone not found becomes a new player, and the
  service logs the name, so a spelling can be fixed at the source.

## Testing without the database

```
python -I tools/make_replay.py "../../ISPL_Data_Final.xlsx"     # needs pandas, run once
python -I tools/check_transform.py                               # converter v Excel build, Season 3
python service.py --source replay --replay-balls 12 --replay-every 2
```

Results of `check_transform.py` on 2 December 2026, for all 44 Season 3 matches:
- **Exact match:** batting, bowling and team figures for Powerplay, Tape ball and Double trouble; fielding;
  batter v bowler; over-by-over rows; Overall batting; 50-50 overs.
- **Not exact, as expected:**
  - Overall bowling and team wickets in 15 innings. The official scorecards and the ball feed differ there:
    wides, and a retirement counted as a wicket.
  - Partnerships match exactly in 29 of 44 matches. 12 of the other 15 are those same matches.

A full season recalculates in under a second.
