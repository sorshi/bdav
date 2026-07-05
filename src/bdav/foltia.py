"""foltia ANIME LOCKER 録画ファイル名パース.

foltia の録画ファイル名形式は概ね以下:
    {TID}-{EpNo}-{YYYYMMDD-HHMM}-...{.ts|.m2ts|.m2t|.mts}

例:
    7581-1-20260405-0100-30-BS11-アニメA.ts
        TID=7581, EpNo=1, recorded 2026-04-05 01:00, ch=BS11

EpNo が "null" / 欠落 / 数値以外の場合は review_required=True を付与し、
呼び出し側がフォールバック処理 (ファイル名 stem を subtitle に流用 等) を行う。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

TS_SUFFIXES = {".ts", ".m2ts", ".mts", ".m2t"}


@dataclass
class FoltiaFileInfo:
    path: Path
    tid: int | None
    episode_no: int | None
    review_required: bool = False
    warnings: list[str] = field(default_factory=list)


def scan_input_dir(input_dir: Path) -> list[FoltiaFileInfo]:
    if not input_dir.exists() or not input_dir.is_dir():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")

    results: list[FoltiaFileInfo] = []
    for path in sorted(input_dir.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in TS_SUFFIXES:
            continue
        results.append(parse_foltia_filename(path))

    if not results:
        raise FileNotFoundError(f"No TS files found in: {input_dir}")

    results.sort(
        key=lambda x: (
            x.episode_no is None,
            x.episode_no if x.episode_no is not None else 10**9,
            x.path.name,
        )
    )
    return results


def parse_foltia_filename(path: Path) -> FoltiaFileInfo:
    stem = path.stem
    parts = stem.split("-")

    warnings: list[str] = []
    review_required = False

    tid: int | None = None
    episode_no: int | None = None

    if not parts:
        warnings.append(f"filename parse failed: {path.name}")
        return FoltiaFileInfo(
            path=path, tid=None, episode_no=None, review_required=True, warnings=warnings
        )

    tid_raw = parts[0].strip()
    if tid_raw.isdigit():
        tid = int(tid_raw)
    else:
        warnings.append(f"tid parse failed: {path.name}")
        review_required = True

    if len(parts) < 2:
        warnings.append(f"episode column missing: {path.name}")
        review_required = True
    else:
        ep_raw = parts[1].strip()
        if ep_raw == "" or ep_raw.lower() == "null":
            episode_no = None
            warnings.append(f"episode is null: {path.name}")
            review_required = True
        elif ep_raw.isdigit():
            episode_no = int(ep_raw)
        else:
            warnings.append(f"episode parse failed: {path.name}")
            review_required = True

    return FoltiaFileInfo(
        path=path,
        tid=tid,
        episode_no=episode_no,
        review_required=review_required,
        warnings=warnings,
    )
