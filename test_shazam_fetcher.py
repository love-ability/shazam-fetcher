"""Runs without network or a database, through the real shazamio package with only its connection replaced: python3 test_shazam_fetcher.py"""
import asyncio, os, sys, types, unittest
os.environ.setdefault("SUPABASE_URL", "x"); os.environ.setdefault("SUPABASE_SECRET_KEY", "x")


class Q:
    def __init__(s, db, t): s.db, s.t, s.op, s.f, s.n, s.o = db, t, "select", [], None, None
    def insert(s, r): s.op, s.r = "insert", r; return s
    def upsert(s, r, **k): s.op, s.r = "insert", r; return s
    def delete(s): s.op = "delete"; return s
    def select(s, *_): return s
    def eq(s, k, v): s.f.append(lambda r: r[k] == v); return s
    def lt(s, k, v): s.f.append(lambda r: r[k] < v); return s
    def lte(s, k, v): s.f.append(lambda r: r[k] <= v); return s
    def gte(s, k, v): s.f.append(lambda r: r[k] >= v); return s
    def order(s, k, desc=False): s.o = (k, desc); return s
    def limit(s, n): s.n = n; return s
    def range(s, a, b): s.r0 = (a, b); return s
    def execute(s):
        T = s.db.tables.setdefault(s.t, [])
        if s.op == "insert":
            s.db.calls += 1
            if s.t in s.db.fail and s.db.calls > s.db.fail[s.t]: raise RuntimeError("database refused")
            T.extend(dict(r) for r in s.r)
        hit = [r for r in T if all(f(r) for f in s.f)]
        if s.op == "delete": s.db.tables[s.t] = [r for r in T if r not in hit]
        if s.o: hit.sort(key=lambda r: r[s.o[0]], reverse=s.o[1])
        if hasattr(s, "r0"): hit = hit[s.r0[0]: s.r0[1] + 1]
        return types.SimpleNamespace(data=hit[: s.n] if s.n else hit)


class DB:
    def __init__(s): s.tables, s.fail, s.calls = {}, {}, 0
    def table(s, t): return Q(s, t)


db = DB()
for name, attrs in {"supabase": {"create_client": lambda *a: db, "Client": object},
                    "apscheduler": {}, "apscheduler.schedulers": {}, "apscheduler.schedulers.asyncio": {"AsyncIOScheduler": object}}.items():
    m = types.ModuleType(name); m.__dict__.update(attrs); sys.modules[name] = m
import shazam_fetcher as F


import io
from shazamio import Shazam
from shazamio.interfaces.client import HTTPClientInterface


class Wire(HTTPClientInterface):
    """Stands in for the internet: the country list and the chart file, in the layout shazamio 0.9.0 reads."""
    def __init__(s, ids): s.ids, s.calls = ids, 0
    async def request(s, method, url, **k): return {"countries": [{"id": "US", "urlName": "united-states", "cities": []}]}
    async def request_text(s, url, **k):
        s.calls += 1; f = io.StringIO(); f.write("Rank,Artist,Title\n")
        for n, i in enumerate(s.ids): f.write(f'{n + 1},"a, b","t{i}"\n')
        return f.getvalue()


class T(unittest.TestCase):
    def shazam(s, wire):
        z = Shazam(http_client=wire)
        return z
    def test_reads_what_the_real_package_returns(s):
        s.run_one([7, 8]); s.assertEqual([(r["chart_position"], r["artist_name"], r["track_title"], r["country_code"]) for r in db.tables[F.HISTORY]], [(1, "a, b", "t7", "US"), (2, "a, b", "t8", "US")])
    def test_countries_come_from_shazam_with_a_fallback(s):
        s.assertEqual(asyncio.run(F.published(s.shazam(Wire([])))), ["US"]); s.assertEqual(asyncio.run(F.published(object())), F.COUNTRY_CODES)
    def test_quotation_marks_inside_a_name(s):
        head = '\ufeff\n"Sunday, 27 December 2026 [performance over the past 7 days]"\nRank,Artist,Title\n'
        class Odd(Wire):
            async def request_text(w, url, **k): w.calls += 1; return head + "\n".join(w.ids) + "\n"
        kr = ['148,"KISS OF LIFE","Greedy"', '149,"DONGHYEON","Don’t Be Afraid (From "GIFT, Pt. 3")"', '150,"The "Q" Band","Say "Hi""']
        r = asyncio.run(F.fetch_country(s.shazam(Odd(kr + ['151,"a","b","c"'])), "US")); s.assertIsNone(r["error"])
        s.assertEqual([(t["chart_position"], t["artist_name"], t["track_title"]) for t in db.tables[F.HISTORY]],
                      [(148, "KISS OF LIFE", "Greedy"), (149, "DONGHYEON", "Don’t Be Afraid (From \"GIFT, Pt. 3\")"), (150, 'The "Q" Band', 'Say "Hi"')])
        n = len(db.tables[F.HISTORY]); s.assertTrue(asyncio.run(F.fetch_country(s.shazam(Odd(["nonsense"] * 6)), "US"))["error"]); s.assertEqual(len(db.tables[F.HISTORY]), n)
    # The layout below is copied from the real files of 27 December 2026: byte order mark, an empty line, a dated caption in quotes, the header without quotes, names always in quotes. The songs are invented.
    REAL = '\ufeff\n"Sunday, 27 December 2026 [performance over the past 7 days]"\nRank,Artist,Title\n'
    def file(s, rows, code="US", end="\n"):
        class W(Wire):
            async def request(w, method, url, **k): return {"countries": [{"id": code, "urlName": "x", "cities": []}]}
            async def request_text(w, url, **k): return s.REAL + end.join(rows) + end
        return s.shazam(W([]))
    def full(s, n=200, odd=()): return [odd[i] if i in odd else f'{i + 1},"Artist {i}","Title {i}"' for i in range(n)]
    def test_real_layout_whole_chart(s):
        r = asyncio.run(F.fetch_country(s.file(s.full()), "US")); s.assertEqual((r["tracks"], r["history"], r["error"]), (200, True, None))
        r = asyncio.run(F.fetch_country(s.file(s.full(), end="\r\n"), "US")); s.assertEqual((r["tracks"], r["error"]), (200, None))
    def test_one_bad_line_costs_one_song(s):
        r = asyncio.run(F.fetch_country(s.file(s.full(odd={3: "4,no quotes,at all", 9: '10,"A","B","C"'})), "US")); s.assertEqual(r["tracks"], 198)
        s.assertEqual(sorted({t["chart_position"] for t in db.tables[F.HISTORY]} ^ set(range(1, 201))), [4, 10])
    def test_a_different_layout_is_refused_and_the_old_chart_stays(s):
        asyncio.run(F.fetch_country(s.file(s.full()), "US"))
        for bad in ("<html>sign in</html>", "", '{"tracks":[]}', "Rank,Artist,Title,Plays\n1,\"a\",\"b\",5\n"):
            class W(Wire):
                async def request_text(w, url, **k): return bad
            r = asyncio.run(F.fetch_country(s.shazam(W([])), "US")); s.assertTrue(r["error"], bad)
        s.assertEqual(len(db.tables["shazam_charts"]), 200); s.assertEqual(len(db.tables[F.HISTORY]), 200)
    def test_a_second_run_the_same_day_adds_nothing(s):
        for _ in range(3): r = asyncio.run(F.fetch_country(s.file(s.full()), "US"))
        s.assertTrue(r["same_as_earlier_today"] and r["history"]); s.assertEqual((len(db.tables[F.HISTORY]), len(db.tables["shazam_charts"])), (200, 200))
        asyncio.run(F.fetch_country(s.file(s.full(odd={0: '1,"New","Song"'})), "US")); s.assertEqual(len(db.tables[F.HISTORY]), 400)
        s.age(1); asyncio.run(F.fetch_country(s.file(s.full(odd={0: '1,"New","Song"'})), "US")); s.assertEqual(len(db.tables[F.HISTORY]), 600)
    def test_history_is_never_deleted_from(s):
        for d in range(5): asyncio.run(F.fetch_country(s.file(s.full()), "US")); s.age(1)
        s.assertEqual(len({t["captured_at"] for t in db.tables[F.HISTORY]}), 5); s.assertNotIn('table(HISTORY).delete', open(F.__file__).read())
    def test_receipt_adds_up_and_names_what_is_missing(s):
        ok = {"error": None, "tracks": 200, "history": True}; R = F.receipt(["global", "US", "KR", "FR"], [{"country": "global", **ok}, {"country": "US", **ok, "tracks": 150}, {"country": "KR", "error": "x", "tracks": 0, "history": False}], ["TW"])
        s.assertEqual(R["charts_expected"], R["charts_saved"] + len(R["charts_failed"]) + len(R["charts_not_reached"])); s.assertEqual((R["charts_not_reached"], R["short_charts"], R["countries_no_longer_listed"]), (["FR"], {"US": 150}, ["TW"]))
    def test_countries_that_vanish_are_named(s):
        db.tables["shazam_charts"] = [{"country_code": c, "chart_position": 1, "captured_at": "2026-12-26T00:00:00+00:00"} for c in ("global", "US", "TW")]; real = F.Shazam; got = []
        class Ctx:
            async def __aenter__(x): return s.file(s.full())
            async def __aexit__(x, *a): pass
        keep, F.Shazam, F.write_receipt = F.write_receipt, Ctx, got.append
        try: asyncio.run(F.run_full_fetch())
        finally: F.Shazam, F.write_receipt = real, keep
        s.assertEqual((got[0]["countries_no_longer_listed"], got[0]["charts_expected"], got[0]["charts_saved"]), (["TW"], 2, 2))
    def setUp(s): db.tables, db.fail, db.calls = {}, {}, 0
    def run_one(s, ids): f = Wire(ids); r = asyncio.run(F.fetch_country(s.shazam(f), "US")); s.assertEqual(f.calls, 1); return r
    def age(s, days):
        from datetime import datetime, timedelta
        for t in db.tables.values():
            for r in t: r["captured_at"] = (datetime.fromisoformat(r["captured_at"]) - timedelta(days=days)).isoformat()
    def test_two_days_keeps_both_and_page_shows_latest(s):
        s.run_one(range(1, 201)); s.age(1); r = s.run_one([5, 1, 2, 3, 4])
        s.assertEqual(len(db.tables[F.HISTORY]), 205); s.assertEqual(len(db.tables["shazam_charts"]), 5); s.assertIsNone(r["error"])
    def test_viral_table_is_climbers_not_a_copy(s):
        s.assertIsNone(s.run_one([1, 2, 3, 4, 5])["climbers"]); s.assertNotIn("shazam_viral_charts", db.tables)
        s.age(1); s.run_one([5, 9, 1, 2, 3])
        s.assertEqual([r["track_title"] for r in db.tables["shazam_viral_charts"]], ["t5", "t9"])
    def test_failed_write_keeps_the_previous_chart(s):
        s.run_one(range(1, 201)); s.age(1); old = [r["captured_at"] for r in db.tables["shazam_charts"]]
        db.calls, db.fail = 0, {"shazam_charts": 3}; r = s.run_one(range(300, 500))
        s.assertIn("refused", r["error"]); s.assertEqual([x["captured_at"] for x in db.tables["shazam_charts"]], old)
    def test_empty_answer_keeps_the_previous_chart(s):
        s.run_one([1, 2]); r = s.run_one([]); s.assertTrue(r["error"]); s.assertEqual(len(db.tables["shazam_charts"]), 2)
    def test_without_the_migration_the_page_still_works(s):
        db.fail = {F.HISTORY: 0}; r = s.run_one([1, 2]); s.assertFalse(r["history"]); s.assertEqual(r["tracks"], 2)

    def test_once_a_day_run_goes_red_when_it_matters(s):
        ok = {"error": None, "tracks": 200, "history": True}; bad = {"error": "x", "tracks": 0, "history": False}
        s.assertEqual([F.verdict(r) for r in ([ok] * 68, [ok] * 60 + [bad] * 8, [ok] * 40 + [bad] * 28, [], [ok, {**ok, "history": False}])], [0, 0, 1, 1, 1])


if __name__ == "__main__": unittest.main()
