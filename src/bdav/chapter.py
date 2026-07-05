from __future__ import annotations

from dataclasses import dataclass


@dataclass
class EpisodeTiming:
    subtitle: str
    start_sec: float
    duration_sec: float
    chapter_mode: str
    chapter_value: int | str | None


def build_chapter_points(episodes: list[EpisodeTiming]) -> list[float]:
    points: list[float] = [0.0]

    for ep in episodes:
        if ep.start_sec > 0:
            points.append(ep.start_sec)

        rel_points: list[float] = []
        mode = ep.chapter_mode
        value = ep.chapter_value

        if mode == "interval":
            try:
                interval = int(value) if value is not None else 0
            except ValueError:
                interval = 0
            if interval > 0:
                t = interval
                while t < ep.duration_sec:
                    rel_points.append(float(t))
                    t += interval
        elif mode == "times" and isinstance(value, str):
            for token in value.split(";"):
                token = token.strip()
                if not token:
                    continue
                sec = parse_hhmmss_to_sec(token)
                if sec is None:
                    continue
                if 0 < sec < ep.duration_sec:
                    rel_points.append(sec)

        for rel in rel_points:
            points.append(ep.start_sec + rel)

    uniq = sorted({round(p, 3) for p in points if p >= 0})
    if 0.0 not in uniq:
        uniq.insert(0, 0.0)
    return uniq


def parse_hhmmss_to_sec(text: str) -> float | None:
    parts = text.split(":")
    if len(parts) != 3:
        return None
    try:
        hh = int(parts[0])
        mm = int(parts[1])
        ss = float(parts[2])
    except ValueError:
        return None
    if hh < 0 or mm < 0 or ss < 0:
        return None
    return hh * 3600 + mm * 60 + ss


def format_sec_to_hhmmss_mmm(sec: float) -> str:
    if sec < 0:
        sec = 0
    ms = int(round(sec * 1000.0))
    hh = ms // 3_600_000
    ms %= 3_600_000
    mm = ms // 60_000
    ms %= 60_000
    ss = ms // 1000
    mmm = ms % 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d}.{mmm:03d}"
