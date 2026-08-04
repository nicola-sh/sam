from __future__ import annotations

from datetime import date, datetime

from loggrep.dates import (
    extract_filename_date,
    file_may_intersect_window,
    parse_flexible_datetime,
    parse_line_timestamp,
)


def test_parse_line_timestamp_iso_and_dot():
    assert parse_line_timestamp("2026-08-04 10:15:30 INFO x") == datetime(
        2026, 8, 4, 10, 15, 30
    )
    assert parse_line_timestamp("04.08.2026 10:15:30 stuff") == datetime(
        2026, 8, 4, 10, 15, 30
    )
    assert parse_line_timestamp("2026-08-04T10:15:30,123Z ok") == datetime(
        2026, 8, 4, 10, 15, 30
    )


def test_parse_line_timestamp_none():
    assert parse_line_timestamp("no date here") is None


def test_extract_filename_date_variants():
    assert extract_filename_date("switch-service.2026-08-04_01.gz").day == date(
        2026, 8, 4
    )
    h = extract_filename_date("app.2026-08-04-14.0.gz")
    assert h.day == date(2026, 8, 4)
    assert h.hour == 14
    assert extract_filename_date("app.20260804.log").day == date(2026, 8, 4)
    assert extract_filename_date("/logs/2026/08/04/app.log").day == date(2026, 8, 4)
    assert extract_filename_date("current.log").day is None


def test_file_may_intersect_window():
    start = datetime(2026, 8, 4, 10, 0, 0)
    end = datetime(2026, 8, 4, 11, 0, 0)
    assert file_may_intersect_window(
        extract_filename_date("x.2026-08-04.log"), start, end
    )
    assert not file_may_intersect_window(
        extract_filename_date("x.2026-08-03.log"), start, end
    )
    assert file_may_intersect_window(
        extract_filename_date("x.2026-08-04-10.0.gz"), start, end
    )
    assert not file_may_intersect_window(
        extract_filename_date("x.2026-08-04-09.0.gz"), start, end
    )
    assert file_may_intersect_window(
        extract_filename_date("app.log"), start, end, include_undated=True
    )
    assert not file_may_intersect_window(
        extract_filename_date("app.log"), start, end, include_undated=False
    )


def test_parse_flexible_datetime():
    assert parse_flexible_datetime("2026-08-04 10:00") == datetime(2026, 8, 4, 10, 0)
    assert parse_flexible_datetime("04.08.2026").date() == date(2026, 8, 4)
