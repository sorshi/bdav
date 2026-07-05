#!/usr/bin/env python3
"""Dump BDAV metadata files (.clpi / .rpls / info.bdav) as structured fields.

BDAV (BD-RE Part3 v1.0) 系のバイナリを規格構造に従って解読する。
chotBDAV.exe が生成するファイル(M2TS0100/PLST0100/BDAV0100)を対象とし、
全バイトを説明できることを目標にする(未解読領域は unknown として表示)。

Usage:
  python3 tools/bdav_dump.py FILE [FILE...]
  python3 tools/bdav_dump.py --diff FILE1 FILE2   # field-level diff
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path


def be(data: bytes, off: int, size: int) -> int:
    return int.from_bytes(data[off : off + size], "big")


@dataclass
class FieldLog:
    """Records every byte range that has been interpreted."""

    size: int
    entries: list[tuple[int, int, str, str]] = field(default_factory=list)

    def add(self, off: int, length: int, name: str, value: str) -> None:
        self.entries.append((off, length, name, value))

    def coverage_gaps(self) -> list[tuple[int, int]]:
        covered = sorted((o, o + l) for o, l, _, _ in self.entries)
        gaps = []
        pos = 0
        for start, end in covered:
            if start > pos:
                gaps.append((pos, start))
            pos = max(pos, end)
        if pos < self.size:
            gaps.append((pos, self.size))
        return gaps


class Reader:
    def __init__(self, data: bytes, log: FieldLog):
        self.data = data
        self.log = log

    def u(self, off: int, size: int, name: str, fmt: str = "0x{:x}") -> int:
        v = be(self.data, off, size)
        self.log.add(off, size, name, fmt.format(v))
        return v

    def raw(self, off: int, size: int, name: str) -> bytes:
        v = self.data[off : off + size]
        self.log.add(off, size, name, v.hex())
        return v

    def text(self, off: int, size: int, name: str) -> str:
        v = self.data[off : off + size].decode("ascii", "replace")
        self.log.add(off, size, name, repr(v))
        return v

    def zeros(self, off: int, size: int, name: str) -> None:
        v = self.data[off : off + size]
        desc = "zeros" if not any(v) else "NONZERO: " + v.hex()
        self.log.add(off, size, name, desc)


def dump_clpi(data: bytes) -> FieldLog:
    log = FieldLog(len(data))
    r = Reader(data, log)
    r.text(0, 8, "type_indicator+version")
    seq_start = r.u(0x08, 4, "SequenceInfo_start_address")
    prog_start = r.u(0x0C, 4, "ProgramInfo_start_address")
    cpi_start = r.u(0x10, 4, "CPI_start_address")
    mark_start = r.u(0x14, 4, "ClipMark_start_address")
    r.zeros(0x18, 0x28 - 0x18, "reserved(header)")

    # ClipInfo
    ci_len = r.u(0x28, 4, "ClipInfo.length", "{}")
    r.u(0x2C, 2, "ClipInfo.reserved")
    r.u(0x2E, 1, "ClipInfo.clip_stream_type", "{}")
    r.u(0x2F, 1, "ClipInfo.application_type", "{}")
    r.u(0x30, 4, "ClipInfo.is_ATC_delta/reserved")
    r.u(0x34, 4, "ClipInfo.TS_recording_rate", "{}")
    r.u(0x38, 4, "ClipInfo.num_of_source_packets", "{}")
    r.zeros(0x3C, 128, "ClipInfo.reserved(128)")
    tsinfo_len = r.u(0xBC, 2, "TS_type_info.length", "{}")
    base = 0xBE
    r.u(base, 1, "TS_type_info.validity_flags")
    r.raw(base + 1, 1, "TS_type_info.[1]")
    r.raw(base + 2, 4, "TS_type_info.format_identifier?")
    r.u(base + 6, 2, "TS_type_info.network_id?")
    r.u(base + 8, 2, "TS_type_info.transport_stream_id?")
    r.raw(base + 10, 1, "TS_type_info.[10]")
    r.text(base + 11, 3, "TS_type_info.country?")
    r.raw(base + 14, tsinfo_len - 14, "TS_type_info.tail")
    pos = base + tsinfo_len
    if pos < seq_start:
        r.zeros(pos, seq_start - pos, "padding(ClipInfo->SequenceInfo)")

    # SequenceInfo
    si_len = r.u(seq_start, 4, "SequenceInfo.length", "{}")
    p = seq_start + 4
    r.u(p, 1, "SequenceInfo.reserved")
    natc = r.u(p + 1, 1, "SequenceInfo.num_of_ATC_sequences", "{}")
    p += 2
    for a in range(natc):
        r.u(p, 4, f"ATC[{a}].SPN_ATC_start", "{}")
        nstc = r.u(p + 4, 1, f"ATC[{a}].num_of_STC_sequences", "{}")
        r.u(p + 5, 1, f"ATC[{a}].offset_STC_id", "{}")
        p += 6
        for s in range(nstc):
            r.u(p, 2, f"ATC[{a}].STC[{s}].PCR_PID")
            r.u(p + 2, 4, f"ATC[{a}].STC[{s}].SPN_STC_start", "{}")
            st = r.u(p + 6, 4, f"ATC[{a}].STC[{s}].presentation_start_time", "{}")
            en = r.u(p + 10, 4, f"ATC[{a}].STC[{s}].presentation_end_time", "{}")
            log.add(p + 6, 0, f"ATC[{a}].STC[{s}].(times in sec)", f"{st/45000:.3f}..{en/45000:.3f} dur={(en-st)/45000:.3f}")
            p += 14
    if p < prog_start:
        r.zeros(p, prog_start - p, "padding(SequenceInfo->ProgramInfo)")

    # ProgramInfo
    pi_len = r.u(prog_start, 4, "ProgramInfo.length", "{}")
    p = prog_start + 4
    r.u(p, 1, "ProgramInfo.reserved")
    nps = r.u(p + 1, 1, "ProgramInfo.num_of_program_sequences", "{}")
    p += 2
    for i in range(nps):
        r.u(p, 4, f"PS[{i}].SPN_program_sequence_start", "{}")
        r.u(p + 4, 2, f"PS[{i}].program_map_PID")
        nstr = r.u(p + 6, 1, f"PS[{i}].num_of_streams_in_ps", "{}")
        r.u(p + 7, 1, f"PS[{i}].num_of_groups", "{}")
        p += 8
        for s in range(nstr):
            r.u(p, 2, f"PS[{i}].stream[{s}].PID")
            slen = r.u(p + 2, 1, f"PS[{i}].stream[{s}].sci_length", "{}")
            r.u(p + 3, 1, f"PS[{i}].stream[{s}].coding_type")
            if slen > 1:
                r.raw(p + 4, slen - 1, f"PS[{i}].stream[{s}].attrs")
            p += 3 + slen
    if p < cpi_start:
        r.zeros(p, cpi_start - p, "padding(ProgramInfo->CPI)")

    # CPI / EP_map
    cpi_len = r.u(cpi_start, 4, "CPI.length", "{}")
    r.u(cpi_start + 4, 2, "CPI.reserved+CPI_type", "{}")
    ep_base = cpi_start + 6
    r.u(ep_base, 1, "EP_map.reserved")
    npid = r.u(ep_base + 1, 1, "EP_map.num_of_stream_PIDs", "{}")
    p = ep_base + 2
    pid_meta = []
    for i in range(npid):
        pid = r.u(p, 2, f"EP_map.pid[{i}].stream_PID")
        bits = be(data, p + 2, 6)  # 10 reserved + 4 type + 16 coarse + 18 fine
        ep_type = (bits >> 34) & 0xF
        ncoarse = (bits >> 18) & 0xFFFF
        nfine = bits & 0x3FFFF
        log.add(p + 2, 6, f"EP_map.pid[{i}].type/ncoarse/nfine", f"type={ep_type} coarse={ncoarse} fine={nfine}")
        addr = r.u(p + 8, 4, f"EP_map.pid[{i}].start_address", "{}")
        pid_meta.append((pid, ep_type, ncoarse, nfine, addr))
        p += 12
    for i, (pid, ep_type, ncoarse, nfine, addr) in enumerate(pid_meta):
        t = ep_base + addr
        fine_start = r.u(t, 4, f"EP[{i}].EP_fine_table_start_address", "{}")
        p = t + 4
        coarse = []
        for c in range(ncoarse):
            v1 = be(data, p, 4)
            spn = be(data, p + 4, 4)
            ref_fine = v1 >> 14
            pts_c = v1 & 0x3FFF
            coarse.append((ref_fine, pts_c, spn))
            if c < 3 or c >= ncoarse - 2:
                log.add(p, 8, f"EP[{i}].coarse[{c}]", f"ref_fine={ref_fine} pts_coarse={pts_c} spn={spn}")
            else:
                log.add(p, 8, f"EP[{i}].coarse[{c}]", "(...)")
            p += 8
        p = t + fine_start
        for f_ in range(nfine):
            v = be(data, p, 4)
            top4 = v >> 28
            pts_f = (v >> 17) & 0x7FF
            spn_f = v & 0x1FFFF
            if f_ < 5 or f_ >= nfine - 2:
                log.add(p, 4, f"EP[{i}].fine[{f_}]", f"top4={top4} pts_fine={pts_f} spn_fine={spn_f}")
            else:
                log.add(p, 4, f"EP[{i}].fine[{f_}]", "(...)")
            p += 4
    end_cpi = cpi_start + 4 + cpi_len
    if p < end_cpi:
        r.zeros(p, end_cpi - p, "padding(CPI tail)")
    if end_cpi < mark_start:
        r.zeros(end_cpi, mark_start - end_cpi, "padding(CPI->ClipMark)")

    # ClipMark
    r.u(mark_start, 4, "ClipMark.length", "{}")
    return log


ADR_APPINFO = 0x28


def arib_preview(b: bytes) -> str:
    return b.hex() + " (" + "".join(chr(x) if 0x20 <= x < 0x7F else "." for x in b) + ")"


def dump_rpls(data: bytes) -> FieldLog:
    log = FieldLog(len(data))
    r = Reader(data, log)
    r.text(0, 8, "type_indicator+version")
    pl_start = r.u(0x08, 4, "PlayList_start_address")
    mark_start = r.u(0x0C, 4, "PlayListMark_start_address")
    mp_start = r.u(0x10, 4, "MakersPrivateData_start_address")
    r.zeros(0x14, 0x28 - 0x14, "reserved(header)")

    # AppInfoPlayList (UIAppInfoBDAV相当)
    ai = ADR_APPINFO
    ai_len = r.u(ai, 4, "AppInfo.length", "{}")
    r.raw(ai + 4, 4, "AppInfo.[+4..7]")  # 00 00 01 00
    r.u(ai + 0x08, 1, "AppInfo.timezone", "{}")
    r.raw(ai + 0x09, 1, "AppInfo.[+9]")
    r.raw(ai + 0x0A, 2, "AppInfo.rec_year(BCD)")
    r.raw(ai + 0x0C, 1, "AppInfo.rec_month(BCD)")
    r.raw(ai + 0x0D, 1, "AppInfo.rec_day(BCD)")
    r.raw(ai + 0x0E, 1, "AppInfo.rec_hour(BCD)")
    r.raw(ai + 0x0F, 1, "AppInfo.rec_min(BCD)")
    r.raw(ai + 0x10, 1, "AppInfo.rec_sec(BCD)")
    r.raw(ai + 0x11, 1, "AppInfo.dur_hour(BCD)")
    r.raw(ai + 0x12, 1, "AppInfo.dur_min(BCD)")
    r.raw(ai + 0x13, 1, "AppInfo.dur_sec(BCD)")
    r.u(ai + 0x14, 2, "AppInfo.maker_ID")
    r.u(ai + 0x16, 2, "AppInfo.maker_model_code")
    r.u(ai + 0x18, 2, "AppInfo.channel_number", "{}")
    r.raw(ai + 0x1A, 1, "AppInfo.[+0x1a]")
    chname_len = data[ai + 0x1B]
    log.add(ai + 0x1B, 1, "AppInfo.channel_name.len", str(chname_len))
    log.add(ai + 0x1C, 20, "AppInfo.channel_name", arib_preview(data[ai + 0x1C : ai + 0x1C + chname_len]))
    pname_len = data[ai + 0x30]
    log.add(ai + 0x30, 1, "AppInfo.program_name.len", str(pname_len))
    log.add(ai + 0x31, 255, "AppInfo.program_name", arib_preview(data[ai + 0x31 : ai + 0x31 + pname_len]))
    pdet_len = be(data, ai + 0x130, 2)
    log.add(ai + 0x130, 2, "AppInfo.program_detail.len", str(pdet_len))
    log.add(ai + 0x132, ai_len + 4 - 0x132, "AppInfo.program_detail+extend", arib_preview(data[ai + 0x132 : ai + 0x132 + pdet_len]))
    pos = ai + 4 + ai_len
    if pos < pl_start:
        r.zeros(pos, pl_start - pos, "padding(AppInfo->PlayList)")

    # PlayList
    pl_len = r.u(pl_start, 4, "PlayList.length", "{}")
    r.u(pl_start + 4, 2, "PlayList.type", "{}")
    nitems = r.u(pl_start + 6, 2, "PlayList.num_of_PlayItems", "{}")
    r.u(pl_start + 8, 2, "PlayList.num_of_SubPlayItems?", "{}")
    p = pl_start + 10
    for i in range(nitems):
        ilen = r.u(p, 2, f"PlayItem[{i}].length", "{}")
        r.text(p + 2, 5, f"PlayItem[{i}].clip_name")
        r.text(p + 7, 4, f"PlayItem[{i}].codec_id")
        r.raw(p + 11, 1, f"PlayItem[{i}].[+11]")
        r.u(p + 12, 1, f"PlayItem[{i}].connection_condition", "{}")
        r.u(p + 13, 1, f"PlayItem[{i}].ref_STC_id", "{}")
        it = r.u(p + 14, 4, f"PlayItem[{i}].IN_time", "{}")
        ot = r.u(p + 18, 4, f"PlayItem[{i}].OUT_time", "{}")
        log.add(p + 14, 0, f"PlayItem[{i}].(times sec)", f"{it/45000:.3f}..{ot/45000:.3f} dur={(ot-it)/45000:.3f}")
        p += 2 + ilen
    end_pl = pl_start + 4 + pl_len
    if p < end_pl:
        r.zeros(p, end_pl - p, "PlayList.tail")
        p = end_pl
    if p < mark_start:
        r.zeros(p, mark_start - p, "padding(PlayList->Mark)")

    # PlayListMark
    m_len = r.u(mark_start, 4, "PlayListMark.length", "{}")
    p = mark_start + 4
    nmarks = r.u(p, 2, "PlayListMark.num_of_marks", "{}")
    p += 2
    for i in range(nmarks):
        r.u(p, 1, f"Mark[{i}].mark_type", "{}")
        r.raw(p + 1, 1, f"Mark[{i}].[+1]")
        r.raw(p + 2, 2, f"Mark[{i}].maker_id?")
        r.u(p + 4, 2, f"Mark[{i}].ref_PlayItem_id", "{}")
        ts = r.u(p + 6, 4, f"Mark[{i}].mark_time_stamp", "{}")
        log.add(p + 6, 0, f"Mark[{i}].(sec)", f"{ts/45000:.3f}")
        r.raw(p + 10, 2, f"Mark[{i}].entry_ES_PID")
        r.raw(p + 12, 2, f"Mark[{i}].[+12]")
        r.raw(p + 14, 32, f"Mark[{i}].name/reserved")
        p += 46
    end_marks = mark_start + 4 + m_len
    if p < end_marks:
        r.raw(p, end_marks - p, "PlayListMark.tail")
        p = end_marks
    if mp_start:
        if p < mp_start:
            r.zeros(p, mp_start - p, "padding(Mark->MakersPrivate)")
        # MakersPrivateData
        mp_len = r.u(mp_start, 4, "MakersPrivateData.length", "{}")
        r.raw(mp_start + 4, len(data) - mp_start - 4, "MakersPrivateData.body")
    elif p < len(data):
        r.zeros(p, len(data) - p, "trailing")
    return log


def dump_info(data: bytes) -> FieldLog:
    log = FieldLog(len(data))
    r = Reader(data, log)
    r.text(0, 8, "type_indicator+version")
    tbl_start = r.u(0x08, 4, "TableOfPlayLists_start_address")
    mp_start = r.u(0x0C, 4, "MakersPrivateData_start_address?")
    r.zeros(0x10, 0x28 - 0x10, "reserved(header)")
    ui_len = r.u(0x28, 4, "UIAppInfoBDAV.length", "{}")
    r.raw(0x2C, 4, "UIAppInfoBDAV.[+0..3]")
    r.text(0x30, 4, "UIAppInfoBDAV.character_set?")
    r.raw(0x34, 10, "UIAppInfoBDAV.name?")
    r.raw(0x3E, 2, "UIAppInfoBDAV.[+0x12]")
    pos = 0x2C + ui_len
    if pos < tbl_start:
        r.zeros(pos, tbl_start - pos, "padding(UIApp->Table)")
    t_len = r.u(tbl_start, 4, "TableOfPlayLists.length", "{}")
    n = r.u(tbl_start + 4, 2, "TableOfPlayLists.num_of_PlayLists", "{}")
    p = tbl_start + 6
    for i in range(n):
        r.text(p, 10, f"TableOfPlayLists.name[{i}]")
        p += 10
    end_t = tbl_start + 4 + t_len
    if p < end_t:
        r.raw(p, end_t - p, "TableOfPlayLists.tail")
        p = end_t
    if p < len(data):
        r.raw(p, len(data) - p, "trailing")
    return log


def dump_file(path: Path) -> FieldLog:
    data = path.read_bytes()
    sig = data[:4]
    if sig == b"M2TS":
        return dump_clpi(data)
    if sig == b"PLST":
        return dump_rpls(data)
    if sig == b"BDAV":
        return dump_info(data)
    raise SystemExit(f"unknown signature {sig!r} in {path}")


def print_log(path: Path, log: FieldLog) -> None:
    print(f"### {path} ({log.size} bytes)")
    for off, length, name, value in sorted(log.entries, key=lambda e: (e[0], -e[1])):
        print(f"  0x{off:06x} +{length:<6} {name:<48} {value}")
    gaps = log.coverage_gaps()
    if gaps:
        print("  !! UNCOVERED BYTES:")
        for s, e in gaps:
            print(f"     0x{s:06x}..0x{e:06x} ({e - s} bytes)")
    else:
        print("  (all bytes covered)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--diff", action="store_true", help="compare two files field-by-field")
    args = ap.parse_args()
    if args.diff:
        if len(args.files) != 2:
            raise SystemExit("--diff requires exactly two files")
        a, b = (dump_file(f) for f in args.files)
        fa = {name: value for _, _, name, value in a.entries}
        fb = {name: value for _, _, name, value in b.entries}
        for name in sorted(set(fa) | set(fb)):
            va, vb = fa.get(name, "<missing>"), fb.get(name, "<missing>")
            if va != vb:
                print(f"  {name}:\n    A: {va}\n    B: {vb}")
        return
    for f in args.files:
        print_log(f, dump_file(f))
        print()


if __name__ == "__main__":
    main()
