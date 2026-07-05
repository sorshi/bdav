"""M2TS (192-byte source packet) analyzer for BDAV authoring.

PT3等で録画した放送TS(188byte)をpacket wrapした .m2ts を対象に、
BDAVメタデータ生成に必要な実測値を抽出する:

- PAT/PMT (PMT PID, service_id, stream構成, PCR PID)
- SDT (transport_stream_id確認用) / TOT・EIT(録画日時/番組名 任意)
- SequenceInfo: 先頭PCRパケット, presentation start/end (45kHz)
- ProgramInfo: 最初のPMTパケット位置, ストリーム属性(映像フォーマット)
- EP_map: 映像PIDのIピクチャ先頭(GOP/SPS)のSPNとPTS一覧
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

PACKET_SIZE = 192
TS_SYNC = 0x47

STREAM_TYPE_VIDEO = {0x01, 0x02, 0x1B, 0x24}
STREAM_TYPE_AUDIO = {0x03, 0x04, 0x0F, 0x11, 0x81, 0x82, 0x83, 0x84, 0x85, 0x86}


@dataclass
class EpEntry:
    spn: int  # source packet number of I-picture start (payload_unit_start)
    pts90: int  # PTS of that access unit (90kHz, 33bit)
    i_end_packets: int = 0  # SPN delta from spn to next video PES start (I-picture size)


@dataclass
class StreamInfo:
    pid: int
    stream_type: int
    # video attrs from sequence header / SPS
    video_format: int | None = None
    frame_rate: int | None = None
    aspect: int | None = None
    # audio attrs from AAC ADTS (None=未解析)
    audio_presentation_type: int | None = None  # 1=mono 3=stereo 6=multi
    audio_sampling: int | None = None  # 1=48k 4=96k 5=192k
    audio_dual_mono: bool = False  # ARIB 二カ国語 (PCE: 2×SCE)


@dataclass
class StcSequence:
    """PCR不連続で区切られるSTCシーケンス (互換目的: 直近PATが起点)。"""

    spn_start: int
    pcr_pid: int
    start_45k: int = 0  # 区間内最初のEPのPTS
    end_45k: int = 0  # 区間内最後のEPのPTS


@dataclass
class ProgramSequence:
    """PMT内容の変化で区切られるプログラムシーケンス。"""

    spn_start: int
    pmt_pid: int
    streams: list[StreamInfo] = field(default_factory=list)


@dataclass
class SIProbe:
    """``probe_si_tables`` の戻り値。

    フル解析より大幅に高速 (ファイル先頭の数MBのみ読む) に、
    放送局識別に必要な PSI/SI を抜き出す。

    放送局の **全国一意な識別子は (original_network_id, transport_stream_id, service_id)
    の三つ組み (triplet)**。SID 単独だと NHK のように地域横断で同じ値を使う運用が
    あり一意でないので、可能な限り triplet で扱う。
    """

    path: Path
    original_network_id: int = 0  # SDT セクション header の ONID
    transport_stream_id: int = 0
    service_id: int = 0
    eit_service_name: bytes = b""  # SDT service_descriptor の生 ARIB バイト列
    eit_event_name: bytes = b""  # EIT short_event_descriptor の生 ARIB バイト列
    packet_size: int = 0  # 188 or 192 (検出値)


@dataclass
class M2tsAnalysis:
    path: Path
    packet_count: int
    transport_stream_id: int = 0
    service_id: int = 0
    pmt_pid: int = 0
    pcr_pid: int = 0
    spn_first_pcr: int = 0
    spn_first_pat: int = 0  # SPN_STC_start (互換目的: 最初のPATパケット)
    spn_first_pmt: int = 0  # SPN_program_sequence_start (PAT後最初のPMT)
    streams: list[StreamInfo] = field(default_factory=list)
    video_pid: int = 0
    video_stream_type: int = 0
    presentation_start_45k: int = 0  # first EP PTS (45kHz)
    presentation_end_45k: int = 0  # last EP PTS (45kHz)
    eps: list[EpEntry] = field(default_factory=list)
    stc_sequences: list[StcSequence] = field(default_factory=list)
    program_sequences: list[ProgramSequence] = field(default_factory=list)
    first_video_pts90: int | None = None
    last_video_pts90: int | None = None
    frame_duration_90k: int = 3003
    eit_event_name: bytes = b""  # raw ARIB string from EIT (if any)
    eit_service_name: bytes = b""  # raw ARIB string from SDT (if any)
    eit_start_mjd_bcd: bytes = b""  # raw 5-byte start_time from EIT (if any)
    eit_duration_bcd: bytes = b""  # raw 3-byte duration from EIT (if any)


class _SectionAssembler:
    """Reassembles PSI sections on a PID across TS packets."""

    def __init__(self) -> None:
        self.buf = b""
        self.expecting = False

    def feed(self, payload: bytes, pusi: bool) -> list[bytes]:
        sections: list[bytes] = []
        if pusi:
            pointer = payload[0]
            start = 1 + pointer
            if self.expecting and self.buf:
                pass  # discard incomplete previous
            self.buf = bytes(payload[start:])
            self.expecting = True
        elif self.expecting:
            self.buf += payload
        else:
            return sections
        while len(self.buf) >= 3:
            if self.buf[0] == 0xFF:
                self.buf = b""
                break
            slen = ((self.buf[1] & 0x0F) << 8 | self.buf[2]) + 3
            if len(self.buf) < slen:
                break
            sections.append(self.buf[:slen])
            self.buf = self.buf[slen:]
        return sections


def _parse_pat(section: bytes) -> tuple[int, dict[int, int]]:
    """Returns (transport_stream_id, {program_number: pmt_pid})."""
    if len(section) < 8:
        return 0, {}
    tsid = section[3] << 8 | section[4]
    programs: dict[int, int] = {}
    pos = 8
    end = len(section) - 4
    while pos + 4 <= end:
        prog = section[pos] << 8 | section[pos + 1]
        pid = (section[pos + 2] & 0x1F) << 8 | section[pos + 3]
        if prog != 0:
            programs[prog] = pid
        pos += 4
    return tsid, programs


def _parse_pmt(section: bytes) -> tuple[int, int, list[tuple[int, int]]]:
    """Returns (program_number, pcr_pid, [(pid, stream_type)...])."""
    if len(section) < 12:
        return 0, 0, []
    prog = section[3] << 8 | section[4]
    pcr_pid = (section[8] & 0x1F) << 8 | section[9]
    pinfo_len = (section[10] & 0x0F) << 8 | section[11]
    pos = 12 + pinfo_len
    end = len(section) - 4
    streams: list[tuple[int, int]] = []
    while pos + 5 <= end:
        stype = section[pos]
        pid = (section[pos + 1] & 0x1F) << 8 | section[pos + 2]
        eslen = (section[pos + 3] & 0x0F) << 8 | section[pos + 4]
        streams.append((pid, stype))
        pos += 5 + eslen
    return prog, pcr_pid, streams


def _decode_pts(pes: bytes) -> int | None:
    """Extract PTS from a PES header (bytes starting at packet_start_code)."""
    if len(pes) < 14 or pes[0] != 0 or pes[1] != 0 or pes[2] != 1:
        return None
    flags = pes[7]
    if not flags & 0x80:
        return None
    p = pes[9:14]
    return ((p[0] >> 1) & 0x07) << 30 | p[1] << 22 | (p[2] >> 1) << 15 | p[3] << 7 | p[4] >> 1


def _find_eit_name(section: bytes, service_id: int) -> tuple[bytes, bytes, bytes, bytes]:
    """Extract (event_name, start_time, duration) from EIT p/f section."""
    if len(section) < 14:
        return b"", b"", b"", b""
    sid = section[3] << 8 | section[4]
    if sid != service_id:
        return b"", b"", b"", b""
    pos = 14
    end = len(section) - 4
    while pos + 12 <= end:
        start_time = section[pos + 2 : pos + 7]
        duration = section[pos + 7 : pos + 10]
        running = section[pos + 10] >> 5
        dloop = (section[pos + 10] & 0x0F) << 8 | section[pos + 11]
        dpos = pos + 12
        dend = min(dpos + dloop, end)
        while dpos + 2 <= dend:
            tag = section[dpos]
            dlen = section[dpos + 1]
            desc_end = dpos + 2 + dlen
            if desc_end > dend:
                break
            if tag == 0x4D and dlen >= 5 and dpos + 6 <= desc_end:  # short_event_descriptor
                name_len = section[dpos + 5]
                name_start = dpos + 6
                name_end = min(name_start + name_len, desc_end)
                name = section[name_start:name_end]
                if name and running in (4, 0):
                    return name, b"", start_time, duration
            dpos = desc_end
        pos = dend
    return b"", b"", b"", b""


def _detect_ts_geometry(data: bytes) -> tuple[int, int]:
    """先頭の同期バイトから (packet_size, ts_offset) を判定。
    192byte M2TS=(192,4) / 188byte TS=(188,0)。判別不能時は 192,4。"""
    for psize, off in ((192, 4), (188, 0)):
        if all(
            off + k * psize < len(data) and data[off + k * psize] == TS_SYNC
            for k in range(50)
        ):
            return psize, off
    return PACKET_SIZE, 4


def probe_si_tables(path: Path, *, max_bytes: int = 8 * 1024 * 1024) -> SIProbe:
    """ファイル先頭から PSI/SI のみを抽出する高速プローブ.

    ``max_bytes`` (既定 8MB) までしか読まないので、フル解析 (analyze_m2ts) の
    1/100 以下の時間で済む。SDT が出てくれば service_id / service_name が、
    EIT p/f が出てくれば event_name が取れる。
    188 / 192 byte の両方を自動判別する。

    地上波・BS・CS どれでも通常 SDT は数百ミリ秒以内に放送されるので、
    8MB あれば十分過ぎるくらい (実測で 1〜2MB 程度で SDT 出る)。
    """
    res = SIProbe(path=path)
    file_size = path.stat().st_size
    if file_size == 0:
        return res
    with path.open("rb") as f:
        head = f.read(min(192 * 64, file_size))
        psize, ts_off = _detect_ts_geometry(head)
        res.packet_size = psize
        f.seek(0)
        remain = min(max_bytes, file_size)

        pat_asm = _SectionAssembler()
        sdt_asm = _SectionAssembler()
        eit_asm = _SectionAssembler()

        pmt_pid: int | None = None
        service_id: int | None = None

        while remain > 0:
            chunk_n = min(psize * 4096, remain)
            chunk = f.read(chunk_n)
            if not chunk:
                break
            remain -= len(chunk)
            for off in range(0, len(chunk) - psize + 1, psize):
                ts = chunk[off + ts_off : off + ts_off + 188]
                if len(ts) < 188 or ts[0] != TS_SYNC:
                    continue
                pid = (ts[1] & 0x1F) << 8 | ts[2]
                afc = (ts[3] >> 4) & 0x3
                pusi = bool(ts[1] & 0x40)
                payload_off = 4
                if afc & 0x2:
                    payload_off = 5 + ts[4]
                if not afc & 0x1 or payload_off >= 188:
                    continue
                payload = ts[payload_off:188]

                if pid == 0x0000:
                    for sec in pat_asm.feed(payload, pusi):
                        if sec[0] == 0x00 and pmt_pid is None:
                            tsid, programs = _parse_pat(sec)
                            res.transport_stream_id = tsid
                            if programs:
                                service_id, pmt_pid = sorted(programs.items())[0]
                                res.service_id = service_id
                elif pid == 0x0011:
                    for sec in sdt_asm.feed(payload, pusi):
                        if sec[0] == 0x42:
                            # SDT セクション先頭: tsid (3..4), version (5), sec# (6),
                            # last# (7), original_network_id (8..9)
                            if len(sec) >= 10 and res.original_network_id == 0:
                                res.original_network_id = sec[8] << 8 | sec[9]
                            if not res.eit_service_name:
                                res.eit_service_name = _parse_sdt_service_name(
                                    sec, service_id or 0
                                )
                elif pid == 0x0012:
                    if service_id is not None and not res.eit_event_name:
                        for sec in eit_asm.feed(payload, pusi):
                            if sec[0] == 0x4E:
                                name, _, st, dur = _find_eit_name(sec, service_id)
                                if name:
                                    res.eit_event_name = name
            # 必須の service_id + service_name が揃ったら早期終了
            if res.service_id and res.eit_service_name:
                break
    return res


def analyze_m2ts(
    path: Path,
    *,
    progress: bool = False,
) -> M2tsAnalysis:
    data_size = path.stat().st_size
    with path.open("rb") as f:
        head = f.read(192 * 64)
    psize, ts_off = _detect_ts_geometry(head)
    packet_count = data_size // psize
    res = M2tsAnalysis(path=path, packet_count=packet_count)

    pat_asm = _SectionAssembler()
    pmt_asm = _SectionAssembler()
    sdt_asm = _SectionAssembler()
    eit_asm = _SectionAssembler()

    pmt_pid = None
    pcr_pid = None
    first_pat_spn = None
    last_pat_spn = None
    video_pid = None
    video_type = None
    first_pcr_spn = None
    first_pmt_spn = None
    service_id = None
    last_pmt_section: bytes | None = None
    pmt_section_spn = 0  # 現PMTセクションの先頭(pusi)パケットSPN

    stc_seqs: list[StcSequence] = []
    prog_seqs: list[ProgramSequence] = []

    # video PES tracking
    pes_buf = b""
    pes_start_spn = 0
    eps: list[EpEntry] = []
    first_pts = None
    last_pts = None
    prev_pcr = None

    h264 = False

    def flush_video_pes(buf: bytes, start_spn: int, next_spn: int) -> None:
        nonlocal first_pts, last_pts
        if len(buf) < 9:
            return
        pts = _decode_pts(buf)
        if pts is not None:
            if first_pts is None:
                first_pts = pts
            last_pts = pts
        hlen = buf[8]
        es = buf[9 + hlen :]
        if _is_i_picture_start(es, h264) and pts is not None:
            # I picture spans from its PES start to the next video PES start
            eps.append(EpEntry(spn=start_spn, pts90=pts, i_end_packets=next_spn - start_spn))

    with path.open("rb") as f:
        spn = 0
        while True:
            chunk = f.read(psize * 4096)
            if not chunk:
                break
            for off in range(0, len(chunk) - psize + 1, psize):
                pkt = chunk[off : off + psize]
                ts = pkt[ts_off : ts_off + 188]
                if ts[0] != TS_SYNC:
                    spn += 1
                    continue
                pid = (ts[1] & 0x1F) << 8 | ts[2]
                pusi = bool(ts[1] & 0x40)
                afc = (ts[3] >> 4) & 0x3
                payload_off = 4
                if afc & 0x2:
                    aflen = ts[4]
                    # PCR
                    if aflen >= 7 and ts[5] & 0x10 and (pcr_pid is None or pid == pcr_pid):
                        if first_pcr_spn is None:
                            first_pcr_spn = spn
                        pcr_base = (
                            ts[6] << 25 | ts[7] << 17 | ts[8] << 9 | ts[9] << 1 | ts[10] >> 7
                        )
                        if prev_pcr is not None:
                            delta = (pcr_base - prev_pcr) & ((1 << 33) - 1)
                            if delta > 90000 or (ts[5] & 0x80):
                                # >1s jump / 逆行 / discontinuity_indicator:
                                # 新しいSTCシーケンス (起点=直近のPATパケット)
                                boundary = last_pat_spn if last_pat_spn is not None else spn
                                if stc_seqs and boundary > stc_seqs[-1].spn_start:
                                    stc_seqs.append(
                                        StcSequence(spn_start=boundary, pcr_pid=pcr_pid or 0)
                                    )
                        prev_pcr = pcr_base
                    payload_off = 5 + ts[4]
                if not afc & 0x1 or payload_off >= 188:
                    spn += 1
                    continue
                payload = ts[payload_off:188]

                if pid == 0x0000:
                    if pusi:
                        if first_pat_spn is None:
                            first_pat_spn = spn
                            stc_seqs.append(StcSequence(spn_start=spn, pcr_pid=0))
                        last_pat_spn = spn
                    for sec in pat_asm.feed(payload, pusi):
                        if sec[0] == 0x00 and pmt_pid is None:
                            tsid, programs = _parse_pat(sec)
                            res.transport_stream_id = tsid
                            if programs:
                                service_id, pmt_pid = sorted(programs.items())[0]
                                res.service_id = service_id
                                res.pmt_pid = pmt_pid
                elif pmt_pid is not None and pid == pmt_pid:
                    if pusi:
                        pmt_section_spn = spn
                    if first_pmt_spn is None:
                        first_pmt_spn = spn
                    for sec in pmt_asm.feed(payload, pusi):
                        if sec[0] != 0x02:
                            continue
                        if sec == last_pmt_section:
                            continue
                        last_pmt_section = sec
                        prog, pcr, streams = _parse_pmt(sec)
                        pcr_pid = pcr
                        stream_infos = [StreamInfo(pid=p, stream_type=t) for p, t in streams]
                        prog_seqs.append(
                            ProgramSequence(
                                spn_start=pmt_section_spn, pmt_pid=pmt_pid, streams=stream_infos
                            )
                        )
                        if video_pid is None:
                            res.pcr_pid = pcr
                            res.streams = stream_infos
                            for p, t in streams:
                                if t in STREAM_TYPE_VIDEO:
                                    video_pid = p
                                    video_type = t
                                    h264 = t in (0x1B, 0x24)
                                    res.video_pid = p
                                    res.video_stream_type = t
                                    break
                elif pid == 0x0011:
                    for sec in sdt_asm.feed(payload, pusi):
                        if sec[0] == 0x42 and not res.eit_service_name:
                            res.eit_service_name = _parse_sdt_service_name(sec, service_id or 0)
                elif pid == 0x0012:
                    if not res.eit_event_name and service_id is not None:
                        for sec in eit_asm.feed(payload, pusi):
                            if sec[0] == 0x4E:
                                name, _, st, dur = _find_eit_name(sec, service_id)
                                if name:
                                    res.eit_event_name = name
                                    res.eit_start_mjd_bcd = st
                                    res.eit_duration_bcd = dur
                elif video_pid is not None and pid == video_pid:
                    if pusi:
                        if pes_buf:
                            flush_video_pes(pes_buf, pes_start_spn, spn)
                        pes_buf = bytes(payload)
                        pes_start_spn = spn
                    elif pes_buf and len(pes_buf) < 512:
                        # only need PES header + picture start; cap buffer
                        pes_buf += payload
                spn += 1
    if pes_buf:
        flush_video_pes(pes_buf, pes_start_spn, spn)

    res.spn_first_pcr = first_pcr_spn or 0
    res.spn_first_pat = first_pat_spn or 0
    res.spn_first_pmt = first_pmt_spn or 0
    res.eps = eps
    res.first_video_pts90 = first_pts
    res.last_video_pts90 = last_pts

    if not stc_seqs:
        stc_seqs.append(StcSequence(spn_start=0, pcr_pid=res.pcr_pid))
    for i, stc in enumerate(stc_seqs):
        if stc.pcr_pid == 0:
            stc.pcr_pid = res.pcr_pid
        nxt = stc_seqs[i + 1].spn_start if i + 1 < len(stc_seqs) else 1 << 62
        seq_eps = [e for e in eps if stc.spn_start <= e.spn < nxt] if i else [
            e for e in eps if e.spn < nxt
        ]
        if seq_eps:
            stc.start_45k = seq_eps[0].pts90 // 2
            stc.end_45k = seq_eps[-1].pts90 // 2
    res.stc_sequences = stc_seqs
    res.program_sequences = prog_seqs or [
        ProgramSequence(spn_start=res.spn_first_pmt, pmt_pid=res.pmt_pid, streams=res.streams)
    ]

    # 音声(MPEG-2 AAC/ADTS, stream_type 0x0F)のチャンネル構成を解析して属性に反映
    aac_pids = {
        s.pid
        for ps in res.program_sequences
        for s in ps.streams
        if s.stream_type == 0x0F
    } | {s.pid for s in res.streams if s.stream_type == 0x0F}
    if aac_pids:
        attrs = probe_audio_attrs(path, aac_pids)

        def _apply(slist: list[StreamInfo]) -> None:
            for s in slist:
                if s.pid in attrs:
                    ch, sf, dm = attrs[s.pid]
                    pt, samp = _aac_to_bd_audio(ch, sf, dm)
                    s.audio_presentation_type = pt
                    s.audio_sampling = samp
                    s.audio_dual_mono = dm

        _apply(res.streams)
        for ps in res.program_sequences:
            _apply(ps.streams)
    # 互換目的: 提示開始/終了 = 最初/最後のEP(Iピクチャ)のPTS
    if eps:
        res.presentation_start_45k = eps[0].pts90 // 2
        res.presentation_end_45k = eps[-1].pts90 // 2
    return res


def _parse_sdt_service_name(section: bytes, service_id: int) -> bytes:
    if len(section) < 16:
        return b""
    pos = 11
    end = len(section) - 4
    while pos + 5 <= end:
        sid = section[pos] << 8 | section[pos + 1]
        dloop = (section[pos + 3] & 0x0F) << 8 | section[pos + 4]
        dpos = pos + 5
        dend = min(dpos + dloop, end)
        if sid == service_id or service_id == 0:
            while dpos + 2 <= dend:
                tag, dlen = section[dpos], section[dpos + 1]
                desc_end = dpos + 2 + dlen
                if desc_end > dend:
                    break
                if tag == 0x48 and dlen >= 3 and dpos + 4 <= desc_end:  # service_descriptor
                    plen = section[dpos + 3]
                    nlen_off = dpos + 4 + plen
                    if nlen_off >= desc_end:
                        dpos = desc_end
                        continue
                    nlen = section[nlen_off]
                    name_start = nlen_off + 1
                    name_end = min(name_start + nlen, desc_end)
                    return section[name_start:name_end]
                dpos = desc_end
        pos = dend
    return b""


def _is_i_picture_start(es: bytes, h264: bool) -> bool:
    """Check if ES data at PES payload start begins an I picture / IDR AU."""
    if h264:
        return _h264_idr_start(es)
    return _mpeg2_i_start(es)


def _mpeg2_i_start(es: bytes) -> bool:
    """MPEG-2: sequence_header (00 00 01 B3) or GOP (B8) leading an I picture,
    or picture_start_code with picture_coding_type==I."""
    limit = min(len(es) - 5, 512)
    i = 0
    while i <= limit:
        if es[i] == 0 and es[i + 1] == 0 and es[i + 2] == 1:
            code = es[i + 3]
            if code in (0xB3, 0xB8):
                return True
            if code == 0x00:  # picture_start_code
                ptype = (es[i + 5] >> 3) & 0x7
                return ptype == 1
            i += 4
        else:
            i += 1
    return False


def _h264_idr_start(es: bytes) -> bool:
    """H.264: AU containing SPS (7) or IDR slice (5) near the start."""
    limit = min(len(es) - 4, 512)
    i = 0
    while i <= limit:
        if es[i] == 0 and es[i + 1] == 0 and es[i + 2] == 1:
            nal = es[i + 3] & 0x1F
            if nal in (5, 7):
                return True
            if nal == 1:
                return False
            i += 4
        else:
            i += 1
    return False


def parse_video_attrs(path: Path, video_pid: int, h264: bool) -> tuple[int, int, int]:
    """Extract (video_format, frame_rate, aspect) codes from the video ES.

    Returns BDAV StreamCodingInfo codes:
      video_format: 1=480i 2=576i 3=480p 4=1080i 5=720p 6=1080p
      frame_rate:   1=23.976 2=24 3=25 4=29.97 6=50 7=59.94
      aspect:       2=4:3 3=16:9
    """
    seq = _find_mpeg2_sequence_header(path, video_pid) if not h264 else None
    if seq is None:
        return 0xF, 0xF, 0xF
    hsize = seq[0] << 4 | seq[1] >> 4
    vsize = (seq[1] & 0x0F) << 8 | seq[2]
    aspect_code = seq[3] >> 4
    frate_code = seq[3] & 0x0F
    video_format = {480: 1, 576: 2, 720: 5, 1080: 4}.get(vsize, 0xF)
    frame_rate = {1: 1, 2: 2, 3: 3, 4: 4, 5: 0xF, 6: 6, 7: 7, 8: 0xF}.get(frate_code, 0xF)
    aspect = {2: 2, 3: 3}.get(aspect_code, 0xF)
    return video_format, frame_rate, aspect


# AAC ADTS sampling_frequency_index -> BD sampling_frequency code
_AAC_SF_TO_BD = {0: 4, 3: 1}  # 96kHz->4, 48kHz->1 (放送は48kHz)


def _aac_to_bd_audio(ch_config: int, sf_index: int, dual_mono: bool) -> tuple[int, int]:
    """AAC (channel_configuration, sampling_frequency_index) を BDAV の
    (audio_presentation_type, sampling_frequency) に変換する。"""
    sampling = _AAC_SF_TO_BD.get(sf_index, 1)  # 既定 48kHz
    if dual_mono:
        # BD-RE Part3 の audio_presentation_type には dual-mono 専用コードが無い。
        # 二カ国語は 2 本のモノラル番組(主/副)で、コンテナは 2ch のため stereo(3) と
        # して記録し、主/副切替は AAC の dual_mono 構造で行わせる(規格内で有効な表現)。
        return 3, sampling
    if ch_config == 1:
        return 1, sampling  # mono
    if ch_config == 2:
        return 3, sampling  # stereo
    if ch_config >= 3:
        return 6, sampling  # multi-channel (5.1 等)
    return 3, sampling  # ch_config=0 だが PCE 未判定: 2ch とみなす


class _BitReader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0  # bit position

    def read(self, n: int) -> int:
        v = 0
        for _ in range(n):
            byte = self.data[self.pos >> 3]
            bit = (byte >> (7 - (self.pos & 7))) & 1
            v = (v << 1) | bit
            self.pos += 1
        return v


def _pce_is_dual_mono(raw: bytes) -> bool:
    """raw_data_block 先頭が PCE(id=5) の場合に、front=2×SCE(二カ国語)かを判定。"""
    try:
        br = _BitReader(raw)
        if br.read(3) != 5:  # id_syn_ele != PCE
            return False
        br.read(4)  # element_instance_tag
        br.read(2)  # object_type
        br.read(4)  # sampling_frequency_index
        num_front = br.read(4)
        num_side = br.read(4)
        num_back = br.read(4)
        num_lfe = br.read(2)
        br.read(3)  # num_assoc_data
        br.read(4)  # num_valid_cc
        if br.read(1):  # mono_mixdown_present
            br.read(4)
        if br.read(1):  # stereo_mixdown_present
            br.read(4)
        if br.read(1):  # matrix_mixdown_idx_present
            br.read(3)
        front_cpe = 0
        front_sce = 0
        for _ in range(num_front):
            is_cpe = br.read(1)
            br.read(4)  # element_tag_select
            if is_cpe:
                front_cpe += 1
            else:
                front_sce += 1
        return front_sce == 2 and front_cpe == 0 and num_side == 0 and num_back == 0 and num_lfe == 0
    except (IndexError, ValueError):
        return False


def probe_audio_attrs(path: Path, audio_pids: set[int]) -> dict[int, tuple[int, int, bool]]:
    """各音声PIDの先頭付近のAAC ADTSを検証付きで解析。
    返り値 {pid: (channel_configuration, sampling_frequency_index, dual_mono)}。"""
    pes: dict[int, bytearray] = {p: bytearray() for p in audio_pids}
    result: dict[int, tuple[int, int, bool]] = {}
    remaining = set(audio_pids)
    with path.open("rb") as f:
        data = f.read(PACKET_SIZE * 200000)  # 先頭 ~38MB で十分
    psize, ts_off = _detect_ts_geometry(data)
    for off in range(0, len(data) - psize + 1, psize):
        if not remaining:
            break
        pkt = data[off : off + psize]
        ts = pkt[ts_off : ts_off + 188]
        if ts[0] != TS_SYNC:
            continue
        pid = (ts[1] & 0x1F) << 8 | ts[2]
        if pid not in remaining:
            continue
        pusi = bool(ts[1] & 0x40)
        afc = (ts[3] >> 4) & 0x3
        poff = 4 + (1 + ts[4] if afc & 0x2 else 0)
        payload = ts[poff:188]
        buf = pes[pid]
        if pusi and len(payload) >= 9 and payload[:3] == b"\x00\x00\x01":
            hlen = payload[8]
            buf += payload[9 + hlen :]
        else:
            buf += payload
        attrs = _decode_adts_chain(bytes(buf))
        if attrs is not None:
            result[pid] = attrs
            remaining.discard(pid)
        elif len(buf) > 65536:
            remaining.discard(pid)  # 解析不能なら諦める
    return result


def _decode_adts_chain(buf: bytes) -> tuple[int, int, bool] | None:
    """連続する4フレーム以上の妥当なADTSを見つけ、channel_config等を返す。"""
    n = len(buf)
    i = 0
    while i < n - 7:
        if buf[i] == 0xFF and (buf[i + 1] & 0xF6) == 0xF0:
            # frame_length 連鎖で妥当性検証
            pos = i
            lengths = []
            ok = True
            for _ in range(4):
                if pos + 7 > n or buf[pos] != 0xFF or (buf[pos + 1] & 0xF6) != 0xF0:
                    ok = False
                    break
                flen = ((buf[pos + 3] & 0x03) << 11) | (buf[pos + 4] << 3) | (buf[pos + 5] >> 5)
                if flen < 7:
                    ok = False
                    break
                lengths.append((pos, flen))
                pos += flen
            if ok and len(lengths) >= 4:
                hp = lengths[0][0]
                b2, b3 = buf[hp + 2], buf[hp + 3]
                sf_index = (b2 >> 2) & 0x0F
                ch_config = ((b2 & 1) << 2) | (b3 >> 6)
                dual_mono = False
                if ch_config == 0:
                    prot_absent = buf[hp + 1] & 1
                    rawoff = hp + (7 if prot_absent else 9)
                    dual_mono = _pce_is_dual_mono(buf[rawoff : hp + lengths[0][1]])
                return ch_config, sf_index, dual_mono
        i += 1
    return None


def _find_mpeg2_sequence_header(path: Path, video_pid: int) -> bytes | None:
    with path.open("rb") as f:
        data = f.read(PACKET_SIZE * 20000)
    psize, ts_off = _detect_ts_geometry(data)
    for off in range(0, len(data) - psize + 1, psize):
        ts = data[off + ts_off : off + ts_off + 188]
        if ts[0] != TS_SYNC:
            continue
        pid = (ts[1] & 0x1F) << 8 | ts[2]
        if pid != video_pid or not ts[1] & 0x40:
            continue
        afc = (ts[3] >> 4) & 0x3
        poff = 4 + (1 + ts[4] if afc & 0x2 else 0)
        payload = ts[poff:188]
        idx = payload.find(b"\x00\x00\x01\xb3")
        if idx >= 0 and idx + 8 <= len(payload):
            return payload[idx + 4 : idx + 12]
    return None
