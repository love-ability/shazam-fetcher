"""
AiR — Shazam Chart Fetcher
Fetches the top 200 Shazam chart, global and by country. Saves to Supabase. Runs every 24 hours.
Every capture is kept in shazam_chart_history. shazam_charts holds the latest only.
shazam_viral_charts used to be a second copy of the top chart. It now holds climbers worked out from the history.
The charts come through shazamio, an unofficial client; Shazam has not given permission for this route.

Setup:
  pip install -r requirements.txt
  Set env vars: SUPABASE_URL, SUPABASE_SECRET_KEY

Deploy to Railway or Render as a background worker (see README).
"""

import asyncio
import os
import sys
import time
import logging
from datetime import datetime, timedelta, timezone

from shazamio import Shazam
from supabase import create_client, Client
from apscheduler.schedulers.asyncio import AsyncIOScheduler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Supabase setup
# ---------------------------------------------------------------------------

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SECRET_KEY = os.environ["SUPABASE_SECRET_KEY"]

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SECRET_KEY)

# ---------------------------------------------------------------------------
# Shazam country codes (all available territories)
# ---------------------------------------------------------------------------

COUNTRY_CODES = [
    "DZ", "AR", "AU", "AT", "BE", "BO", "BR", "BG", "CA", "CL",
    "CO", "CR", "HR", "CZ", "DK", "DO", "EC", "EG", "SV", "FI",
    "FR", "DE", "GR", "GT", "HN", "HU", "IN", "ID", "IE", "IL",
    "IT", "JP", "LT", "MY", "MX", "NL", "NZ", "NI", "NG", "NO",
    "PA", "PY", "PE", "PH", "PL", "PT", "RO", "RU", "SA", "RS",
    "SG", "SK", "ZA", "KR", "ES", "SE", "CH", "TW", "TZ", "TH",
    "TR", "GB", "UA", "AE", "UY", "US", "VE",
]

CHART_LIMIT = 200

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def extract_tracks(raw: dict, country_code: str, chart_type: str) -> list[dict]:
    """Parse shazamio response into a flat list of track dicts."""
    tracks, captured_at = [], datetime.now(timezone.utc).isoformat()  # one time for the whole chart
    hits = (
        raw.get("chart", {}).get("tracks", {}).get("hits", [])
        or raw.get("tracks", {}).get("hits", [])
        or []
    )
    for i, hit in enumerate(hits):
        track = hit.get("track", hit)  # some responses wrap differently
        shazam_id = track.get("key") or track.get("id") or None
        title = track.get("title") or track.get("heading", {}).get("title") or "Unknown"
        artist = (
            track.get("subtitle")
            or track.get("heading", {}).get("subtitle")
            or track.get("artists", [{}])[0].get("alias", "Unknown")
        )
        tracks.append({
            "track_title": title,
            "artist_name": artist,
            "shazam_track_id": str(shazam_id) if shazam_id else None,
            "country_code": country_code,
            "chart_position": i + 1,
            "captured_at": captured_at,
        })
    return tracks


HISTORY = "shazam_chart_history"   # every capture is added here; nothing is ever deleted from it
CLIMB_WINDOW_H = (20, 72)          # compare with the newest capture this many hours old (chosen)


def save_history(tracks: list[dict], chart: str) -> bool:
    """Add this capture to the history first. If that fails, the page's tables are still refreshed and the log says history was missed."""
    try:
        rows = [{**t, "chart": chart} for t in tracks]
        for i in range(0, len(rows), 100):
            supabase.table(HISTORY).upsert(rows[i : i + 100], on_conflict="chart,country_code,captured_at,chart_position", ignore_duplicates=True).execute()
        return True
    except Exception as e:
        log.error(f"  HISTORY NOT SAVED for {chart} [{tracks[0]['country_code']}]. Has 1_backup_and_add_history.sql been run? {e}")
        return False


def replace_latest(table: str, tracks: list[dict]) -> None:
    """Put the new rows in first, then remove the older ones. A failure part way leaves the previous chart in place."""
    country, captured = tracks[0]["country_code"], tracks[0]["captured_at"]
    try:
        for i in range(0, len(tracks), 100):
            supabase.table(table).insert(tracks[i : i + 100]).execute()
    except Exception:
        supabase.table(table).delete().eq("country_code", country).eq("captured_at", captured).execute()
        raise
    supabase.table(table).delete().eq("country_code", country).lt("captured_at", captured).execute()


def climbers(now: list[dict], before: list[dict]) -> list[dict]:
    """Songs that moved up since the earlier capture, biggest move first. A song that was not on the earlier chart counts as coming from one place below it."""
    was = {t["shazam_track_id"]: t["chart_position"] for t in before if t.get("shazam_track_id")}
    if not was:
        return []
    below = max(was.values()) + 1
    moved = [(was.get(t["shazam_track_id"], below) - t["chart_position"], t) for t in now if t.get("shazam_track_id")]
    moved = sorted((m for m in moved if m[0] > 0), key=lambda m: (-m[0], m[1]["chart_position"]))
    return [{**t, "chart_position": i + 1} for i, (_, t) in enumerate(moved)]


def earlier_capture(country_code: str, captured_at: str) -> list[dict]:
    now = datetime.fromisoformat(captured_at)
    newest, oldest = (now - timedelta(hours=h) for h in CLIMB_WINDOW_H)
    q = lambda: supabase.table(HISTORY).select("shazam_track_id,chart_position,captured_at").eq("chart", "top").eq("country_code", country_code)
    last = q().lte("captured_at", newest.isoformat()).gte("captured_at", oldest.isoformat()).order("captured_at", desc=True).limit(1).execute().data
    return q().eq("captured_at", last[0]["captured_at"]).limit(CHART_LIMIT).execute().data if last else []


async def fetch_country(shazam: Shazam, country_code: str) -> dict:
    """One chart, fetched once: history, then the top table, then the climbers table. Never raises; says what happened."""
    out = {"country": country_code, "tracks": 0, "history": False, "climbers": None, "error": None}
    try:
        raw = await (shazam.top_world_tracks(limit=CHART_LIMIT) if country_code == "global"
                     else shazam.top_country_tracks(country_code=country_code, limit=CHART_LIMIT))
        tracks = extract_tracks(raw, country_code, "top")
        if not tracks:
            out["error"] = "no tracks returned; the previous chart was kept"
            return out
        out["history"] = save_history(tracks, "top")
        replace_latest("shazam_charts", tracks)
        out["tracks"] = len(tracks)
        if out["history"]:
            up = climbers(tracks, earlier_capture(country_code, tracks[0]["captured_at"]))
            if up:
                replace_latest("shazam_viral_charts", up)
                out["climbers"] = len(up)
    except Exception as e:
        out["error"] = str(e)[:300]
    return out


# ---------------------------------------------------------------------------
# Main job
# ---------------------------------------------------------------------------

async def run_full_fetch():
    log.info(f"Starting Shazam fetch, {datetime.now(timezone.utc).isoformat()}")
    shazam, results = Shazam(), []
    for code in ["global", *COUNTRY_CODES]:
        r = await fetch_country(shazam, code)
        results.append(r)
        (log.error if r["error"] else log.info)(f"  {code}: {r}")
        await asyncio.sleep(0.5)  # rate limit buffer
    failed = [r["country"] for r in results if r["error"]]
    no_history = [r["country"] for r in results if r["tracks"] and not r["history"]]
    log.info(f"Fetch complete: {sum(r['tracks'] for r in results)} tracks, {len(results) - len(failed)} of {len(results)} charts")
    if failed:
        log.error(f"FAILED CHARTS: {failed}")
    if no_history:
        log.error(f"HISTORY MISSED FOR: {no_history}")
    return results


async def main():
    # Run immediately on startup
    await run_full_fetch()

    # Then schedule every 24 hours
    scheduler = AsyncIOScheduler()
    scheduler.add_job(run_full_fetch, "interval", hours=24)
    scheduler.start()
    log.info("Scheduler running — next fetch in 24 hours")

    # Keep process alive
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()
        log.info("Shutting down")


def verdict(results):
    """For a once-a-day run: red when no chart came back, when more than one in four failed (chosen), or when any history was missed."""
    failed = sum(bool(r["error"]) for r in results)
    return 1 if not results or failed * 4 > len(results) or any(r["tracks"] and not r["history"] for r in results) else 0


if __name__ == "__main__":
    if "--once" in sys.argv:
        sys.exit(verdict(asyncio.run(run_full_fetch())))
    asyncio.run(main())
