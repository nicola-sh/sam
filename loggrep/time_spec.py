from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from loggrep.config import TimeSpec
from loggrep.dates import parse_flexible_datetime


@dataclass(frozen=True)
class TimeWindow:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.end < self.start:
            object.__setattr__(self, "start", self.end)
            object.__setattr__(self, "end", self.start)

    def contains(self, ts: datetime) -> bool:
        return self.start <= ts <= self.end


_LAST_RE = re.compile(
    r"^\s*(?:last\s*)?(\d+)\s*([smhd])\s*$",
    re.IGNORECASE,
)


def parse_duration(text: str) -> timedelta:
    m = _LAST_RE.match(text.strip())
    if not m:
        raise ValueError(
            f"Некорректная длительность {text!r}; ожидается 30m, 1h, 2d, 15s"
        )
    n = int(m.group(1))
    unit = m.group(2).lower()
    if unit == "s":
        return timedelta(seconds=n)
    if unit == "m":
        return timedelta(minutes=n)
    if unit == "h":
        return timedelta(hours=n)
    if unit == "d":
        return timedelta(days=n)
    raise ValueError(f"Неизвестная единица длительности: {unit}")


def resolve_time_window(
    spec: TimeSpec,
    *,
    now: datetime | None = None,
) -> TimeWindow:
    """Собрать окно из last и/или from/to.

    Приоритет:
    - disable → очень широкое окно (для discover не режем по имени, см. run)
    - если задан last → [now-last, now]
    - иначе from/to; недостающий край = начало/конец суток или now
    - если ничего не задано → last 1h
    """
    ref = now or datetime.now().replace(microsecond=0)

    if spec.disable:
        # Широкий sentinel: discover при disable не фильтрует по дате имени
        return TimeWindow(
            start=datetime(1970, 1, 1),
            end=datetime(2099, 12, 31, 23, 59, 59),
        )

    if spec.last:
        delta = parse_duration(spec.last)
        return TimeWindow(start=ref - delta, end=ref)

    if spec.time_from or spec.time_to:
        start = (
            parse_flexible_datetime(spec.time_from, default_time=time.min)
            if spec.time_from
            else datetime.combine(ref.date(), time.min)
        )
        end = (
            parse_flexible_datetime(spec.time_to, default_time=time.max.replace(microsecond=0))
            if spec.time_to
            else ref
        )
        return TimeWindow(start=start, end=end)

    return TimeWindow(start=ref - timedelta(hours=1), end=ref)
