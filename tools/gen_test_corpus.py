#!/usr/bin/env python3
"""検証用テストコーパス生成。

ffmpegでPT3録画相当の構成バリエーションを生成し、188->192 wrap、
PMT拡張(字幕/データPID追加)、EIT注入を行って .m2ts を出力する。

Usage: python3 tools/gen_test_corpus.py --out /tmp/bdav_corpus [--quick]
"""

from __future__ import annotations

import argparse
import struct
import subprocess
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from bdav.arib_text import encode_arib  # noqa: E402
from bdav.bdav_writer import wrap_188_to_192  # noqa: E402


def run_ffmpeg(out: Path, seconds: int, *, vcodec: str = "mpeg2video", acodec: str = "aac",
               tsid: int = 0x7FE2, onid: int = 0x7FE8, sid: int = 333,
               pmt_pid: int = 0x01F0, start_pid: int = 0x0100, extra: list[str] | None = None) -> None:
    if out.exists():
        return
    vflags = ["-c:v", vcodec, "-b:v", "6M", "-maxrate", "8M", "-bufsize", "4M", "-g", "15"]
    if vcodec == "mpeg2video":
        vflags += ["-flags", "+ilme+ildct"]
    if vcodec == "libx264":
        vflags += ["-preset", "veryfast", "-x264-params", "keyint=30:min-keyint=30:scenecut=0"]
    aflags = {"aac": ["-c:a", "aac", "-b:a", "192k"],
              "mp2": ["-c:a", "mp2", "-b:a", "192k"],
              "ac3": ["-c:a", "ac3", "-b:a", "192k"]}[acodec]
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", f"testsrc2=size=1440x1080:rate=30000/1001",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", str(seconds), *vflags, *aflags, "-ar", "48000",
        "-muxrate", "9M",
        "-mpegts_transport_stream_id", str(tsid),
        "-mpegts_original_network_id", str(onid),
        "-mpegts_service_id", str(sid),
        "-mpegts_pmt_start_pid", str(pmt_pid),
        "-mpegts_start_pid", str(start_pid),
        *(extra or []),
        "-f", "mpegts", str(out),
    ]
    subprocess.run(cmd, check=True)


def crc32_mpeg(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


def make_section_packets(pid: int, section: bytes, cc_start: int = 0) -> list[bytes]:
    """PSI section -> TS packets (pointer_field付き)."""
    payload = bytes([0]) + section
    pkts = []
    pos = 0
    cc = cc_start
    first = True
    while pos < len(payload):
        chunk = payload[pos : pos + 184]
        header = bytes([
            0x47,
            (0x40 if first else 0) | pid >> 8,
            pid & 0xFF,
            0x10 | (cc & 0x0F),
        ])
        pkts.append(header + chunk + b"\xff" * (184 - len(chunk)))
        pos += 184
        cc += 1
        first = False
    return pkts


def build_eit_pf(service_id: int, tsid: int, onid: int, event_name: str) -> bytes:
    """EIT p/f (table_id 0x4E, section 0=present) with short_event_descriptor."""
    name = encode_arib(event_name, 191)
    desc = bytes([0x4D, 4 + len(name) + 1]) + b"jpn" + bytes([len(name)]) + name + bytes([0])
    # event: id(2) start_time(5) duration(3) status/loop(2)
    event = struct.pack(">H", 1) + bytes.fromhex("E5DC213000") + bytes.fromhex("003000")
    event += struct.pack(">H", 0x8000 | len(desc)) + desc  # running_status=4
    body = struct.pack(">HBB", service_id, 0xC1, 0)  # sid, ver/cur, sec#
    body += bytes([1])  # last_section_number
    body += struct.pack(">HH", tsid, onid)
    body += bytes([1, 0x4E])  # segment_last_section, last_table_id
    body += event
    sec = bytes([0x4E]) + struct.pack(">H", 0xF000 | (len(body) + 4)) + body
    return sec + struct.pack(">I", crc32_mpeg(sec))


def inject_packets_every(ts: Path, out: Path, pkts: list[bytes], interval: int) -> None:
    """188byte TSへ追加パケット列をintervalパケット毎に挿入する。"""
    data = ts.read_bytes()
    n = len(data) // 188
    blob = b"".join(pkts)
    with out.open("wb") as f:
        for i in range(n):
            f.write(data[i * 188 : (i + 1) * 188])
            if i % interval == interval - 1:
                f.write(blob)


def add_pmt_streams(ts: Path, out: Path, pmt_pid: int, extra_streams: list[tuple[int, int]]) -> None:
    """既存TSのPMTを書き換え、ES(字幕/データ等)を追加する。"""
    data = bytearray(ts.read_bytes())
    n = len(data) // 188
    new_pmt_payload = None
    for i in range(n):
        off = i * 188
        pid = (data[off + 1] & 0x1F) << 8 | data[off + 2]
        if pid != pmt_pid:
            continue
        if new_pmt_payload is None:
            poff = off + 4
            ptr = data[poff]
            sec_off = poff + 1 + ptr
            sec = bytes(data[sec_off : off + 188])
            slen = ((sec[1] & 0x0F) << 8 | sec[2]) + 3
            sec = sec[:slen]
            body = bytearray(sec[:-4])
            for spid, stype in extra_streams:
                body += bytes([stype, 0xE0 | spid >> 8, spid & 0xFF, 0xF0, 0x00])
            body[1] = 0xB0 | (len(body) + 4 - 3) >> 8
            body[2] = (len(body) + 4 - 3) & 0xFF
            newsec = bytes(body) + struct.pack(">I", crc32_mpeg(bytes(body)))
            new_pmt_payload = bytes([0]) + newsec
            if len(new_pmt_payload) > 184:
                raise ValueError("PMT too large for single packet")
        data[off + 4 : off + 188] = new_pmt_payload + b"\xff" * (184 - len(new_pmt_payload))
    out.write_bytes(bytes(data))


def concat_with_discontinuity(a: Path, b: Path, out: Path) -> None:
    out.write_bytes(a.read_bytes() + b.read_bytes())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("/tmp/bdav_corpus"))
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    out = args.out
    (out / "ts").mkdir(parents=True, exist_ok=True)
    (out / "m2ts").mkdir(exist_ok=True)
    sec = 60 if not args.quick else 20

    cases: dict[str, Path] = {}

    base = out / "ts" / "base90.ts"
    run_ffmpeg(base, 90)
    cases["mpeg2_aac_90"] = base

    mp2 = out / "ts" / "mp2_60.ts"
    run_ffmpeg(mp2, sec, acodec="mp2")
    cases["mpeg2_mp2_60"] = mp2

    ac3 = out / "ts" / "ac3_60.ts"
    run_ffmpeg(ac3, sec, acodec="ac3")
    cases["mpeg2_ac3_60"] = ac3

    h264 = out / "ts" / "h264_60.ts"
    run_ffmpeg(h264, sec, vcodec="libx264")
    cases["h264_aac_60"] = h264

    short3 = out / "ts" / "short3.ts"
    run_ffmpeg(short3, 3)
    cases["short3"] = short3

    # PT3風: 字幕(0x06)/データ(0x0d) ESをPMTに追加 + 当該PIDのダミーパケット挿入
    pt3 = out / "ts" / "pt3like_90.ts"
    if not pt3.exists():
        tmp = out / "ts" / "_pt3_pmt.ts"
        add_pmt_streams(base, tmp, 0x01F0, [(0x0130, 0x06), (0x0138, 0x0D)])
        filler = []
        for pid in (0x0130, 0x0138):
            filler.append(bytes([0x47, pid >> 8, pid & 0xFF, 0x10]) + b"\xff" * 184)
        inject_packets_every(tmp, pt3, filler, 5000)
        tmp.unlink()
    cases["pt3like_90"] = pt3

    # EIT入り: 番組名/開始時刻/長さを放送波同様に乗せる
    eit = out / "ts" / "eit_90.ts"
    if not eit.exists():
        sec_eit = build_eit_pf(333, 0x7FE2, 0x7FE8, "はじめまして　テスト番組")
        pkts = make_section_packets(0x12, sec_eit)
        inject_packets_every(base, eit, pkts, 3000)
    cases["eit_90"] = eit

    # 不連続(PCR/PTSリセット)
    disc = out / "ts" / "disc_120.ts"
    if not disc.exists():
        concat_with_discontinuity(out / "ts" / "mp2_60.ts", out / "ts" / "ac3_60.ts", disc)
    cases["disc_120"] = disc

    for name, ts in cases.items():
        m2ts = out / "m2ts" / f"{name}.m2ts"
        if not m2ts.exists():
            wrap_188_to_192(ts, m2ts)
        print("ready:", m2ts)


if __name__ == "__main__":
    main()
