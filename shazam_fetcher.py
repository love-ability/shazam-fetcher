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
import json
import os
import re
import sys
import time
import logging
from datetime import datetime, timedelta, timezone

import shazamio.api
from shazamio import Shazam
from shazamio.schemas.charts import ChartTrack
from supabase import create_client, Client
from apscheduler.schedulers.asyncio import AsyncIOScheduler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Supabase setup
# ---------------------------------------------------------------------------

SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_SECRET_KEY = os.environ.get("SUPABASE_SECRET_KEY", "")

LOOK = "--look" in sys.argv        # read every chart, print what is odd, save nothing
supabase: Client = None if LOOK else create_client(SUPABASE_URL, SUPABASE_SECRET_KEY)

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

LINE = re.compile(r'(\d+),"(.*)","(.*)"')
MAX_UNREADABLE = 5                 # more unreadable lines than this and the chart is refused (chosen)


def read_chart(payload: str) -> list[ChartTrack]:
    """Shazam leaves quotation marks inside a name unescaped: 149,"DONGHYEON","Don't Be Afraid (From "GIFT, Pt. 3")".
    A standard CSV reader drops or moves those marks, or splits the title at its comma. Every name is wrapped in quotes,
    so each line is read by its outer ones. A line that is still unclear is left out and logged; it does not cost the chart."""
    lines = payload.lstrip("\ufeff").splitlines()
    if "Rank,Artist,Title" not in lines:
        raise ValueError("the chart file has no Rank,Artist,Title line")
    out, odd = [], []
    for line in filter(str.strip, lines[lines.index("Rank,Artist,Title") + 1 :]):
        m = LINE.fullmatch(line.strip())
        if m and line.count('","') == 1:
            out.append(ChartTrack(rank=int(m[1]), artist=m[2], title=m[3]))
        else:
            odd.append(line)
    if odd:
        log.error(f"  LINES NOT READ: {len(odd)}: {odd[:3]}")
    if len(odd) > MAX_UNREADABLE:
        raise ValueError(f"{len(odd)} lines of the chart file could not be read")
    return out


shazamio.api.parse_chart_csv = read_chart  # shazamio is pinned to 0.9.0; the tests go through it, so an upgrade that moves this fails there


def extract_tracks(chart, country_code: str) -> list[dict]:
    """shazamio 0.9 gives a list of rows with a rank, an artist and a title. Shazam's chart file carries no song number."""
    captured_at = datetime.now(timezone.utc).isoformat()  # one time for the whole chart
    return [{"track_title": t.title, "artist_name": t.artist, "shazam_track_id": None, "country_code": country_code,
             "chart_position": t.rank, "captured_at": captured_at} for t in chart]


HISTORY = "shazam_chart_history"   # every capture is added here; nothing is ever deleted from it
CLIMB_WINDOW_H = (20, 72)          # compare with the newest capture this many hours old (chosen)


def kept_today(tracks: list[dict]) -> bool:
    """True when the newest capture of this chart is from the same UTC day and holds the same songs in the same places. A second run then adds nothing."""
    day = tracks[0]["captured_at"][:10]
    q = lambda: supabase.table(HISTORY).select("artist_name,track_title,chart_position,captured_at").eq("chart", "top").eq("country_code", tracks[0]["country_code"])
    last = q().gte("captured_at", day).order("captured_at", desc=True).limit(1).execute().data
    if not last:
        return False
    old = q().eq("captured_at", last[0]["captured_at"]).limit(CHART_LIMIT).execute().data
    row = lambda t: (t["chart_position"], t["artist_name"], t["track_title"])
    return sorted(map(row, old)) == sorted(map(row, tracks))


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


def song(t: dict) -> tuple:
    """The same song on two days: same artist and same title."""
    return (t["artist_name"].casefold().strip(), t["track_title"].casefold().strip())


def climbers(now: list[dict], before: list[dict]) -> list[dict]:
    """Songs that moved up since the earlier capture, biggest move first. A song that was not on the earlier chart counts as coming from one place below it."""
    was = {song(t): t["chart_position"] for t in before}
    if not was:
        return []
    below = max(was.values()) + 1
    moved = [(was.get(song(t), below) - t["chart_position"], t) for t in now]
    moved = sorted((m for m in moved if m[0] > 0), key=lambda m: (-m[0], m[1]["chart_position"]))
    return [{**t, "chart_position": i + 1} for i, (_, t) in enumerate(moved)]


def earlier_capture(country_code: str, captured_at: str) -> list[dict]:
    now = datetime.fromisoformat(captured_at)
    newest, oldest = (now - timedelta(hours=h) for h in CLIMB_WINDOW_H)
    q = lambda: supabase.table(HISTORY).select("artist_name,track_title,chart_position,captured_at").eq("chart", "top").eq("country_code", country_code)
    last = q().lte("captured_at", newest.isoformat()).gte("captured_at", oldest.isoformat()).order("captured_at", desc=True).limit(1).execute().data
    return q().eq("captured_at", last[0]["captured_at"]).limit(CHART_LIMIT).execute().data if last else []


async def fetch_country(shazam: Shazam, country_code: str) -> dict:
    """One chart, fetched once: history, then the top table, then the climbers table. Never raises; says what happened."""
    out = {"country": country_code, "tracks": 0, "history": False, "climbers": None, "same_as_earlier_today": False, "error": None}
    try:
        raw = await (shazam.top_world_tracks(limit=CHART_LIMIT) if country_code == "global"
                     else shazam.top_country_tracks(country_code=country_code, limit=CHART_LIMIT))
        tracks = extract_tracks(raw, country_code)
        if not tracks:
            out["error"] = "no tracks returned; the previous chart was kept"
            return out
        try:
            out["same_as_earlier_today"] = kept_today(tracks)
        except Exception as e:
            log.error(f"  could not compare {country_code} with earlier today: {e}")
        out["history"] = out["same_as_earlier_today"] or save_history(tracks, "top")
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
    results = []
    async with Shazam() as shazam:
        wanted = ["global", *await published(shazam)]
        try:
            gone = sorted(collected_before() - set(wanted))
        except Exception as e:
            gone = None
            log.error(f"could not look up which countries we had before: {e}")
        for code in wanted:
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
    if gone:
        log.error(f"COUNTRIES WE USED TO GET AND SHAZAM NO LONGER LISTS: {gone}")
    write_receipt(receipt(wanted, results, gone))
    return results


def collected_before() -> set[str]:
    """Every chart on the page's table now: the countries an earlier run saved."""
    out, step = set(), 1000
    for i in range(0, 200):
        rows = supabase.table("shazam_charts").select("country_code").eq("chart_position", 1).range(i * step, (i + 1) * step - 1).execute().data
        out |= {r["country_code"] for r in rows}
        if len(rows) < step:
            return out
    return out


def receipt(wanted: list[str], results: list[dict], gone) -> dict:
    """What was asked for and what came. The three counts always add up to the number asked for."""
    bad = {r["country"]: r["error"] for r in results if r["error"]}
    return {"at": datetime.now(timezone.utc).isoformat(), "charts_expected": len(wanted), "charts_saved": len(results) - len(bad), "charts_failed": bad, "charts_not_reached": sorted(set(wanted) - {r["country"] for r in results}),
            "songs": sum(r["tracks"] for r in results), "short_charts": {r["country"]: r["tracks"] for r in results if 0 < r["tracks"] < CHART_LIMIT}, "history_missed": [r["country"] for r in results if r["tracks"] and not r["history"]],
            "same_as_earlier_today": sum(bool(r.get("same_as_earlier_today")) for r in results), "countries_no_longer_listed": gone}


def write_receipt(r: dict) -> None:
    """Counts and country codes only: no songs and no keys, because this repository is public."""
    log.info(f"RECEIPT {json.dumps(r)}")
    if os.environ.get("RECEIPT"):
        with open(os.environ["RECEIPT"], "w") as f:
            json.dump(r, f, indent=1)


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


async def published(shazam) -> list[str]:
    """The countries Shazam publishes a chart for today, from its own list. Falls back to the list above."""
    try:
        codes = [c["id"] for c in await shazam.geo_service._countries(proxy=None)]
        return codes or COUNTRY_CODES
    except Exception as e:
        log.error(f"Shazam's country list did not load, using the built-in one: {e}")
        return COUNTRY_CODES


async def look() -> int:
    async with Shazam() as shazam:
        now = await published(shazam)
        log.info(f"countries published: {len(now)}. New to us: {sorted(set(now) - set(COUNTRY_CODES))}. Not published: {sorted(set(COUNTRY_CODES) - set(now))}")
        failed = 0
        for code in ["global", *now]:
            try:
                rows = extract_tracks(await (shazam.top_world_tracks(limit=CHART_LIMIT) if code == "global"
                                             else shazam.top_country_tracks(country_code=code, limit=CHART_LIMIT)), code)
            except Exception as e:
                rows = []
                log.error(f"{code}: {e}")
            failed += not rows
            log.info(f"{code}: {len(rows)} songs, nothing saved. First: {[(t['chart_position'], t['artist_name'], t['track_title']) for t in rows[:1]]}")
            await asyncio.sleep(0.5)
    log.info(f"charts that could not be read: {failed}")
    return int(failed > 0)


if __name__ == "__main__":
    if LOOK:
        sys.exit(asyncio.run(look()))
    if "--once" in sys.argv:
        sys.exit(verdict(asyncio.run(run_full_fetch())))
    asyncio.run(main())
