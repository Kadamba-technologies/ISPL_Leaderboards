# ISPL Analytics

Leaderboards, results and records for the Indian Street Premier League. Seasons 1–3 are built into the page;
the live season (S4 onwards) is read from the ISPL scoring API while matches are played.

| Path | What it is |
|---|---|
| `server/` | The web service that runs in production: the page, `/api/data`, `/api/version`, `/healthz`. Details in `server/README.md` |
| `Dockerfile` | The container Coolify builds and runs |
| `build_from_master.py` | Rebuilds Seasons 1–3 (`server/history.json`, `server/history_meta.json`, `server/index.html`) from the master workbook |
| `ISPL Analytics.html` | The offline version: Seasons 1–3 only, opens straight from the file |

## Deploying on Coolify

1. **New resource** → this repository → build pack **Dockerfile** (the `Dockerfile` at the repository root).
2. **Port:** `8080` (Ports Exposes). Add your domain; Coolify's proxy gives it HTTPS.
3. **Environment variables:**

   | Variable | Value |
   |---|---|
   | `ISPL_API_URL` | `http://staging.cricket-21.com/ISPL_API/api` (or the production API, ending in `/api`) |
   | `ISPL_API_KEY` | The scoring API's key. Mark it as a secret. Never commit it |
   | `ISPL_LIVE_SEASON` | `4` (the default; `4,5` reads two seasons) |

   `ISPL_SOURCE=api` and the port are already set in the image.
4. **Health check:** leave Coolify's health check **off**. Coolify's check runs curl or wget, which this image
   does not have; the image has its own (`HEALTHCHECK` in the `Dockerfile`, on `/healthz`), which Docker and
   Coolify use. `/healthz` returns `200` as soon as Seasons 1–3 are loaded, a second or two after start, even if
   the API is slow or down; its `error` field shows the last API problem.
5. Deploy. The log should show `ISPL Analytics on http://0.0.0.0:8080 (source: api)`,
   `version 1: Seasons 1-3 ready`, and then one `version N: … live-season matches` line per change.

To update Seasons 1–3, run `build_from_master.py` (see `server/README.md`), commit the three rewritten files in
`server/`, and redeploy.

## Running it locally

```powershell
cd server
python service.py --source api --port 8080
```

with `ISPL_API_URL` and `ISPL_API_KEY` set in the environment. Keep the key in `server/ispl.env` (git-ignored),
never in code.
