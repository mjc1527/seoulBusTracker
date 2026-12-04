import sqlite3
from datetime import datetime

import pytest

from collect_many import KST, calls_today, in_windows, parse_windows


def test_parse_windows_to_minutes():
    assert parse_windows("07:00-09:00, 17:30-19:30") == [(420, 540), (1050, 1170)]


def test_parse_windows_rejects_backwards():
    with pytest.raises(ValueError):
        parse_windows("09:00-07:00")


def test_in_windows_end_is_exclusive():
    w = parse_windows("07:00-09:00")
    assert in_windows(datetime(2026, 12, 4, 7, 0, tzinfo=KST), w)
    assert in_windows(datetime(2026, 12, 4, 8, 59, tzinfo=KST), w)
    assert not in_windows(datetime(2026, 12, 4, 9, 0, tzinfo=KST), w)


def test_calls_today_counts_only_today_bus_calls(tmp_path):
    # 한국 날짜로 오늘 0시 이후의 pos·path만 센다. 어제 것과 다른 종류는 빼고 센다.
    db = tmp_path / "log.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE fetch_log(ts REAL, route_id TEXT, kind TEXT, ok INTEGER, latency_ms REAL, error TEXT)")
    now = datetime(2026, 12, 4, 8, 0, tzinfo=KST)
    midnight = datetime(2026, 12, 4, 0, 0, tzinfo=KST).timestamp()
    rows = [(midnight - 1, "r", "pos"), (midnight, "r", "pos"), (midnight + 60, "r", "path"),
            (midnight + 120, "r", "other")]
    con.executemany("INSERT INTO fetch_log VALUES (?,?,?,1,0,NULL)", rows)
    con.commit()
    con.close()
    assert calls_today(str(db), now) == 2


def test_calls_today_missing_file_is_zero(tmp_path):
    assert calls_today(str(tmp_path / "none.db"), datetime(2026, 12, 4, tzinfo=KST)) == 0
