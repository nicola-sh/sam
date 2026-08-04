from __future__ import annotations

from datetime import datetime
from pathlib import Path

from loggrep.config import FilterSpec
from loggrep.filter import line_passes, scan_file, terminal_matches, trace_matches
from loggrep.time_spec import TimeWindow, parse_duration, resolve_time_window
from loggrep.config import TimeSpec


def test_parse_duration():
    assert parse_duration("1h").total_seconds() == 3600
    assert parse_duration("30m").total_seconds() == 1800
    assert parse_duration("last 2d").days == 2


def test_resolve_last_hour():
    now = datetime(2026, 8, 4, 12, 0, 0)
    w = resolve_time_window(TimeSpec(last="1h"), now=now)
    assert w.start == datetime(2026, 8, 4, 11, 0, 0)
    assert w.end == now


def test_resolve_from_to():
    w = resolve_time_window(
        TimeSpec(time_from="2026-08-04 10:00", time_to="2026-08-04 11:00")
    )
    assert w.start == datetime(2026, 8, 4, 10, 0)
    assert w.end == datetime(2026, 8, 4, 11, 0)


def test_terminal_and_trace():
    assert terminal_matches("41123456 OK", "41123456", "prefix", " \t")
    assert not terminal_matches("x 41123456", "41123456", "prefix", " \t")
    assert terminal_matches("41123456;rest", "41123456", "field", " \t;,|")
    assert trace_matches("a [svc, abc, def]", ("abc",))
    assert not trace_matches("nope", ("abc",))


def test_line_passes_and_sticky(tmp_path: Path):
    window = TimeWindow(
        start=datetime(2026, 8, 4, 10, 0),
        end=datetime(2026, 8, 4, 10, 59, 59),
    )
    content = (
        "2026-08-04 09:59:00 before\n"
        "2026-08-04 10:15:00 inside tid=ABC\n"
        "continuation without ts ABC\n"
        "2026-08-04 11:00:00 after ABC\n"
    )
    f = tmp_path / "app.2026-08-04.log"
    f.write_text(content, encoding="utf-8")

    filters = FilterSpec(trace_ids=("ABC",))
    kept, stats = scan_file(f, window, filters)
    text = "".join(kept)
    assert "before" not in text
    assert "inside" in text
    assert "continuation" in text
    assert "after" not in text
    assert stats.lines_kept == 2


def test_terminal_filter(tmp_path: Path):
    window = TimeWindow(
        start=datetime(2026, 8, 4, 0, 0),
        end=datetime(2026, 8, 4, 23, 59, 59),
    )
    f = tmp_path / "t.log"
    f.write_text(
        "41123456 2026-08-04 10:00:00 ok\n"
        "99999999 2026-08-04 10:00:01 other\n",
        encoding="utf-8",
    )
    filters = FilterSpec(terminal="41123456", terminal_mode="prefix")
    kept, _ = scan_file(f, window, filters)
    assert len(kept) == 1
    assert kept[0].startswith("41123456")


def test_line_passes_time_only_without_sticky():
    window = TimeWindow(
        start=datetime(2026, 8, 4, 10, 0),
        end=datetime(2026, 8, 4, 11, 0),
    )
    filters = FilterSpec()
    assert (
        line_passes(
            "orphan line",
            window=window,
            sticky_ts=None,
            filters=filters,
            has_time_filter=True,
        )
        is False
    )
