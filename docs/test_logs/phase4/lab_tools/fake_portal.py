"""LAB-ONLY fake Chicago Data Portal (NOT part of the project).

Serves a synthetic CSV export in the real export format, plus the count and
metadata JSON endpoints, so the project's own ingestion code can run without
internet. Usage:  python fake_portal.py <rows> <port>
"""
from __future__ import annotations

import random
import sys
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, "/home/claude/p4/chicago-crash-analytics")
from tests.conftest import EXPORT_HEADER, make_csv, make_record  # noqa: E402

WEATHER = ["CLEAR"] * 12 + ["RAIN"] * 3 + ["CLOUDY/OVERCAST", "SNOW", "UNKNOWN", "FOG/SMOKE/HAZE", "OTHER"]
LIGHT = ["DAYLIGHT"] * 6 + ["DARKNESS, LIGHTED ROAD"] * 3 + ["DARKNESS", "DUSK", "DAWN", "UNKNOWN"]
CAUSE = ["UNABLE TO DETERMINE"] * 6 + ["FAILING TO YIELD RIGHT-OF-WAY", "FOLLOWING TOO CLOSELY",
         "IMPROPER OVERTAKING/PASSING", "FAILING TO REDUCE SPEED TO AVOID CRASH", "DISREGARDING TRAFFIC SIGNALS",
         "EXCEEDING AUTHORIZED SPEED LIMIT", "PHYSICAL CONDITION OF DRIVER", "DISREGARDING STOP SIGN",
         "UNDER THE INFLUENCE OF ALCOHOL/DRUGS (USE WHEN ARREST IS EFFECTED)", "DISTRACTION - FROM INSIDE VEHICLE"]
SURFACE = ["DRY"] * 6 + ["WET", "SNOW OR SLUSH", "UNKNOWN"]
FIRST = ["REAR END", "PARKED MOTOR VEHICLE", "SIDESWIPE SAME DIRECTION", "TURNING", "ANGLE", "PEDESTRIAN"]
DAMAGE = ["OVER $1,500", "$501 - $1,500", "$500 OR LESS"]


def build_rows(n: int, seed: int = 42) -> list[dict[str, str]]:
    rnd = random.Random(seed)
    start = datetime(2018, 1, 1)
    rows = []
    for i in range(1, n + 1):
        d = start + timedelta(minutes=rnd.randrange(0, 8 * 365 * 24 * 60))
        injured = rnd.random() < 0.15
        severe = injured and rnd.random() < 0.08
        rec = make_record(
            i,
            crash_date=d.strftime("%m/%d/%Y %I:%M:%S %p"),
            date_police_notified=(d + timedelta(minutes=rnd.randrange(5, 120))).strftime("%m/%d/%Y %I:%M:%S %p"),
            crash_hour=str(d.hour), crash_day_of_week=str((d.isoweekday() % 7) + 1), crash_month=str(d.month),
            posted_speed_limit=rnd.choice(["30"] * 8 + ["25", "35", "20", "0"]),
            weather_condition=rnd.choice(WEATHER), lighting_condition=rnd.choice(LIGHT),
            prim_contributory_cause=rnd.choice(CAUSE), sec_contributory_cause=rnd.choice(CAUSE + ["NOT APPLICABLE"] * 6),
            roadway_surface_cond=rnd.choice(SURFACE), first_crash_type=rnd.choice(FIRST), damage=rnd.choice(DAMAGE),
            crash_type="INJURY AND / OR TOW DUE TO CRASH" if injured else "NO INJURY / DRIVE AWAY",
            most_severe_injury="INCAPACITATING INJURY" if severe else ("NONINCAPACITATING INJURY" if injured else "NO INDICATION OF INJURY"),
            injuries_total="1" if injured else "0", injuries_incapacitating="1" if severe else "0",
            injuries_non_incapacitating="0" if severe or not injured else "1",
            injuries_fatal="0", injuries_reported_not_evident="0",
            injuries_no_indication="1" if not injured else "0", injuries_unknown="0",
            lane_cnt=rnd.choice(["", "", "2", "4", "1"]),
        )
        rows.append(rec)
    # planted, realistic defects that the cleaning rules must handle
    rows[10]["lane_cnt"] = "99"
    rows[11]["latitude"], rows[11]["longitude"] = "0", "0"
    rows[12]["street_name"] = "  53RD ST "
    rows.append(dict(rows[20]))  # one exact duplicate row
    return rows


def main() -> None:
    n, port = int(sys.argv[1]), int(sys.argv[2])
    body = make_csv(build_rows(n)).encode("utf-8")
    Path("/home/claude/p4lab/source_rows.txt").write_text(str(n + 1))
    count = f'[{{"count":"{n + 1}"}}]'.encode()
    meta = ('{"name":"Traffic Crashes - Crashes","rowsUpdatedAt":1795193948,"columns":['
            + ",".join(f'{{"name":"{h}","fieldName":"{h.lower()}"}}' for h in EXPORT_HEADER) + "]}").encode()
    routes = {"/rows.csv": ("text/csv; charset=utf-8", body), "/count.json": ("application/json", count),
              "/meta.json": ("application/json", meta)}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            ctype, data = routes.get(self.path.split("?")[0], ("text/plain", None))
            if data is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a) -> None:
            pass

    print(f"fake portal on :{port} with {n + 1} records ({len(body):,} bytes)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
