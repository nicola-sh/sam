from __future__ import annotations

import glob as globlib
from dataclasses import dataclass
from pathlib import Path

from loggrep.config import DiscoverySpec, SourceSpec
from loggrep.dates import extract_filename_date, file_may_intersect_window
from loggrep.time_spec import TimeWindow


@dataclass(frozen=True)
class CandidateFile:
    path: Path
    day: object | None = None
    hour: int | None = None


def discover_files(
    sources: tuple[SourceSpec, ...],
    window: TimeWindow,
    discovery: DiscoverySpec,
    *,
    skip_date_prune: bool = False,
) -> list[CandidateFile]:
    seen: set[Path] = set()
    out: list[CandidateFile] = []

    for src in sources:
        matches = globlib.glob(src.glob, recursive=src.recursive)
        for raw in matches:
            path = Path(raw)
            try:
                if not path.is_file():
                    continue
            except OSError:
                continue
            resolved = path.resolve() if discovery.follow_symlinks else path
            key = resolved
            if key in seen:
                continue
            seen.add(key)

            hint = extract_filename_date(
                str(path),
                extra_patterns=discovery.filename_date_patterns,
            )
            if not skip_date_prune and not file_may_intersect_window(
                hint,
                window.start,
                window.end,
                include_undated=discovery.include_undated,
            ):
                continue
            out.append(CandidateFile(path=path, day=hint.day, hour=hint.hour))

    out.sort(key=lambda c: (str(c.day or ""), c.hour if c.hour is not None else -1, str(c.path)))
    return out
