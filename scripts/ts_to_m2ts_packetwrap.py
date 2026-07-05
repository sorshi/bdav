#!/usr/bin/env python3
from __future__ import annotations

import argparse
import glob
import shutil
import sys
from pathlib import Path


def detect_packet_mode(path: Path, sample_packets: int = 4096) -> int:
    with path.open("rb") as f:
        sample = f.read(192 * sample_packets)
    if not sample:
        return 0

    def score_188(buf: bytes) -> int:
        score = 0
        limit = len(buf) // 188
        for i in range(limit):
            if buf[i * 188] == 0x47:
                score += 1
        return score

    def score_192(buf: bytes) -> int:
        score = 0
        limit = len(buf) // 192
        for i in range(limit):
            off = i * 192 + 4
            if off < len(buf) and buf[off] == 0x47:
                score += 1
        return score

    s188 = score_188(sample)
    s192 = score_192(sample)
    if s188 == 0 and s192 == 0:
        return 0
    return 188 if s188 >= s192 else 192


def wrap_188_to_192(src: Path, dst: Path, ats_start: int, ats_step: int) -> tuple[int, int]:
    packet_count = 0
    ats = ats_start & 0x3FFFFFFF
    with src.open("rb") as fi, dst.open("wb") as fo:
        while True:
            pkt = fi.read(188)
            if not pkt:
                break
            if len(pkt) != 188:
                raise RuntimeError(f"input has non-188 tail bytes: {src}")
            if pkt[0] != 0x47:
                raise RuntimeError(f"TS sync byte not found at packet {packet_count}: {src}")
            hdr = ((ats & 0x3FFFFFFF) << 2).to_bytes(4, "big")
            fo.write(hdr)
            fo.write(pkt)
            ats = (ats + ats_step) & 0x3FFFFFFF
            packet_count += 1
    return packet_count, ats


def run() -> int:
    parser = argparse.ArgumentParser(description="Convert 188-byte TS packets to 192-byte M2TS by packet wrapping.")
    parser.add_argument(
        "--source-glob",
        default="/mnt/ryzen5/今期/完結/アルマちゃんは家族になりたい/*.ts",
        help="Input glob pattern for TS/M2TS files",
    )
    parser.add_argument("--out-dir", default="/home/jplcom/bdav-iso/m2ts_wrap", help="Output directory")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing output files")
    parser.add_argument("--ats-start", type=int, default=0, help="Initial 30-bit ATS value")
    parser.add_argument("--ats-step", type=int, default=1, help="ATS increment per packet")
    args = parser.parse_args()

    if args.ats_step <= 0:
        raise RuntimeError("--ats-step must be > 0")

    matched = sorted(Path(p) for p in glob.glob(args.source_glob))
    if not matched:
        raise RuntimeError(f"no input files matched: {args.source_glob}")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    for src in matched:
        if not src.is_file():
            continue
        dst = out_dir / f"{src.stem}.m2ts"
        if dst.exists():
            if not args.overwrite:
                raise RuntimeError(f"output exists (use --overwrite): {dst}")
            dst.unlink()

        mode = detect_packet_mode(src)
        if mode == 192:
            shutil.copy2(src, dst)
            print(f"[INFO] copied 192-byte packet source as-is: {src} -> {dst}")
            continue
        if mode != 188:
            raise RuntimeError(f"failed to detect packet mode (188/192): {src}")

        packets, _ = wrap_188_to_192(src, dst, ats_start=args.ats_start, ats_step=args.ats_step)
        print(f"[INFO] wrapped {packets} packets: {src} -> {dst}")

    print(f"[INFO] done: {len(matched)} file(s)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
