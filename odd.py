import asyncio, csv, io
import shazamio.api as A
from shazamio import Shazam
seen = {}
real = A.parse_chart_csv
def spy(p): seen["p"] = p; return []
A.parse_chart_csv = spy
async def go():
    async with Shazam() as z:
        for c in ("KR", "MA", "VE"):
            await z.top_country_tracks(country_code=c)
            p = seen["p"]; lines = p.splitlines()
            print("ODD", c, "lines", len(lines), "head", [repr(l) for l in lines[:4]])
            rows = list(csv.reader(io.StringIO(p)))
            print("ODD", c, "rows", len(rows), "bad", [r for r in rows[3:] if len(r) != 3][:6])
            for i, l in enumerate(lines[3:], 3):
                try: n = len(next(csv.reader([l])))
                except StopIteration: n = 0
                if n != 3: print("ODD", c, i, n, repr(l), "| before", repr(lines[i-1]), "| after", repr(lines[i+1]) if i+1 < len(lines) else None)
            await asyncio.sleep(1)
asyncio.run(go())
