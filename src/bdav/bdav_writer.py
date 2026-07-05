"""Native BDAV metadata writer (BD-RE Part3 / BDAV).

M2TS実解析(tsparse.M2tsAnalysis)の結果から、BD-RE Part3 "Audio Visual
Application Format" (BDAV) 規格に準拠した CLIPINF(.clpi) / PLAYLIST(.rpls) /
info.bdav を生成する。各フィールドの仕様は docs/bdav-native-format.md を参照。
出力の互換性は tools/verify_chotbdav.py によるバイト比較で確認している
(比較対象の第三者ツールは同梱せず、検証時のみ利用者が用意する)。
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .arib_text import encode_arib
from .tsparse import (
    PACKET_SIZE,
    STREAM_TYPE_AUDIO,
    M2tsAnalysis,
    analyze_m2ts,
    parse_video_attrs,
)

TS_RECORDING_RATE = 0x386666  # 実装デフォルト(互換目的の固定値)
ALIGNED_UNIT = 6144  # 32 source packets
CHAPTER_INTERVAL_45K = 300 * 45000
RESUME_MARK_OFFSET_45K = 10 * 45000
SONY_MAKER_ID = 0x0108


def be(value: int, size: int) -> bytes:
    return value.to_bytes(size, "big")


def bcd(value: int) -> int:
    return (value // 10 % 10) << 4 | value % 10


# ---------------------------------------------------------------- metadata


@dataclass
class TitleMeta:
    """ユーザ指定メタ情報(引数 or リストファイル由来)。"""

    title: str = ""
    rec_time: datetime | None = None  # 録画開始日時 (None=入力ファイルmtime)
    channel_name: str = ""
    channel_number: int = 0
    chapter_interval_sec: int = 300  # 0で周期チャプター無効
    write_marks: bool = True
    # クリップ開始からの秒数で指定する明示チャプター点。
    # None なら chapter_interval_sec による周期生成、
    # 空リスト [] なら「明示的にチャプター 0 個」、
    # 値があればその秒数の位置に type=4 マーク。
    # foltia ANIME LOCKER の CM カット結果を入れる用途を想定。
    chapters_sec: list[float] | None = None


# ---------------------------------------------------------------- clpi


def build_clpi(a: M2tsAnalysis) -> bytes:
    video_attrs = parse_video_attrs(a.path, a.video_pid, a.video_stream_type in (0x1B, 0x24))

    # --- ClipInfo (0x28..0xDB 固定サイズ)
    clip_info = bytearray()
    clip_info += be(0xB0, 4)  # length
    clip_info += be(0, 2)
    clip_info += bytes((1, 0))  # clip_stream_type=1, application_type=0
    clip_info += be(0, 4)
    clip_info += be(TS_RECORDING_RATE, 4)
    clip_info += be(a.packet_count, 4)
    clip_info += bytes(128)
    # TS_type_info_block
    clip_info += be(0x1E, 2)
    clip_info += bytes((0x7C, 0x00))
    clip_info += be(0, 4)
    clip_info += bytes((0x04,))
    clip_info += be(a.transport_stream_id, 2)
    clip_info += be(a.service_id, 2)
    clip_info += b"JPN"
    clip_info += b"\xff" * 16

    # --- SequenceInfo (ATC×1, STCシーケンスはPCR不連続毎)
    stc_body = bytearray()
    for stc in a.stc_sequences:
        stc_body += be(stc.pcr_pid, 2)
        stc_body += be(stc.spn_start, 4)
        stc_body += be(stc.start_45k, 4)
        stc_body += be(stc.end_45k, 4)
    seq_len = 2 + 6 + len(stc_body)
    seq = bytearray()
    seq += be(seq_len, 4)
    seq += bytes((0, 1))  # reserved, num_of_ATC_sequences
    seq += be(0, 4)  # SPN_ATC_start
    seq += bytes((len(a.stc_sequences), 0))  # num_of_STC_sequences, offset_STC_id
    seq += stc_body
    if len(seq) % 4:
        seq += bytes(4 - len(seq) % 4)

    # --- ProgramInfo (PMT内容変化毎のプログラムシーケンス)
    ps_body = bytearray()
    for ps in a.program_sequences:
        streams = bytearray()
        for s in ps.streams:
            streams += be(s.pid, 2)
            if s.stream_type in (0x01, 0x02, 0x1B, 0x24):
                vf, fr, asp = video_attrs if s.pid == a.video_pid else (0xF, 0xF, 0xF)
                streams += bytes((3, s.stream_type, vf << 4 | fr, asp << 4))
            elif s.stream_type in (0x03, 0x04, 0x0F, 0x11):
                # 音声: AAC解析でチャンネル構成が判明していれば実値を書く
                # (audio_presentation_type<<4 | sampling_frequency)。
                # 不明時のみ chotBDAV 同様 0xFF(不定)。これによりステレオ放送が
                # マルチチャンネルと誤認される問題を解消する。
                if s.audio_presentation_type is not None:
                    attr = (s.audio_presentation_type << 4) | (s.audio_sampling or 1)
                else:
                    attr = 0xFF
                streams += bytes((3, s.stream_type, attr, 0x00))
            else:
                streams += bytes((1, s.stream_type))
        ps_body += be(ps.spn_start, 4)
        ps_body += be(ps.pmt_pid, 2)
        ps_body += bytes((len(ps.streams), 1))  # num_of_streams_in_ps, num_of_groups
        ps_body += streams
    prog = bytearray()
    prog += be(2 + len(ps_body), 4)
    prog += bytes((0, len(a.program_sequences)))  # reserved, num_of_program_sequences
    prog += ps_body
    if len(prog) % 4:
        prog += bytes(4 - len(prog) % 4)

    # --- CPI / EP_map
    fine_entries = bytearray()
    coarse_entries = bytearray()
    prev_fine_pts = None
    prev_fine_spn = None
    for idx, ep in enumerate(a.eps):
        pts45 = ep.pts90 >> 1
        pts_fine = (pts45 >> 8) & 0x7FF
        spn_fine = ep.spn & 0x1FFFF
        if (
            prev_fine_pts is None
            or pts_fine <= prev_fine_pts
            or spn_fine <= prev_fine_spn
        ):
            coarse_entries += be(idx << 14 | (pts45 >> 18) & 0x3FFF, 4)
            coarse_entries += be(ep.spn, 4)
        prev_fine_pts = pts_fine
        prev_fine_spn = spn_fine
        i_end = _i_end_position_offset(ep.i_end_packets)
        fine_entries += be(i_end << 28 | pts_fine << 17 | spn_fine, 4)
    ncoarse = len(coarse_entries) // 8
    nfine = len(fine_entries) // 4

    ep_for_pid = be(4 + len(coarse_entries), 4) + coarse_entries + fine_entries
    ep_map = bytearray()
    ep_map += bytes((0, 1))  # reserved, num_of_stream_PID_entries
    ep_map += be(a.video_pid, 2)
    bits = 1 << 34 | ncoarse << 18 | nfine  # reserved(10)+type(4)+coarse(16)+fine(18)
    ep_map += be(bits, 6)
    ep_map += be(14, 4)  # EP_map_for_one_stream_PID_start_address
    ep_map += ep_for_pid

    cpi_body = be(1, 2) + ep_map  # reserved+CPI_type=1(EP_map)
    cpi = be(len(cpi_body), 4) + cpi_body

    seq_start = 0x28 + len(clip_info)
    prog_start = seq_start + len(seq)
    cpi_start = prog_start + len(prog)
    clipmark_start = cpi_start + len(cpi)

    out = bytearray()
    out += b"M2TS0100"
    out += be(seq_start, 4)
    out += be(prog_start, 4)
    out += be(cpi_start, 4)
    out += be(clipmark_start, 4)
    out += bytes(16)
    assert len(out) == 0x28
    out += clip_info + seq + prog + cpi
    assert len(out) == clipmark_start
    out += be(0, 4)  # ClipMark length
    return bytes(out)


def _i_end_position_offset(packets: int) -> int:
    for value, limit in ((1, 0x2AA), (2, 0x554), (3, 0x7FE), (4, 0xBFD), (5, 0x12A6), (6, 0x1AA4)):
        if packets <= limit:
            return value
    return 7


# ---------------------------------------------------------------- rpls


def build_rpls(a: M2tsAnalysis, clip_id: str, meta: TitleMeta) -> bytes:
    stcs = a.stc_sequences

    # --- AppInfoPlayList (固定長 0x5DE)
    rec = meta.rec_time or datetime.fromtimestamp(a.path.stat().st_mtime)
    dur_sec = -(-sum(s.end_45k - s.start_45k for s in stcs) // 45000)  # ceil
    app = bytearray()
    app += be(0x5DE, 4)
    app += bytes((0, 0, 1, 0))
    app += bytes((0x12, 0))  # timezone(+9h), reserved
    app += bytes((bcd(rec.year // 100), bcd(rec.year % 100), bcd(rec.month), bcd(rec.day)))
    app += bytes((bcd(rec.hour), bcd(rec.minute), bcd(rec.second)))
    app += bytes((bcd(dur_sec // 3600), bcd(dur_sec // 60 % 60), bcd(dur_sec % 60)))
    app += be(0, 2) + be(0, 2)  # maker_ID, maker_model_code
    app += be(meta.channel_number, 2)
    app += bytes(1)
    chname = encode_arib(meta.channel_name, 20)
    app += bytes((len(chname),)) + chname + bytes(20 - len(chname))
    # ここまでで 0x28+0x14+1+0x15 = ADR_PNAME(+0x30)
    pname = encode_arib(meta.title, 255)
    app += bytes((len(pname),)) + pname + bytes(255 - len(pname))
    app += be(0, 2)  # program_detail length
    app += bytes(0x5DE + 4 - len(app))
    assert len(app) == 0x5DE + 4
    app += bytes(2)  # padding to PlayList start

    # --- PlayList / PlayItem (STCシーケンス毎に1項目)
    items_body = bytearray()
    for stc_id, stc in enumerate(stcs):
        items_body += be(0x14, 2)
        items_body += clip_id.encode("ascii")
        items_body += b"M2TS"
        items_body += bytes((0, 1, stc_id))  # reserved, connection_condition=1, ref_STC_id
        items_body += be(stc.start_45k, 4)
        items_body += be(stc.end_45k, 4)
    playlist_body = be(1, 2) + be(len(stcs), 2) + be(0, 2) + items_body
    playlist = be(len(playlist_body), 4) + playlist_body

    # --- PlayListMark
    # (mark_type, maker_id, ref_item, timestamp)
    marks: list[tuple[int, int, int, int]] = []
    has_meta_marks = bool(meta.write_marks)
    if meta.write_marks:
        in_time = stcs[0].start_45k
        marks.append((4, SONY_MAKER_ID, 0, in_time))
        if stcs[0].end_45k - in_time > RESUME_MARK_OFFSET_45K:
            marks.append((1, SONY_MAKER_ID, 0, in_time + RESUME_MARK_OFFSET_45K))
        if meta.chapters_sec is not None:
            # 明示チャプター: 指定秒数の位置 (クリップ先頭= in_time からのオフセット) に
            # マークを打つ。STC 不連続をまたぐ場合は適切な PlayItem に振り分ける。
            total_end_45k = stcs[-1].end_45k
            for sec in sorted(set(meta.chapters_sec)):
                if sec <= 0:
                    continue
                t = in_time + int(round(sec * 45000))
                if t >= total_end_45k:
                    continue
                # どの PlayItem (STC seq) に属するか
                item_idx = 0
                for idx, stc in enumerate(stcs):
                    if stc.start_45k <= t < stc.end_45k:
                        item_idx = idx
                        break
                marks.append((4, SONY_MAKER_ID, item_idx, t))
        elif meta.chapter_interval_sec > 0:
            step = meta.chapter_interval_sec * 45000
            for item, stc in enumerate(stcs):
                t = stc.start_45k + step
                while t < stc.end_45k:
                    marks.append((4, SONY_MAKER_ID, item, t))
                    t += step
    # PCR不連続点: type5マーク(後続PlayItem先頭, maker=0)
    for item in range(1, len(stcs)):
        marks.append((5, 0, item, stcs[item].start_45k))

    mark_body = bytearray()
    mark_body += be(len(marks), 2)
    for mtype, maker, item, ts in marks:
        mark_body += bytes((mtype, 0))
        mark_body += be(maker, 2)
        mark_body += be(item, 2)  # ref_to_PlayItem_id
        mark_body += be(ts, 4)
        mark_body += b"\xff\xff\xff\xff"
        mark_body += bytes(32)
    mark_block = be(len(mark_body), 4) + mark_body

    # MakersPrivateData(256byte) と PlayListMark前4byteパディングは、
    # Sonyメーカーマーク(EIT由来のエントリ/レジューム/チャプター)がある時のみ。
    # PCR不連続のtype5マーク(maker=0)単独や無マーク時は付与しない (互換出力の観測に基づく)。
    out = bytearray()
    pl_start = 0x28 + len(app)
    pl_end = pl_start + len(playlist)
    # PlayList→PlayListMark は4byte境界へ揃える。Sonyメーカーマークがある場合は
    # さらに4byte確保する (互換出力の観測: 単一PlayItem時 mark_start=pl_end+4)。
    mark_pad = (-pl_end) % 4 + (4 if has_meta_marks else 0)
    mark_start = pl_end + mark_pad
    tail_after_marks = mark_start + len(mark_block)
    mp_start = (tail_after_marks + 15) // 16 * 16 if has_meta_marks else 0

    out += b"PLST0100"
    out += be(pl_start, 4)
    out += be(mark_start, 4)
    out += be(mp_start, 4)
    out += bytes(0x28 - len(out))
    out += app
    out += playlist
    out += bytes(mark_pad)
    out += mark_block
    if has_meta_marks:
        out += bytes(mp_start - len(out))
        makers = bytearray(256)
        makers[0x0C:0x0E] = be(SONY_MAKER_ID, 2)
        out += makers
    # ファイル全体を4byte境界へ揃える (互換出力の観測: 末尾0埋め)
    if len(out) % 4:
        out += bytes(4 - len(out) % 4)
    return bytes(out)


# ---------------------------------------------------------------- info.bdav


def build_info_bdav(rpls_names: list[str]) -> bytes:
    out = bytearray()
    out += b"BDAV0100"
    out += be(0x140, 4)
    out += be(0, 4)
    out += bytes(0x28 - len(out))
    # UIAppInfoBDAV (互換出力で観測される固定パターン)
    ui = bytearray()
    ui += be(0x114, 4)
    ui += bytes((0, 0, 1, 0))
    ui += b"0000"
    ui += bytes(10)
    ui += b"\xff\xff"
    ui += bytes(0x114 + 4 - len(ui))
    assert len(ui) == 0x118
    out += ui
    assert len(out) == 0x140
    body = bytearray()
    body += be(len(rpls_names), 2)
    for name in sorted(rpls_names):
        body += name.encode("ascii")
    out += be(len(body), 4) + body
    if len(out) % 4:
        out += bytes(4 - len(out) % 4)
    return bytes(out)


# ---------------------------------------------------------------- stream

NULL_TS_HEADER = bytes((0x47, 0x1F, 0xFF, 0x1F)) + b"\xff" * 184


def pad_m2ts_inplace(path: Path) -> int:
    """6144byte境界までヌルパケット追記 (互換目的: ATS=直前+3刻み)。"""
    size = path.stat().st_size
    if size < PACKET_SIZE:
        raise ValueError(f"invalid M2TS size (< {PACKET_SIZE} bytes): {path}")
    if size % PACKET_SIZE:
        raise ValueError(f"invalid M2TS size (not a multiple of {PACKET_SIZE} bytes): {path}")
    rem = (-size) % ALIGNED_UNIT
    npkt = rem // PACKET_SIZE
    if npkt == 0:
        return 0
    with path.open("r+b") as f:
        f.seek(size - PACKET_SIZE)
        last = f.read(PACKET_SIZE)
        ats = int.from_bytes(last[:4], "big")
        f.seek(size)
        for k in range(npkt):
            ats = (ats & 0xC0000000) | ((ats + 3) & 0x3FFFFFFF)
            f.write(be(ats, 4) + NULL_TS_HEADER)
    return npkt


def wrap_188_to_192(src: Path, dst: Path) -> None:
    """188byte TS -> 192byte M2TS。ATSはPCRから線形補間した27MHz到着時刻。"""
    pcr_points: list[tuple[int, int]] = []  # (packet_index, pcr_27MHz)
    psize = 188
    with src.open("rb") as f:
        idx = 0
        while True:
            chunk = f.read(psize * 8192)
            if not chunk:
                break
            for off in range(0, len(chunk) - psize + 1, psize):
                p = chunk[off : off + psize]
                if p[0] == 0x47 and (p[3] >> 4) & 0x2 and p[4] >= 7 and p[5] & 0x10:
                    base = p[6] << 25 | p[7] << 17 | p[8] << 9 | p[9] << 1 | p[10] >> 7
                    ext = (p[10] & 1) << 8 | p[11]
                    pcr_points.append((idx, base * 300 + ext))
                idx += 1
        total = idx
    if len(pcr_points) < 2:
        # PCRが無い場合は固定レート仮定 (おおよそ24Mbps)
        rate = 27_000_000 / 16000
        pcr_points = [(0, 0), (max(total - 1, 1), int((total - 1) * rate))]

    seg = 0  # current PCR segment index (monotonic advance, O(1)/packet)

    def ats_for(i: int) -> int:
        nonlocal seg
        while seg + 2 < len(pcr_points) and pcr_points[seg + 1][0] <= i:
            seg += 1
        (i0, t0), (i1, t1) = pcr_points[seg], pcr_points[seg + 1]
        if i1 == i0:
            return t0
        return t0 + (t1 - t0) * (i - i0) // (i1 - i0)

    with src.open("rb") as fin, dst.open("wb") as fout:
        idx = 0
        while True:
            chunk = fin.read(psize * 8192)
            if not chunk:
                break
            out = bytearray()
            for off in range(0, len(chunk) - psize + 1, psize):
                out += be(ats_for(idx) & 0x3FFFFFFF, 4)
                out += chunk[off : off + psize]
                idx += 1
            fout.write(out)


# ---------------------------------------------------------------- builder


@dataclass
class BuildItem:
    source: Path
    meta: TitleMeta
    clip_id: str = ""


@dataclass
class BuildReport:
    bdav_dir: Path
    items: list[dict] = field(default_factory=list)


def _purge_bdav_entries(bdav_dir: Path) -> None:
    """``--overwrite`` の事前クリーンアップ.

    BDAV 仕様で定義されるサブディレクトリ/ファイルだけを削除する。
    ユーザが同ディレクトリに置いた無関係ファイル (メモなど) は触らない。
    これにより、前回より少ない構成で再ビルドしたときに残る孤児ファイル
    (例: 前回 00011 まであったが今回 00002 までしかない場合の 00003〜00011)
    を確実に取り除く。
    """
    for sub in ("STREAM", "CLIPINF", "PLAYLIST", "BACKUP"):
        p = bdav_dir / sub
        if p.is_dir():
            shutil.rmtree(p)
    for f in ("info.bdav", "invo.bdav"):
        p = bdav_dir / f
        if p.is_file():
            p.unlink()


def build_bdav_tree(
    items: list[BuildItem],
    bdav_dir: Path,
    *,
    overwrite: bool = False,
    write_backup: bool = True,
    copy_mode: str = "copy",  # copy|move|link
    on_item_start=None,        # Callable[[int, int, BuildItem], None]
    on_item_complete=None,     # Callable[[int, int, BuildItem, dict], None]
) -> BuildReport:
    if bdav_dir.exists() and any(bdav_dir.iterdir()):
        if not overwrite:
            raise FileExistsError(f"output not empty: {bdav_dir} (use --overwrite)")
        # --overwrite: BDAV-owned entries だけクリーンに消す
        # (ユーザが同ディレクトリに置いた無関係ファイルは温存)
        _purge_bdav_entries(bdav_dir)
    (bdav_dir / "STREAM").mkdir(parents=True, exist_ok=True)
    (bdav_dir / "CLIPINF").mkdir(exist_ok=True)
    (bdav_dir / "PLAYLIST").mkdir(exist_ok=True)

    report = BuildReport(bdav_dir=bdav_dir)
    rpls_names: list[str] = []
    total = len(items)
    for i, item in enumerate(items, start=1):
        if on_item_start is not None:
            on_item_start(i, total, item)
        clip_id = item.clip_id or f"{i:05d}"
        item.clip_id = clip_id
        stream_path = bdav_dir / "STREAM" / f"{clip_id}.m2ts"
        _place_stream(item.source, stream_path, copy_mode)
        pad_m2ts_inplace(stream_path)
        analysis = analyze_m2ts(stream_path)
        if not analysis.eps:
            raise ValueError(f"no I-picture entry points found in {item.source}")
        clpi = build_clpi(analysis)
        rpls = build_rpls(analysis, clip_id, item.meta)
        (bdav_dir / "CLIPINF" / f"{clip_id}.clpi").write_bytes(clpi)
        (bdav_dir / "PLAYLIST" / f"{clip_id}.rpls").write_bytes(rpls)
        rpls_names.append(f"{clip_id}.rpls")
        entry = {
            "clip_id": clip_id,
            "source": str(item.source),
            "title": item.meta.title,
            "duration_sec": round(
                (analysis.presentation_end_45k - analysis.presentation_start_45k) / 45000, 1
            ),
            "packets": analysis.packet_count,
            "ep_count": len(analysis.eps),
        }
        report.items.append(entry)
        if on_item_complete is not None:
            on_item_complete(i, total, item, entry)
    (bdav_dir / "info.bdav").write_bytes(build_info_bdav(rpls_names))

    if write_backup:
        backup = bdav_dir / "BACKUP"
        backup.mkdir(exist_ok=True)
        for sub in ("CLIPINF", "PLAYLIST"):
            dst = backup / sub
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(bdav_dir / sub, dst)
        shutil.copy2(bdav_dir / "info.bdav", backup / "info.bdav")
    return report


def _place_stream(src: Path, dst: Path, copy_mode: str) -> None:
    if dst.exists():
        if _same_file(src, dst):
            raise ValueError(f"input and output stream are the same file: {src}")
        dst.unlink()
    suffix = src.suffix.lower()
    if suffix in (".ts", ".m2t"):
        wrap_188_to_192(src, dst)
        return
    if copy_mode == "move":
        shutil.move(src, dst)
    elif copy_mode == "link":
        # パディング追記で原本を書き換えないよう、6144境界に合わない
        # ファイルはハードリンクせずコピーする
        if src.stat().st_size % ALIGNED_UNIT:
            shutil.copy2(src, dst)
        else:
            try:
                dst.hardlink_to(src)
            except OSError:
                shutil.copy2(src, dst)
    else:
        shutil.copy2(src, dst)


def _same_file(a: Path, b: Path) -> bool:
    """同一ファイルを指すなら True。出力削除前の保護用ルン。"""
    try:
        return a.samefile(b)
    except OSError:
        try:
            return a.resolve(strict=True) == b.resolve(strict=True)
        except OSError:
            return False
