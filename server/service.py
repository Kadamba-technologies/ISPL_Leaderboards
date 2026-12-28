"""ISPL Analytics on your own server: the page, plus Seasons 1-3 from the Excel build and the live season
from the scoring database, refreshed every few seconds. Python 3.11+, standard library only (the database
driver is the one extra package, chosen by DatabaseSource).

  python service.py                      history only
  ISPL_SOURCE=replay python service.py   replays replay.json as if live (testing)
  ISPL_SOURCE=api python service.py      the ISPL scoring API (see sources.ApiSource)
  ISPL_SOURCE=database python service.py a scoring database read directly (see sources.DatabaseSource)

Settings (environment): ISPL_PORT (8080), ISPL_HOST (0.0.0.0), ISPL_POLL_SECONDS (3), ISPL_SOURCE,
ISPL_API_URL, ISPL_API_KEY, ISPL_DB_URL, ISPL_LIVE_SEASON (4), ISPL_REPLAY_BALLS_PER_STEP (6), ISPL_REPLAY_STEP_SECONDS (3).

  GET /              the page
  GET /api/data      everything the page shows (JSON, gzip when asked for, ETag)
  GET /api/version   {"version", "live", "updated"}: the page polls this and reloads /api/data on a change
  GET /healthz       "ok" plus the last refresh, for monitoring
  POST /api/refresh  read every match again now (after a correction in the database); at most once every 30 seconds
"""
import gzip
import hashlib
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import sources
import transform

HERE = Path(__file__).resolve().parent
log = logging.getLogger("ispl")


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.version, self.live, self.updated, self.error = 0, False, None, None
        self.body = self.gz = b"{}"
        self.etag = '"0"'
        self.fingerprint = None
        self.report = {}
        self.wake = threading.Event()  # POST /api/refresh: read everything again now
        self.forced_at = 0.0

    def publish(self, data, fingerprint):
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with self.lock:
            self.version += 1
            self.body, self.gz = body, gzip.compress(body, 6)
            self.etag = '"%s"' % hashlib.sha1(body).hexdigest()[:16]
            self.live = bool(data.get("live", {}).get("live_matches"))
            self.updated = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.fingerprint, self.report = fingerprint, data.get("live", {})


STATE = State()


def load_json(name):
    with open(HERE / name, encoding="utf-8") as f:
        return json.load(f)


def load_meta():
    """history_meta.json, with Seasons 1-3's stored batting orders (batting_order.json), full over totals
    (over_totals.json), wicketkeepers (keepers.json) and lineup players with no figures (played.json) when those files are there."""
    meta = load_json("history_meta.json")
    if (HERE / "batting_order.json").exists():
        meta["batting_order"] = load_json("batting_order.json")
    if (HERE / "over_totals.json").exists():  # Seasons 1-3's full over totals (tools/over_totals.py)
        meta["over_totals"] = load_json("over_totals.json")
    if (HERE / "keepers.json").exists():  # Seasons 1-3's marked wicketkeepers (tools/keepers.py)
        meta["keepers"] = load_json("keepers.json")
    if (HERE / "played.json").exists():  # Seasons 1-3's lineup players with no figures in a match (tools/played.py)
        meta["played"] = load_json("played.json")
    return meta


def make_source():
    kind = os.environ.get("ISPL_SOURCE", "none").lower()
    if kind == "api":
        return sources.ApiSource()
    if kind == "database":
        return sources.DatabaseSource()
    if kind == "replay":
        return sources.ReplaySource(HERE / "replay.json", int(os.environ.get("ISPL_REPLAY_BALLS_PER_STEP", "6")),
                                    float(os.environ.get("ISPL_REPLAY_STEP_SECONDS", "3")))
    return sources.NoSource()


def refresher(source, every):
    hist_mtime, history, meta = None, None, None
    # Serve Seasons 1-3 straight away, so the page and /healthz are up while the first (possibly slow) API read runs
    try:
        hist_mtime = (HERE / "history.json").stat().st_mtime
        history, meta = load_json("history.json"), load_meta()
        STATE.publish(transform.merge(history, meta, sources.NoSource().fetch()), None)
        log.info("version %s: Seasons 1-3 ready; reading the live season from the source", STATE.version)
    except Exception as e:
        STATE.error = f"{type(e).__name__}: {e}"
        log.exception("could not load the history files")
    while True:
        try:
            if STATE.wake.is_set():  # forced: every match read again in full, and the history files reloaded
                STATE.wake.clear()
                for k in ("cache", "errors"):
                    if isinstance(getattr(source, k, None), dict):
                        getattr(source, k).clear()
                for k in ("teams_at", "squads_at"):
                    if hasattr(source, k):
                        setattr(source, k, None)
                hist_mtime = None
                log.info("forced refresh: reading everything again")
            m = (HERE / "history.json").stat().st_mtime
            if m != hist_mtime:  # a new Excel build was dropped in: pick it up without a restart
                history, meta, hist_mtime = load_json("history.json"), load_meta(), m
            live = source.fetch()
            fp = hashlib.sha1(json.dumps([hist_mtime, live], sort_keys=True, default=str).encode()).hexdigest()
            if fp != STATE.fingerprint:
                data = transform.merge(history, meta, live, use_feed_ids=source.use_feed_ids)
                STATE.publish(data, fp)
                r = data.get("live", {})
                log.info("version %s: %s live-season matches (%s live), %s balls; new players %s; new teams %s%s",
                         STATE.version, r.get("matches", 0), len(r.get("live_matches", [])), r.get("balls", 0),
                         r.get("new_players") or "none", r.get("new_teams") or "none",
                         f"; history already has seasons {r['skipped_seasons']}, so the source's are ignored" if r.get("skipped_seasons") else "")
            STATE.error = None
        except Exception as e:  # keep serving the last good data
            STATE.error = f"{type(e).__name__}: {e}"
            log.exception("refresh failed")
        STATE.wake.wait(every)


class Handler(BaseHTTPRequestHandler):
    server_version = "ISPLAnalytics/1"

    def _send(self, code, body, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8", {"Cache-Control": "no-cache"})
        if path == "/api/data":
            with STATE.lock:
                etag, body, gz = STATE.etag, STATE.body, STATE.gz
            if self.headers.get("If-None-Match") == etag:
                return self._send(304, b"", "application/json", {"ETag": etag})
            use_gz = "gzip" in (self.headers.get("Accept-Encoding") or "")
            extra = {"ETag": etag, "Cache-Control": "no-cache", "Vary": "Accept-Encoding"}
            if use_gz:
                extra["Content-Encoding"] = "gzip"
            return self._send(200, gz if use_gz else body, "application/json; charset=utf-8", extra)
        if path == "/api/version":
            with STATE.lock:
                v = {"version": STATE.version, "live": STATE.live, "updated": STATE.updated}
            return self._send(200, json.dumps(v).encode(), "application/json", {"Cache-Control": "no-store"})
        if path == "/healthz":
            ok = STATE.version > 0
            v = {"ok": ok, "version": STATE.version, "updated": STATE.updated, "error": STATE.error, "live": STATE.report}
            return self._send(200 if ok else 503, json.dumps(v, default=str).encode(), "application/json", {"Cache-Control": "no-store"})
        return self._send(404, b"Not found", "text/plain")

    do_HEAD = do_GET

    def do_POST(self):
        """POST /api/refresh: read every match from the source again now (after a correction in the database), at most
        once every 30 seconds. The page picks up the new data on its next check."""
        if self.path.split("?", 1)[0] != "/api/refresh":
            return self._send(404, b"Not found", "text/plain")
        now = time.time()
        with STATE.lock:
            wait = 30 - (now - STATE.forced_at)
            if wait > 0:
                return self._send(429, json.dumps({"ok": False, "retry_in": int(wait) + 1}).encode(), "application/json")
            STATE.forced_at = now
        STATE.wake.set()
        return self._send(202, json.dumps({"ok": True, "message": "Reading everything again; the page updates in a minute or two"}).encode(), "application/json")

    def log_message(self, fmt, *args):
        log.debug(fmt, *args)


def main():
    import argparse
    ap = argparse.ArgumentParser(description="ISPL Analytics service (settings may also come from the environment)")
    ap.add_argument("--source", choices=["none", "api", "replay", "database"])
    ap.add_argument("--port", type=int)
    ap.add_argument("--host")
    ap.add_argument("--poll", type=float, help="seconds between source checks")
    ap.add_argument("--replay-balls", type=int, help="replay: balls revealed per step")
    ap.add_argument("--replay-every", type=float, help="replay: seconds per step")
    a = ap.parse_args()
    for env, val in (("ISPL_SOURCE", a.source), ("ISPL_PORT", a.port), ("ISPL_HOST", a.host), ("ISPL_POLL_SECONDS", a.poll),
                     ("ISPL_REPLAY_BALLS_PER_STEP", a.replay_balls), ("ISPL_REPLAY_STEP_SECONDS", a.replay_every)):
        if val is not None:
            os.environ[env] = str(val)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    every = float(os.environ.get("ISPL_POLL_SECONDS", "3"))
    threading.Thread(target=refresher, args=(make_source(), every), daemon=True).start()
    host, port = os.environ.get("ISPL_HOST", "0.0.0.0"), int(os.environ.get("ISPL_PORT", "8080"))
    log.info("ISPL Analytics on http://%s:%s (source: %s)", host, port, os.environ.get("ISPL_SOURCE", "none"))
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
