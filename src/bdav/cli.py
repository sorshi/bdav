"""bdav コマンドラインエントリポイント.

サブコマンド:
- ``bdav plan``    : 入力をスキャンしてプラン JSON を生成 (サブタイトル自動解決 + プレビュー)
- ``bdav build``   : プラン JSON を読んで実BDAVをビルド
- ``bdav author``  : plan + build を一発実行 (--dry-run でプレビューのみ)
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob as _glob
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from . import __version__
from .channels import ChannelMap, load_channel_map
from .foltia import FoltiaFileInfo, parse_foltia_filename, scan_input_dir
from .foltia_api import FoltiaApiError, FoltiaClient, FoltiaRecording
from .plan import Plan, PlanItem, parse_rec_time
from .subtitle_format import FORMAT_IDS, FormatId, format_title
from .syobocal import SyobocalClient

_FOLTIA_DATETIME_RE = re.compile(r"(\d{8})-(\d{4})(\d{2})?")
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "bdav" / "syobocal"

# BD-R / BD-RE のメディア容量 (公称、byte)。
# ARIB Blu-ray コンソーシアム/JIS の値。実利用容量はファイルシステム
# (UDF) オーバーヘッドで数十MB少なくなるが、概算用途では十分な精度。
_BD_MEDIA = (
    ("BD-R SL",     25_025_314_816, "Single layer (25 GB)"),
    ("BD-R DL",     50_050_629_632, "Dual   layer (50 GB)"),
    ("BD-R XL TL", 100_103_356_416, "Triple layer (100 GB)"),
    ("BD-R XL QL", 128_001_769_472, "Quad   layer (128 GB)"),
)

# ============================================================ verbosity

# 0 = quiet (errors only), 1 = normal (preview + progress), 2 = verbose (debug)
_VERBOSITY: int = 1


def _set_verbosity(args: argparse.Namespace) -> None:
    global _VERBOSITY
    if getattr(args, "quiet", False):
        _VERBOSITY = 0
    elif getattr(args, "verbose", False):
        _VERBOSITY = 2
    else:
        _VERBOSITY = 1


def _info(msg: str = "", *, end: str = "\n", flush: bool = False) -> None:
    """Normal-level output (preview, progress, completion messages)."""
    if _VERBOSITY >= 1:
        print(msg, end=end, flush=flush)


def _debug(msg: str = "", *, end: str = "\n", flush: bool = False) -> None:
    """Verbose-level output (debug detail)."""
    if _VERBOSITY >= 2:
        print(msg, end=end, flush=flush)


# ============================================================ argparse setup


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bdav",
        description="Author BD-RE Part3 (BDAV) trees from MPEG2-TS recordings.",
    )
    p.add_argument("--version", action="version", version=f"bdav {__version__}")
    verbosity = p.add_mutually_exclusive_group()
    verbosity.add_argument(
        "-q", "--quiet",
        action="store_true",
        help="出力をエラーのみに抑制 (シェルスクリプト用)。確認プロンプトも自動 yes 扱い",
    )
    verbosity.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="デバッグ詳細も表示",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    _add_plan(sub)
    _add_build(sub)
    _add_author(sub)
    _add_probe(sub)

    return p


def _add_probe(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "probe",
        help="入力TSの SDT/PAT を読んで service_id 等を表示 (channels.toml 編集の手がかり用)",
    )
    p.add_argument("files", nargs="+", help="調査対象の .ts / .m2ts / .m2t")
    p.set_defaults(func=cmd_probe)


def _add_input_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--input-dir",
        help=(
            "入力ファイル群。次のいずれも可: "
            "(a) .ts/.m2ts/.m2t/.mts を含むディレクトリ、"
            "(b) グロブパターン (例: '/path/7784*.m2t' をシェルでクォートする)、"
            "(c) 単一ファイルパス"
        ),
    )
    p.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="PATH",
        help="入力ファイル (複数指定可)。--title と対で指定するか --list を使う",
    )
    p.add_argument(
        "--title",
        action="append",
        default=[],
        metavar="TITLE",
        help="--input に対応するタイトル (省略時はファイル名)",
    )
    p.add_argument(
        "--list",
        dest="list_file",
        help="メタ情報リスト (.tsv: path\\ttitle[\\trec_time[\\tch_name[\\tch_num]]])",
    )


def _add_plan_common(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--subtitle-format",
        choices=list(FORMAT_IDS),
        default="default",
        help='サブタイトル整形 (既定: "default" = "#N サブタイトル")',
    )
    p.add_argument(
        "--episode-pad",
        type=int,
        default=0,
        help="話数のゼロ埋め桁 (0=なし, 2=#01, 3=#001)",
    )
    p.add_argument(
        "--channel-name",
        action="append",
        default=[],
        metavar="NAME",
        help="チャンネル名 (例: BS11)。--input と同数なら個別ペア、1個ならディスク全体の既定値",
    )
    p.add_argument(
        "--channel-number",
        action="append",
        type=int,
        default=[],
        metavar="N",
        help="チャンネル番号 (BS11=211, AT-X=333 等)。--input と同数なら個別ペア、1個ならディスク全体の既定値",
    )
    p.add_argument(
        "--channel-map",
        action="append",
        default=[],
        metavar="FILE",
        help=(
            "局名↔番号の追加TOMLファイル (繰り返し可)。"
            "同梱デフォルトと ~/.config/bdav/channels.toml の後に読まれて上書きします"
        ),
    )
    p.add_argument(
        "--chapters",
        action="append",
        default=[],
        metavar="SEC[,SEC,...]",
        help=(
            "明示チャプター点 (クリップ先頭からの秒数、カンマ区切り)。"
            "--input と同数指定すれば per-item ペア (i 番目の --input に i 番目の --chapters)。"
            "空文字 '' を渡せば '明示的にチャプター 0 個'。"
            "未指定なら --chapter-interval による周期チャプター。"
            "foltia CM カット結果を入れる用途を想定。例: --chapters '10.5,123.4,456.7'"
        ),
    )
    p.add_argument(
        "--chapters-file",
        action="append",
        default=[],
        metavar="FILE",
        help=(
            "明示チャプター点をファイルから読む。1行1秒数 (or HH:MM:SS.mmm) "
            "の単純フォーマット。--input と同数指定で per-item ペア。"
            "ファイル名に '-' を指定すれば '無し' (周期チャプター)、空文字 '' は '明示0個'。"
        ),
    )
    p.add_argument(
        "--no-ts-probe",
        action="store_true",
        help="入力TSのSDT/PAT自動解析を無効化 (チャンネル情報は CLI/list で明示指定したものだけ使う)",
    )
    # foltia ANIME LOCKER HTTP API 連携
    p.add_argument(
        "--foltia-url",
        metavar="URL",
        help=(
            "foltia ホスト URL (例: http://foltia.local)。"
            "ホスト名だけでも可: 自動で /api/v1/ が補完される。"
            "API が別パスに配置されている場合は完全な base URL を指定可"
            "(例: http://foltia.local/foltia/php/api/v1/)。"
            "指定すると各 input ファイル名で foltia に問い合わせて "
            "CM カット由来チャプター・サブタイトル・局情報を取得"
        ),
    )
    p.add_argument(
        "--foltia-user",
        metavar="USER",
        help="foltia API の Basic Auth ユーザ名 (環境変数 FOLTIA_USER でも可)",
    )
    p.add_argument(
        "--foltia-pass",
        metavar="PASS",
        help="foltia API の Basic Auth パスワード (環境変数 FOLTIA_PASS でも可)",
    )
    p.add_argument(
        "--foltia-fields",
        default="",
        metavar="LIST",
        help=(
            "foltia の値で **強制上書き** する項目 (カンマ区切り)。"
            "選択肢: chapters / subtitle / channel / all。"
            "既定 (未指定): foltia は fallback として動作し、"
            "ローカルで解決できなかった項目だけを補完する "
            "(未知地域の地上波の局名等)"
        ),
    )
    p.add_argument(
        "--foltia-timeout-sec",
        type=float,
        default=10.0,
        help="foltia API タイムアウト秒 (既定 10)",
    )
    p.add_argument(
        "--chapter-interval",
        type=int,
        default=300,
        dest="chapter_interval_sec",
        help="チャプター間隔秒 (既定 300、0 で無効)",
    )
    p.add_argument("--no-marks", action="store_true", help="PlayListMark を生成しない")
    p.add_argument(
        "--no-api",
        action="store_true",
        help="しょぼいカレンダーAPI を呼ばずファイル名フォールバックのみ使う",
    )
    p.add_argument(
        "--api-cache-dir",
        default=str(DEFAULT_CACHE_DIR),
        help=f"API キャッシュディレクトリ (既定: {DEFAULT_CACHE_DIR})",
    )
    p.add_argument(
        "--api-timeout-sec",
        type=int,
        default=10,
        help="API タイムアウト秒 (既定 10)",
    )


def _add_build_common(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--copy-mode",
        choices=("copy", "move", "link"),
        default="copy",
        help="STREAM への入力配置方法 (既定: copy)",
    )
    p.add_argument("--no-backup", action="store_true", help="BACKUP ミラーを作らない")
    p.add_argument("--overwrite", action="store_true", help="既存出力を上書き")
    p.add_argument("--report", help="ビルドレポート JSON の出力先")


def _add_plan(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("plan", help="プラン JSON を生成しプレビュー表示")
    _add_input_args(p)
    _add_plan_common(p)
    p.add_argument("--plan", required=True, help="出力プラン JSON のパス")
    p.set_defaults(func=cmd_plan)


def _add_build(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("build", help="プラン JSON を読んで BDAV をビルド")
    p.add_argument("--plan", required=True, help="入力プラン JSON")
    p.add_argument("--output", required=True, help="出力 BDAV ディレクトリ (例: /work/disc1)")
    p.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="review=true 項目があっても確認プロンプトを出さずに進める",
    )
    _add_build_common(p)
    p.set_defaults(func=cmd_build)


def _add_author(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("author", help="plan + build を一発実行 (--dry-run でプレビューのみ)")
    _add_input_args(p)
    _add_plan_common(p)
    _add_build_common(p)
    p.add_argument("--output", help="出力 BDAV ディレクトリ (--dry-run 時は省略可)")
    p.add_argument("--dry-run", action="store_true", help="プレビュー表示のみで終了")
    p.add_argument("--yes", "-y", action="store_true", help="プロンプトを出さない")
    p.add_argument(
        "--plan-out",
        help="(オプション) 生成したプラン JSON をこのパスに書き出す",
    )
    p.set_defaults(func=cmd_author)


# ============================================================ commands


def cmd_plan(args: argparse.Namespace) -> int:
    plan = _build_plan(args)
    out = Path(args.plan).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    plan.write(out)
    _print_preview(plan)
    _info(f"\nWrote plan: {out}")
    _info(f"Next: bdav build --plan {out} --output <BDAV_DIR>")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan).expanduser()
    plan = Plan.read(plan_path)
    output = Path(args.output).expanduser()

    _print_preview(plan)
    # quiet mode は実質 --yes 扱い (シェルスクリプト用途)
    auto_yes = args.yes or _VERBOSITY == 0
    needs_review = [it for it in plan.items if it.review]
    if needs_review and not auto_yes:
        print(f"\n{len(needs_review)} item(s) flagged review=true.", file=sys.stderr)
        if not _confirm("Proceed with build? [y/N]: "):
            print("aborted.", file=sys.stderr)
            return 1

    return _run_build(plan, output, args)


def cmd_probe(args: argparse.Namespace) -> int:
    from .tsparse import probe_si_tables

    cmap = load_channel_map()
    _info(
        f"{'file':40s} {'ONID':>6s}  {'TSID':>6s}  {'SID':>6s}  "
        f"{'resolved':>22s}  {'strength':>10s}  service_name(raw hex)"
    )
    for f in args.files:
        path = Path(f).expanduser()
        if not path.is_file():
            print(f"  {path}: not found", file=sys.stderr)
            continue
        try:
            p = probe_si_tables(path)
        except OSError as e:
            print(f"  {path}: {e}", file=sys.stderr)
            continue
        entry, strength = cmap.find_by_triplet(
            p.original_network_id, p.transport_stream_id, p.service_id
        )
        if entry is not None:
            ch_label = f"{entry.name}({entry.number})"
        elif strength == "ambiguous":
            ch_label = "ambiguous (multiple SID)"
        elif p.service_id == 0:
            ch_label = "no SDT"
        else:
            ch_label = "—"
        name_hex = p.eit_service_name.hex() if p.eit_service_name else ""
        _info(
            f"  {path.name:38s} {p.original_network_id:>6d}  "
            f"{p.transport_stream_id:>6d}  {p.service_id:>6d}  "
            f"{ch_label:>22s}  {strength:>10s}  {name_hex}"
        )
    return 0


def cmd_author(args: argparse.Namespace) -> int:
    plan = _build_plan(args)
    _print_preview(plan)

    if args.plan_out:
        path = Path(args.plan_out).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        plan.write(path)
        _info(f"\nWrote plan: {path}")

    if args.dry_run:
        _info("\n--dry-run: build skipped.")
        return 0

    if not args.output:
        print("error: --output is required (unless --dry-run)", file=sys.stderr)
        return 2

    auto_yes = args.yes or _VERBOSITY == 0
    needs_review = [it for it in plan.items if it.review]
    if needs_review and not auto_yes:
        print(f"\n{len(needs_review)} item(s) flagged review=true.", file=sys.stderr)
        if not _confirm("Proceed with build? [y/N]: "):
            print("aborted.", file=sys.stderr)
            return 1

    return _run_build(plan, Path(args.output).expanduser(), args)


# ============================================================ plan building


def _build_plan(args: argparse.Namespace) -> Plan:
    cmap = load_channel_map(extra_paths=[Path(p) for p in args.channel_map])
    inputs = _collect_inputs(args, cmap)
    if not inputs:
        raise SystemExit("error: no inputs (use --input-dir / --input / --list)")

    fmt: FormatId = args.subtitle_format
    client = None
    cache_lookup: dict[int, dict] = {}
    if not args.no_api:
        cache_dir = Path(args.api_cache_dir).expanduser()
        client = SyobocalClient(cache_dir=cache_dir, timeout_sec=args.api_timeout_sec)

    plan_default_name, plan_default_number = _resolve_plan_channel_default(args, len(inputs))
    plan_default_name, plan_default_number = _resolve_channel_pair(
        plan_default_name, plan_default_number, cmap
    )

    plan = Plan(
        subtitle_format=fmt,
        episode_pad=args.episode_pad,
        channel_name=plan_default_name,
        channel_number=plan_default_number if plan_default_number is not None else 0xFFFF,
        chapter_interval_sec=args.chapter_interval_sec,
        write_marks=not args.no_marks,
    )

    for idx, spec in enumerate(inputs, start=1):
        path = spec.path
        info = parse_foltia_filename(path)
        program_title = ""
        subtitle = ""
        source = "manual"
        review = info.review_required
        warnings = list(info.warnings)
        manual_title = spec.title

        # subtitle 解決の優先順位:
        #   (1) ユーザー --title 明示
        #   (2) しょぼいカレンダー API (常に最新、authoritative)
        #   (3) foltia API キャッシュ (last-resort fallback、Syobocal 不通 or その回未登録時)
        #   (4) ファイル名フォールバック
        if manual_title:
            subtitle = manual_title
            source = "manual"
        elif client is not None and info.tid is not None:
            tid = info.tid
            if tid not in cache_lookup:
                cache_lookup[tid] = {
                    "title": client.get_title(tid) or "",
                    "subtitles": client.get_subtitles(tid),
                }
            entry = cache_lookup[tid]
            program_title = entry["title"]
            if info.episode_no is not None:
                resolved = entry["subtitles"].get(info.episode_no, "")
                if resolved:
                    subtitle = resolved
                    source = "syobocal"
                elif spec.foltia_recording and spec.foltia_recording.subtitle:
                    # Syobocal にその回が登録されていない → foltia キャッシュを fallback
                    subtitle = spec.foltia_recording.subtitle
                    source = "foltia"
                else:
                    source = "filename"
                    review = True
                    warnings.append("subtitle not found in syobocal response")
            else:
                # episode_no が取れない (foltia 命名の "TID--" = #7.5 等の小数話数)。
                # Syobocal の SubTitles API は整数 Count キーでしか引けないので飛ばし、
                # foltia 側に subtitle (例: "#7.5 How to Get Stronger") があればそれを使う。
                if spec.foltia_recording and spec.foltia_recording.subtitle:
                    subtitle = spec.foltia_recording.subtitle
                    source = "foltia"
                    # foltia が答えを持っている → 自動入力で信頼可能、review は外す
                    review = False
                else:
                    source = "filename"
        elif spec.foltia_recording and spec.foltia_recording.subtitle:
            # Syobocal 自体が無効/不通 (例: --no-api) → foltia キャッシュを使う
            subtitle = spec.foltia_recording.subtitle
            source = "foltia"
        else:
            source = "filename"

        if manual_title:
            formatted = manual_title
        else:
            formatted = format_title(
                fmt=fmt,
                program_title=program_title,
                episode_no=info.episode_no,
                subtitle=subtitle,
                fallback=path.stem,
                episode_pad=args.episode_pad,
            )

        rec_time = parse_rec_time(spec.rec_time) if spec.rec_time else _default_rec_time(path)
        clip_id = f"{idx:05d}"
        size_bytes = _estimate_stream_size(path)

        plan.items.append(
            PlanItem(
                input=str(path),
                clip_id=clip_id,
                size_bytes=size_bytes,
                tid=info.tid,
                episode_no=info.episode_no,
                program_title=program_title,
                subtitle=subtitle,
                formatted_title=formatted,
                rec_time=rec_time.isoformat(timespec="seconds") if rec_time else "",
                channel_name=spec.channel_name,
                channel_number=spec.channel_number,
                channel_resolved_from_ts=spec.channel_resolved_from_ts,
                chapters=list(spec.chapters) if spec.chapters is not None else [],
                chapters_explicit=spec.chapters is not None,
                source=source,
                review=review,
                warnings=warnings,
            )
        )

    return plan


@dataclass
class _InputSpec:
    path: Path
    title: str = ""
    rec_time: str = ""
    channel_name: str = ""
    channel_number: int | None = None
    channel_resolved_from_ts: bool = False
    chapters: list[float] | None = None  # None=未指定 (周期), []=明示0個, [...]=明示
    # foltia API のレスポンスをスタッシュ (subtitle は後段の syobocal フォールバックで使う)
    foltia_recording: FoltiaRecording | None = None


def _collect_inputs(args: argparse.Namespace, cmap: ChannelMap) -> list[_InputSpec]:
    """Combine --input-dir / --input / --list into a unified input spec list."""
    items: list[_InputSpec] = []

    if args.input_dir:
        for p in _expand_input_dir_arg(args.input_dir):
            items.append(_InputSpec(path=p))

    if args.list_file:
        items.extend(_load_list_file(Path(args.list_file).expanduser()))

    items.extend(_collect_argv_inputs(args))

    no_ts_probe = bool(getattr(args, "no_ts_probe", False))
    foltia_client, foltia_fields = _build_foltia_client(args)

    for it in items:
        if not it.path.is_file():
            raise SystemExit(f"error: input not found: {it.path}")
        # (1) チャンネルマップで補完 (片方指定の場合)
        it.channel_name, it.channel_number = _resolve_channel_pair(
            it.channel_name, it.channel_number, cmap
        )
        # (2) foltia API (--foltia-url 指定時): chapters / subtitle / channel を取得
        if foltia_client is not None:
            _apply_foltia_overlay(it, foltia_client, foltia_fields)
        # (3) 両方とも未指定なら TS の SDT/PAT を probe → service_id 経由で補完
        if not no_ts_probe and not it.channel_name and it.channel_number is None:
            ts_name, ts_num = _resolve_channel_from_ts(it.path, cmap)
            if ts_name or ts_num is not None:
                it.channel_name = ts_name
                it.channel_number = ts_num
                it.channel_resolved_from_ts = True

    return items


def _build_foltia_client(
    args: argparse.Namespace,
) -> tuple[FoltiaClient | None, set[str]]:
    """--foltia-url が指定されていればクライアントを返す. 同時に欲しい field 集合も返す."""
    url = getattr(args, "foltia_url", None)
    if not url:
        return None, set()
    user = getattr(args, "foltia_user", None) or os.environ.get("FOLTIA_USER")
    pwd = getattr(args, "foltia_pass", None) or os.environ.get("FOLTIA_PASS")
    timeout = float(getattr(args, "foltia_timeout_sec", 10.0))
    client = FoltiaClient(url, username=user, password=pwd, timeout_sec=timeout)

    fields_raw = (getattr(args, "foltia_fields", "") or "").lower()
    force_fields = {f.strip() for f in fields_raw.split(",") if f.strip()}
    if "all" in force_fields:
        force_fields = {"chapters", "subtitle", "channel"}
    valid = {"chapters", "subtitle", "channel"}
    bad = force_fields - valid
    if bad:
        raise SystemExit(
            f"error: --foltia-fields contains unknown values: {sorted(bad)} "
            f"(valid: {sorted(valid | {'all'})})"
        )
    return client, force_fields


def _apply_foltia_overlay(
    spec: _InputSpec, client: FoltiaClient, force_fields: set[str]
) -> None:
    """foltia API でメタを取得し、ユーザ未指定の項目を補完する.

    chapter / channel は早期 (この関数内) で fallback として埋める。
    **subtitle は意図的にここでは埋めない**: foltia の subtitle は録画後 24h
    以内のキャッシュなので、その後しょぼいカレンダー側で更新された
    サブタイトル (typo 修正・遅延登録等) を取りこぼす可能性がある。
    そのため bdav はしょぼいカレンダー直接照会を常に優先し、subtitle は
    `_resolve_subtitle_with_foltia_fallback` で後段の syobocal loop 中に
    last-resort fallback として参照する。

    ``force_fields`` に含まれる項目は、ローカル値があっても **強制上書き**:
        - "chapters"  ─ foltia の CM カット由来チャプターで上書き
        - "subtitle"  ─ foltia の subtitle を syobocal より優先 (キャッシュ古くてもこれを使う)
        - "channel"   ─ foltia の station.name/remote_no で上書き
    """
    try:
        rec = client.get_recording(spec.path.name)
    except FoltiaApiError as e:
        print(f"warning: foltia API: {e}", file=sys.stderr)
        return
    if rec is None:
        # 404 — foltia に登録なし。静かに無視 (ローカル経路だけ使う)
        return

    # 後段の subtitle fallback のために stash しておく
    spec.foltia_recording = rec

    # chapters
    if rec.chapters_sec and ("chapters" in force_fields or spec.chapters is None):
        spec.chapters = list(rec.chapters_sec)

    # subtitle: force-override のときだけ早期反映 (それ以外は後段で syobocal の後に判断)
    if "subtitle" in force_fields and rec.subtitle:
        spec.title = rec.subtitle

    # channel
    if rec.station.name and ("channel" in force_fields or not spec.channel_name):
        spec.channel_name = rec.station.name
    if rec.station.remote_no is not None and (
        "channel" in force_fields or spec.channel_number is None
    ):
        spec.channel_number = rec.station.remote_no


_TS_SUFFIXES = {".ts", ".m2ts", ".mts", ".m2t"}


def _expand_input_dir_arg(arg: str) -> list[Path]:
    """--input-dir の値からファイルパスのリストを返す.

    - グロブパターン (``*`` ``?`` ``[`` を含む) → glob 展開して列挙
    - ディレクトリ                                → 中の .ts/.m2ts/.m2t/.mts を列挙
    - 単一ファイル                                → 1要素のリスト

    いずれも foltia 命名 (TID-EpNo-...) に基づいて話数順にソート。
    """
    expanded = os.path.expanduser(arg)
    if any(c in expanded for c in "*?["):
        matched = [Path(p) for p in _glob.glob(expanded)]
        files = [p for p in matched if p.is_file() and p.suffix.lower() in _TS_SUFFIXES]
        if not files:
            raise SystemExit(
                f"error: --input-dir pattern matched no .ts/.m2ts/.m2t/.mts files: {arg}"
            )
        return _sort_by_foltia_episode(files)

    p = Path(expanded)
    if p.is_dir():
        return [info.path for info in scan_input_dir(p)]
    if p.is_file():
        return [p]
    raise SystemExit(f"error: --input-dir not found: {arg}")


def _sort_by_foltia_episode(paths: list[Path]) -> list[Path]:
    """foltia ファイル名から話数を引いて昇順に並べる. 話数が取れないものは末尾."""

    def key(path: Path) -> tuple:
        info = parse_foltia_filename(path)
        return (
            info.episode_no is None,
            info.episode_no if info.episode_no is not None else 10**9,
            path.name,
        )

    return sorted(paths, key=key)


def _resolve_channel_from_ts(path: Path, cmap: ChannelMap) -> tuple[str, int | None]:
    """TS から SDT/PAT を probe して channels.toml の triplet 逆引きで補完.

    照合は (ONID, TSID, SID) triplet → (ONID, SID) → SID 単独 の順にフォールバック。
    SID 単独で同 SID を共有する複数局が登録されている場合は ambiguous として解決を保留する。
    """
    from .tsparse import probe_si_tables

    try:
        p = probe_si_tables(path)
    except OSError:
        return "", None
    if p.service_id == 0:
        return "", None
    entry, _ = cmap.find_by_triplet(p.original_network_id, p.transport_stream_id, p.service_id)
    if entry is None:
        return "", None
    return entry.name, entry.number


def _resolve_channel_pair(
    name: str, number: int | None, cmap: ChannelMap
) -> tuple[str, int | None]:
    """片方しか指定されていなければチャンネルマップで補完する.

    両方指定されていればそのまま返す (ユーザ値が勝つ)。
    片方も指定されていなければ何もしない。
    """
    if name and number is None:
        looked = cmap.name_to_number(name)
        if looked is not None:
            return name, looked
    elif number is not None and not name:
        looked = cmap.number_to_name(number)
        if looked is not None:
            return looked, number
    return name, number


def _collect_argv_inputs(args: argparse.Namespace) -> list[_InputSpec]:
    """Pair --input with --title / --channel-name / --channel-number positionally.

    Rules (per --channel-name; same rule applies to --channel-number):
    - If N (== len(--input)) → per-item pairing (混在録画).
    - If 1 and N > 1            → 単一値は Plan-level デフォルトに集約 (per-item は空)。
    - If 0                      → per-item は空 (Plan-level デフォルトにフォールバック)。
    - Otherwise                 → エラー。
    """
    inputs = list(args.input)
    titles = list(args.title)
    if not inputs:
        return []

    _validate_count(args.channel_name, len(inputs), "--channel-name")
    _validate_count(args.channel_number, len(inputs), "--channel-number")
    _validate_count(args.chapters, len(inputs), "--chapters")
    _validate_count(args.chapters_file, len(inputs), "--chapters-file")

    per_item_names = list(args.channel_name) if len(args.channel_name) == len(inputs) else []
    per_item_nums = list(args.channel_number) if len(args.channel_number) == len(inputs) else []

    out: list[_InputSpec] = []
    for i, src in enumerate(inputs):
        chapters = _resolve_per_item_chapters(args, i, len(inputs))
        out.append(
            _InputSpec(
                path=Path(src).expanduser(),
                title=titles[i] if i < len(titles) else "",
                channel_name=per_item_names[i] if per_item_names else "",
                channel_number=per_item_nums[i] if per_item_nums else None,
                chapters=chapters,
            )
        )
    return out


def _resolve_per_item_chapters(
    args: argparse.Namespace, idx: int, n: int
) -> list[float] | None:
    """--chapters / --chapters-file から i 番目の入力に対するチャプター列を返す.

    返り値:
        None       — 未指定 (周期チャプター)
        []         — 明示的に「チャプター 0 個」
        [秒, ...]  — 明示チャプター
    """
    inline = list(args.chapters)
    file_args = list(args.chapters_file)

    # inline 優先 (両方指定はエラー)
    if inline and file_args:
        raise SystemExit("error: --chapters と --chapters-file は同時指定不可")

    if inline:
        value = inline[idx] if len(inline) == n else inline[0]
        return _parse_chapter_csv(value)
    if file_args:
        value = file_args[idx] if len(file_args) == n else file_args[0]
        return _parse_chapter_file_arg(value)
    return None


def _parse_chapter_csv(text: str) -> list[float]:
    """--chapters の値をパース. 空文字なら [] (明示 0 個)."""
    text = text.strip()
    if not text:
        return []
    out: list[float] = []
    for token in text.replace(";", ",").split(","):
        token = token.strip()
        if not token:
            continue
        out.append(_parse_time_value(token))
    return out


def _parse_chapter_file_arg(value: str) -> list[float] | None:
    """--chapters-file の値をパース. '-' は None (周期), 空文字は [] (明示0個)."""
    s = value.strip()
    if s == "-":
        return None
    if not s:
        return []
    return _read_chapter_file(Path(s).expanduser())


def _read_chapter_file(path: Path) -> list[float]:
    """1行1チャプターのテキストファイルを読む. 秒数 or HH:MM:SS[.mmm] を受け付ける. # で始まる行はコメント."""
    if not path.is_file():
        raise SystemExit(f"error: --chapters-file not found: {path}")
    out: list[float] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            out.append(_parse_time_value(line))
        except ValueError as e:
            raise SystemExit(f"error: {path}:{line_no}: {e}") from None
    return out


def _parse_time_value(token: str) -> float:
    """'12.5' or '0:00:12.500' or '00:00:12' を秒数 (float) に."""
    s = token.strip()
    if ":" in s:
        parts = s.split(":")
        if len(parts) == 2:
            h, m, rest = "0", parts[0], parts[1]
        elif len(parts) == 3:
            h, m, rest = parts
        else:
            raise ValueError(f"bad time format: {token!r}")
        try:
            return int(h) * 3600 + int(m) * 60 + float(rest)
        except ValueError:
            raise ValueError(f"bad time format: {token!r}") from None
    try:
        return float(s)
    except ValueError:
        raise ValueError(f"bad time format: {token!r}") from None


def _validate_count(values: list, n: int, flag: str) -> None:
    if not values:
        return
    if len(values) in (1, n):
        return
    raise SystemExit(
        f"error: {flag} count ({len(values)}) must equal --input count ({n}) or be exactly 1"
    )


def _resolve_plan_channel_default(
    args: argparse.Namespace, input_count: int
) -> tuple[str, int | None]:
    """Plan-level (disc default) は単一値指定時のみセット。

    --input が空で --input-dir / --list だけのときも、単一値はディスク全体既定として扱う。
    --input と同数指定された場合は per-item に振っているので Plan-level は空のままにする。
    """
    if not args.input:
        name = args.channel_name[0] if len(args.channel_name) == 1 else ""
        if len(args.channel_name) > 1:
            raise SystemExit(
                f"error: --channel-name has {len(args.channel_name)} values "
                "but --input was not used (only one disc-wide value is allowed here)"
            )
        num: int | None = None
        if len(args.channel_number) == 1:
            num = args.channel_number[0]
        elif len(args.channel_number) > 1:
            raise SystemExit(
                f"error: --channel-number has {len(args.channel_number)} values "
                "but --input was not used (only one disc-wide value is allowed here)"
            )
        return name, num

    if len(args.channel_name) == 1 and input_count > 1:
        name = args.channel_name[0]
    else:
        name = ""
    if len(args.channel_number) == 1 and input_count > 1:
        num = args.channel_number[0]
    else:
        num = None
    return name, num


def _load_list_file(path: Path) -> list[_InputSpec]:
    text = path.read_text(encoding="utf-8")
    out: list[_InputSpec] = []
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        if not isinstance(data, list):
            raise ValueError(f"{path}: JSON list file must contain an array")
        for idx, entry in enumerate(data, start=1):
            if not isinstance(entry, dict):
                raise ValueError(f"{path}: JSON entry {idx} must be an object")
            if "path" not in entry or str(entry.get("path", "")).strip() == "":
                raise ValueError(f"{path}: JSON entry {idx}: path is required")
            p = Path(str(entry["path"])).expanduser()
            ch_num_raw = entry.get("channel_number")
            try:
                ch_num = int(ch_num_raw) if ch_num_raw not in (None, "", "null") else None
            except (TypeError, ValueError):
                raise ValueError(
                    f"{path}: JSON entry {idx}: channel_number must be an integer"
                ) from None
            out.append(
                _InputSpec(
                    path=p,
                    title=str(entry.get("title", "")),
                    rec_time=str(entry.get("rec_time", "")),
                    channel_name=str(entry.get("channel_name", "")),
                    channel_number=ch_num,
                )
            )
        return out
    # TSV: path<TAB>title<TAB>rec_time<TAB>channel_name<TAB>channel_number
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        cols = line.split("\t")
        if not cols[0]:
            raise ValueError(f"{path}:{line_no}: empty path")
        ch_num_str = cols[4].strip() if len(cols) > 4 else ""
        out.append(
            _InputSpec(
                path=Path(cols[0]).expanduser(),
                title=cols[1] if len(cols) > 1 else "",
                rec_time=cols[2] if len(cols) > 2 else "",
                channel_name=cols[3] if len(cols) > 3 else "",
                channel_number=int(ch_num_str) if ch_num_str and ch_num_str.lower() != "null" else None,
            )
        )
    return out


# ============================================================ build runner


def _run_build(plan: Plan, output: Path, args: argparse.Namespace) -> int:
    import time

    from .bdav_writer import BuildItem, BuildReport, TitleMeta, build_bdav_tree

    bdav_dir = output if output.name == "BDAV" else output / "BDAV"
    items: list[BuildItem] = []
    for it in plan.items:
        ch_name = it.channel_name or plan.channel_name
        ch_number = it.channel_number if it.channel_number is not None else plan.channel_number
        meta = TitleMeta(
            title=it.formatted_title or it.subtitle or it.input,
            rec_time=parse_rec_time(it.rec_time) if it.rec_time else None,
            channel_name=ch_name,
            channel_number=ch_number,
            chapter_interval_sec=plan.chapter_interval_sec,
            write_marks=plan.write_marks,
            chapters_sec=list(it.chapters) if it.chapters_explicit else None,
        )
        items.append(BuildItem(source=Path(it.input).expanduser(), meta=meta, clip_id=it.clip_id))

    _info(f"\nBuilding {len(items)} clip(s) -> {bdav_dir}")
    width = len(str(len(items)))
    state = {"t0": 0.0}  # per-item start time (mutable across callbacks)

    def on_start(i: int, n: int, item: BuildItem) -> None:
        state["t0"] = time.perf_counter()
        size_mb = item.source.stat().st_size / (1024 * 1024) if item.source.is_file() else 0.0
        _info(
            f"  [{i:>{width}}/{n}] {item.clip_id or f'{i:05d}'}  "
            f"{item.source.name} ({size_mb:.0f} MB)... ",
            end="",
            flush=True,
        )

    def on_done(i: int, n: int, item: BuildItem, entry: dict) -> None:
        elapsed = time.perf_counter() - state["t0"]
        _info(
            f"{elapsed:.1f}s  →  {entry['title']} "
            f"({entry['duration_sec']}s, {entry['ep_count']} EP)"
        )
        _debug(
            f"      source={entry['source']} packets={entry['packets']}"
        )

    report: BuildReport = build_bdav_tree(
        items,
        bdav_dir,
        overwrite=args.overwrite,
        write_backup=not args.no_backup,
        copy_mode=args.copy_mode,
        on_item_start=on_start if _VERBOSITY >= 1 else None,
        on_item_complete=on_done if _VERBOSITY >= 1 else None,
    )

    _info(f"BDAV written: {report.bdav_dir}")

    if args.report:
        Path(args.report).expanduser().write_text(
            json.dumps(
                {"bdav_dir": str(report.bdav_dir), "items": report.items},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    return 0


# ============================================================ helpers


def _print_preview(plan: Plan) -> None:
    fmt_label = plan.subtitle_format
    _info(f"Resolved {len(plan.items)} item(s)  format={fmt_label}")
    for it in plan.items:
        tag = it.source
        if it.review:
            tag += ",review"
        ch_name = it.channel_name or plan.channel_name
        ch_number = it.channel_number if it.channel_number is not None else plan.channel_number
        ch_str = _format_channel_label(ch_name, ch_number)
        if it.channel_resolved_from_ts and ch_str:
            ch_str += " (from TS)"
        chap_str = ""
        if it.chapters_explicit:
            chap_str = f"  chapters={len(it.chapters)}"
        size_str = f"  {_format_bytes(it.size_bytes)}" if it.size_bytes else ""
        _info(f"  {it.clip_id}: {it.formatted_title}  [{tag}]{ch_str}{chap_str}{size_str}")
        for w in it.warnings:
            _info(f"      ! {w}")
    total = sum(it.size_bytes for it in plan.items)
    if total > 0:
        _info("")
        for line in _format_disc_summary(total, len(plan.items)):
            _info(line)


def _estimate_stream_size(path: Path) -> int:
    """STREAM/ に置かれたときの推定サイズ.

    188byte TS (.ts/.m2t) は packet wrap で 192byte M2TS に展開されるため
    ``size * 192/188`` ≈ +2.13% になる。.m2ts (192byte) はそのまま。
    末尾の 6144byte パディングは数 KB なので無視。
    """
    try:
        sz = path.stat().st_size
    except OSError:
        return 0
    if path.suffix.lower() in (".ts", ".m2t"):
        packets = sz // 188
        return packets * 192
    return sz


def _format_bytes(b: int) -> str:
    if b >= 1_000_000_000:
        return f"{b / 1_000_000_000:.2f} GB"
    if b >= 1_000_000:
        return f"{b / 1_000_000:.2f} MB"
    if b >= 1_000:
        return f"{b / 1_000:.2f} KB"
    return f"{b} B"


def _format_disc_summary(total_bytes: int, item_count: int) -> list[str]:
    """合計容量 + 各 BD-R メディアの適合判定を整形して返す (行のリスト)."""
    lines = [
        f"Total disc usage estimate: {_format_bytes(total_bytes)} "
        f"across {item_count} clip(s)"
    ]
    recommended = None
    for label, cap, desc in _BD_MEDIA:
        pct = (total_bytes / cap * 100) if cap > 0 else 0
        if total_bytes <= cap:
            mark = "[OK]  "
            if recommended is None:
                recommended = label
        else:
            mark = "[NG]  "
        lines.append(
            f"  {mark}{label:11s} {desc:24s}  "
            f"{pct:6.1f}% full ({_format_bytes(cap)} capacity)"
        )
    if recommended is None:
        lines.append(
            f"  ⚠ Exceeds the largest single disc ({_BD_MEDIA[-1][0]}). "
            f"Split into multiple discs."
        )
    else:
        lines.append(f"  → Recommended media: {recommended}")
    return lines


def _format_channel_label(name: str, number: int) -> str:
    if not name and number == 0xFFFF:
        return ""
    if name and number != 0xFFFF:
        return f"  ch={name}({number})"
    if name:
        return f"  ch={name}"
    return f"  ch={number}"


def _confirm(prompt: str) -> bool:
    try:
        ans = input(prompt).strip().lower()
    except EOFError:
        return False
    return ans in ("y", "yes")


def _default_rec_time(path: Path) -> dt.datetime | None:
    m = _FOLTIA_DATETIME_RE.search(path.stem)
    if m:
        date, hm, sec = m.groups()
        try:
            return dt.datetime.strptime(date + hm + (sec or "00"), "%Y%m%d%H%M%S")
        except ValueError:
            pass
    try:
        return dt.datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return None


# ============================================================ entry point


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    _set_verbosity(args)
    try:
        return int(args.func(args) or 0)
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except (FileExistsError, OSError, ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
