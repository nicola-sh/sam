from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Iterable


# --- timestamps inside log lines ------------------------------------------------

# (regex, date_fmt group1, time_fmt group2) — date and time captured separately
_BUILTIN_LINE_TS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(
            r"(?P<d>\d{4}-\d{2}-\d{2})[ T](?P<t>\d{2}:\d{2}:\d{2})(?:[.,]\d+)?"
        ),
        "%Y-%m-%d",
        "%H:%M:%S",
    ),
    (
        re.compile(
            r"(?P<d>\d{2}\.\d{2}\.\d{4})[ T](?P<t>\d{2}:\d{2}:\d{2})(?:[.,]\d+)?"
        ),
        "%d.%m.%Y",
        "%H:%M:%S",
    ),
    (
        re.compile(
            r"(?P<d>\d{4}\.\d{2}\.\d{2})[ T](?P<t>\d{2}:\d{2}:\d{2})(?:[.,]\d+)?"
        ),
        "%Y.%m.%d",
        "%H:%M:%S",
    ),
    (
        re.compile(
            r"(?P<d>\d{2}/\d{2}/\d{4})[ T](?P<t>\d{2}:\d{2}:\d{2})(?:[.,]\d+)?"
        ),
        "%d/%m/%Y",
        "%H:%M:%S",
    ),
    (
        re.compile(r"(?P<d>\d{4}-\d{2}-\d{2})[ T](?P<t>\d{2}:\d{2})(?!\d)"),
        "%Y-%m-%d",
        "%H:%M",
    ),
    (
        re.compile(r"(?P<d>\d{2}\.\d{2}\.\d{4})[ T](?P<t>\d{2}:\d{2})(?!\d)"),
        "%d.%m.%Y",
        "%H:%M",
    ),
]


def compile_extra_line_patterns(
    specs: Iterable[str],
) -> list[tuple[re.Pattern[str], str, str]]:
    """Доп. паттерны: 'REGEX\\tDATE_FMT\\tTIME_FMT' или 'REGEX|DATE_FMT|TIME_FMT'."""
    out: list[tuple[re.Pattern[str], str, str]] = []
    for spec in specs:
        if "\t" in spec:
            parts = spec.split("\t")
        else:
            parts = spec.split("|")
        if len(parts) != 3:
            raise ValueError(
                "line_timestamp_patterns: ожидается REGEX|DATE_FMT|TIME_FMT "
                f"(или через tab), получено: {spec!r}"
            )
        rx, dfmt, tfmt = parts
        out.append((re.compile(rx), dfmt, tfmt))
    return out


def parse_line_timestamp(
    line: str,
    *,
    extra: list[tuple[re.Pattern[str], str, str]] | None = None,
) -> datetime | None:
    text = line.strip()
    if not text:
        return None
    patterns = list(extra or ()) + _BUILTIN_LINE_TS
    for rx, dfmt, tfmt in patterns:
        m = rx.search(text)
        if not m:
            continue
        try:
            if "d" in m.re.groupindex and "t" in m.re.groupindex:
                d_raw, t_raw = m.group("d"), m.group("t")
            else:
                d_raw, t_raw = m.group(1), m.group(2)
            d = datetime.strptime(d_raw, dfmt)
            t = datetime.strptime(t_raw, tfmt).time()
            return datetime.combine(d.date(), t)
        except (ValueError, IndexError):
            continue
    return None


def is_date_anchor_line(line: str) -> bool:
    """Строка похожа на заголовок с датой в начале (как в rrn_trace_id.sh)."""
    s = line.lstrip()
    return bool(
        re.match(r"\d{4}-\d{2}-\d{2}[ T.,]", s)
        or re.match(r"\d{2}\.\d{2}\.\d{4}", s)
        or re.match(r"\d{4}\.\d{2}\.\d{2}", s)
        or re.match(r"\d{2}/\d{2}/\d{4}", s)
    )


# --- dates / hours in filenames -------------------------------------------------

@dataclass(frozen=True)
class FileDateHint:
    """Что удалось вытащить из имени файла."""

    day: date | None = None
    hour: int | None = None  # 0..23 если есть

    @property
    def has_day(self) -> bool:
        return self.day is not None


_FILENAME_EXTRACTORS: list[tuple[re.Pattern[str], str]] = [
    # service.2026-08-04-14... (hourly)
    (re.compile(r"(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})-(?P<h>\d{2})(?:\D|$)"), "ymdH"),
    # service.2026-08-04_01 / service.2026-08-04.log
    (re.compile(r"(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})(?:\D|$)"), "ymd"),
    # 20260804 or 2026080414
    (re.compile(r"(?P<y>\d{4})(?P<m>\d{2})(?P<d>\d{2})(?P<h>\d{2})?(?:\D|$)"), "ymdHopt"),
    # 04.08.2026
    (re.compile(r"(?P<d>\d{2})\.(?P<m>\d{2})\.(?P<y>\d{4})(?:\D|$)"), "dmy"),
    # path .../2026/08/04/...
    (re.compile(r"[/\\](?P<y>\d{4})[/\\](?P<m>\d{2})[/\\](?P<d>\d{2})(?:[/\\]|$)"), "ymd"),
]


def _hint_from_groups(kind: str, m: re.Match[str]) -> FileDateHint | None:
    try:
        if kind in ("ymd", "ymdH", "ymdHopt"):
            y, mo, d = int(m.group("y")), int(m.group("m")), int(m.group("d"))
            hour = None
            if kind == "ymdH":
                hour = int(m.group("h"))
            elif kind == "ymdHopt" and m.groupdict().get("h"):
                hour = int(m.group("h"))
            day = date(y, mo, d)
            if hour is not None and not (0 <= hour <= 23):
                hour = None
            return FileDateHint(day=day, hour=hour)
        if kind == "dmy":
            return FileDateHint(
                day=date(int(m.group("y")), int(m.group("m")), int(m.group("d")))
            )
    except ValueError:
        return None
    return None


def extract_filename_date(
    name: str,
    *,
    extra_patterns: Iterable[str] = (),
) -> FileDateHint:
    """Извлечь день (и опционально час) из имени/пути файла."""
    for spec in extra_patterns:
        # REGEX with named groups y,m,d[,h] OR REGEX|kind
        if "|" in spec and not spec.startswith("("):
            rx_s, kind = spec.rsplit("|", 1)
            rx = re.compile(rx_s)
            m = rx.search(name)
            if m:
                hint = _hint_from_groups(kind.strip(), m)
                if hint and hint.has_day:
                    return hint
        else:
            rx = re.compile(spec)
            m = rx.search(name)
            if m and {"y", "m", "d"} <= set(m.re.groupindex):
                g = m.groupdict()
                try:
                    day = date(int(g["y"]), int(g["m"]), int(g["d"]))
                    hour = int(g["h"]) if g.get("h") not in (None, "") else None
                    if hour is not None and not (0 <= hour <= 23):
                        hour = None
                    return FileDateHint(day=day, hour=hour)
                except ValueError:
                    pass

    for rx, kind in _FILENAME_EXTRACTORS:
        m = rx.search(name)
        if not m:
            continue
        hint = _hint_from_groups(kind, m)
        if hint and hint.has_day:
            return hint
    return FileDateHint()


def file_may_intersect_window(
    hint: FileDateHint,
    start: datetime,
    end: datetime,
    *,
    include_undated: bool = True,
) -> bool:
    """Грубый отсев файлов по дате в имени до открытия содержимого."""
    if not hint.has_day:
        return include_undated
    assert hint.day is not None
    if hint.hour is not None:
        file_start = datetime.combine(hint.day, time(hint.hour, 0, 0))
        file_end = file_start + timedelta(hours=1) - timedelta(microseconds=1)
    else:
        file_start = datetime.combine(hint.day, time.min)
        file_end = datetime.combine(hint.day, time.max)
    return file_start <= end and file_end >= start


def parse_flexible_datetime(value: str, *, default_time: time | None = None) -> datetime:
    text = value.strip()
    formats = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M",
        "%d.%m.%Y %H:%M:%S",
        "%d.%m.%Y %H:%M",
        "%Y-%m-%d",
        "%d.%m.%Y",
        "%Y%m%d",
    )
    for fmt in formats:
        try:
            dt = datetime.strptime(text, fmt)
            if fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y%m%d") and default_time is not None:
                return datetime.combine(dt.date(), default_time)
            return dt
        except ValueError:
            continue
    raise ValueError(f"Не удалось разобрать дату/время: {value!r}")
