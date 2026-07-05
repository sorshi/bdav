#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--ref-dir", required=True, help="reference BDAV dir (e.g. chotBDAV output)")
    p.add_argument("--test-dir", required=True, help="test BDAV dir (e.g. bdav build output)")
    p.add_argument("--output", required=False, help="optional JSON output path")
    return p.parse_args()


def first_file(path: Path, pattern: str) -> Path | None:
    items = sorted(path.glob(pattern))
    if not items:
        return None
    return items[0]


def all_files(path: Path, pattern: str) -> list[Path]:
    return sorted(path.glob(pattern))


def compare_pair(ref: Path, test: Path) -> dict:
    a = ref.read_bytes()
    b = test.read_bytes()
    m = min(len(a), len(b))
    diffs = [i for i in range(m) if a[i] != b[i]]
    return {
        "ref": str(ref),
        "test": str(test),
        "ref_len": len(a),
        "test_len": len(b),
        "diff_count": len(diffs),
        "first_diff_offsets": diffs[:40],
    }


def main() -> None:
    args = parse_args()
    ref_dir = Path(args.ref_dir).expanduser().resolve()
    test_dir = Path(args.test_dir).expanduser().resolve()

    targets = [
        ("clpi", "CLIPINF/*.clpi"),
        ("rpls", "PLAYLIST/*.rpls"),
        ("info", "info.bdav"),
    ]

    report: dict[str, object] = {
        "ref_dir": str(ref_dir),
        "test_dir": str(test_dir),
        "results": {},
    }
    results: dict[str, dict | None] = {}
    for key, pattern in targets:
        ref_files = all_files(ref_dir, pattern)
        test_files = all_files(test_dir, pattern)
        if not ref_files or not test_files:
            results[key] = None
            continue
        if "*" not in pattern:
            results[key] = compare_pair(ref_files[0], test_files[0])
            continue

        ref_map = {str(p.relative_to(ref_dir)): p for p in ref_files}
        test_map = {str(p.relative_to(test_dir)): p for p in test_files}
        common = sorted(set(ref_map.keys()) & set(test_map.keys()))
        missing_ref = sorted(set(test_map.keys()) - set(ref_map.keys()))
        missing_test = sorted(set(ref_map.keys()) - set(test_map.keys()))
        entries = [compare_pair(ref_map[rel], test_map[rel]) for rel in common]

        results[key] = {
            "count_ref": len(ref_files),
            "count_test": len(test_files),
            "count_common": len(common),
            "missing_in_ref": missing_ref,
            "missing_in_test": missing_test,
            "entries": entries,
            "diff_count_total": sum(int(e["diff_count"]) for e in entries),
        }
    report["results"] = results

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.output:
        out = Path(args.output).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote: {out}")


if __name__ == "__main__":
    main()
