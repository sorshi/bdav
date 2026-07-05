"""ビルドプランの dataclass と JSON I/O.

``bdav plan`` でこの形式の JSON を書き出し、ユーザがプレビューして
(必要なら手で書き換え) ``bdav build`` で読んでビルドする。

JSON 形式 (version=1):

.. code-block:: json

    {
      "version": 1,
      "subtitle_format": "default",
      "episode_pad": 0,
      "channel_name": "BS11",
      "channel_number": 211,
      "chapter_interval_sec": 300,
      "write_marks": true,
      "items": [
        {
          "input": "/rec/7581/7581-1-...ts",
          "clip_id": "00001",
          "tid": 7581,
          "episode_no": 1,
          "program_title": "アニメA",
          "subtitle": "はじまりの章",
          "formatted_title": "#1 はじまりの章",
          "rec_time": "2026-04-05T01:00:00",
          "channel_name": "",
          "channel_number": null,
          "source": "syobocal",
          "review": false
        }
      ]
    }

* トップレベルの ``channel_name`` / ``channel_number`` はディスク全体の既定値。
* ``items[].channel_name`` / ``items[].channel_number`` は **その録画固有の値**。
  空文字 / null の場合はトップレベル既定値にフォールバックする。
  混在録画 (例: BS11 と AT-X) の場合は各 item に個別値を入れる。

* ``formatted_title`` がビルド時に BDAV (info.bdav / .rpls) に書き込まれる最終値。
  ``bdav plan`` 実行時には ``subtitle_format`` + ``program_title`` + ``episode_no`` +
  ``subtitle`` から自動算出されるが、ユーザが手で書き換えても良い。
* ``source`` は ``syobocal`` (API取得) / ``filename`` (ファイル名フォールバック) /
  ``manual`` (手動編集) のいずれか。
* ``review = true`` は「自動解決に確証が無いので人間が確認すべき」を示すフラグ。
  ``bdav build`` 実行時に1件でも残っていれば、--yes 未指定なら確認プロンプトを出す。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

PLAN_VERSION = 1


@dataclass
class PlanItem:
    input: str
    clip_id: str
    tid: int | None = None
    episode_no: int | None = None
    program_title: str = ""
    subtitle: str = ""
    formatted_title: str = ""
    rec_time: str = ""  # ISO 8601 (空文字なら入力ファイル mtime を使う)
    # 録画局情報 (空文字 / None なら Plan-level の channel_name / channel_number にフォールバック)
    channel_name: str = ""
    channel_number: int | None = None
    # チャンネル情報が TS の SDT/PAT 自動解析由来か (preview の出所表示用)
    channel_resolved_from_ts: bool = False
    # クリップ開始からの秒数で指定する明示チャプター点リスト。
    # 空リスト [] かつ chapters_explicit=true なら「チャプター 0 個」、
    # 空リスト [] かつ chapters_explicit=false なら Plan の chapter_interval_sec で周期生成。
    # foltia ANIME LOCKER の CM カット結果を入れる用途。
    chapters: list[float] = field(default_factory=list)
    chapters_explicit: bool = False
    # STREAM/ に配置される際の推定サイズ (byte)。
    # 188byte TS は 192byte M2TS に wrap されるので約 2.1% 増える。
    # ディスク容量見積もり用 (本番ビルド前にプレビューで集計)。
    size_bytes: int = 0
    source: str = "manual"  # syobocal | foltia | filename | manual
    review: bool = False
    warnings: list[str] = field(default_factory=list)


@dataclass
class Plan:
    version: int = PLAN_VERSION
    subtitle_format: str = "default"
    episode_pad: int = 0
    channel_name: str = ""
    channel_number: int = 0xFFFF
    chapter_interval_sec: int = 300
    write_marks: bool = True
    items: list[PlanItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n"

    def write(self, path: Path) -> None:
        path.write_text(self.to_json(), encoding="utf-8")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Plan":
        if not isinstance(data, dict):
            raise ValueError("invalid plan: top-level JSON value must be an object")
        try:
            version = int(data.get("version", PLAN_VERSION))
        except (TypeError, ValueError):
            raise ValueError("invalid plan: version must be an integer") from None
        if version != PLAN_VERSION:
            raise ValueError(f"unsupported plan version: {version} (expected {PLAN_VERSION})")
        raw_items = data.get("items", [])
        if not isinstance(raw_items, list):
            raise ValueError("invalid plan: items must be a list")
        items = [_plan_item_from_dict(it, idx) for idx, it in enumerate(raw_items, start=1)]
        return cls(
            version=version,
            subtitle_format=str(data.get("subtitle_format", "default")),
            episode_pad=_int_field(data.get("episode_pad", 0), "episode_pad"),
            channel_name=str(data.get("channel_name", "")),
            channel_number=_int_field(data.get("channel_number", 0xFFFF), "channel_number"),
            chapter_interval_sec=_int_field(
                data.get("chapter_interval_sec", 300), "chapter_interval_sec"
            ),
            write_marks=bool(data.get("write_marks", True)),
            items=items,
        )

    @classmethod
    def read(cls, path: Path) -> "Plan":
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))


def parse_rec_time(value: str) -> datetime | None:
    s = value.strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def _is_number(value: Any) -> bool:
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        try:
            float(value)
            return True
        except ValueError:
            return False
    return False


def _plan_item_from_dict(it: Any, idx: int) -> PlanItem:
    if not isinstance(it, dict):
        raise ValueError(f"invalid plan: items[{idx}] must be an object")
    if "input" not in it or str(it.get("input", "")).strip() == "":
        raise ValueError(f"invalid plan: items[{idx}].input is required")
    chapters_raw = it.get("chapters", [])
    if not isinstance(chapters_raw, list):
        raise ValueError(f"invalid plan: items[{idx}].chapters must be a list")
    warnings_raw = it.get("warnings", [])
    if not isinstance(warnings_raw, list):
        raise ValueError(f"invalid plan: items[{idx}].warnings must be a list")
    try:
        return PlanItem(
            input=str(it["input"]),
            clip_id=str(it.get("clip_id", "")),
            tid=_int_or_none(it.get("tid")),
            episode_no=_int_or_none(it.get("episode_no")),
            program_title=str(it.get("program_title", "")),
            subtitle=str(it.get("subtitle", "")),
            formatted_title=str(it.get("formatted_title", "")),
            rec_time=str(it.get("rec_time", "")),
            channel_name=str(it.get("channel_name", "")),
            channel_number=_int_or_none(it.get("channel_number")),
            channel_resolved_from_ts=bool(it.get("channel_resolved_from_ts", False)),
            chapters=[float(c) for c in chapters_raw if _is_number(c)],
            chapters_explicit=bool(it.get("chapters_explicit", False)),
            size_bytes=_int_field(it.get("size_bytes", 0) or 0, f"items[{idx}].size_bytes"),
            source=str(it.get("source", "manual")),
            review=bool(it.get("review", False)),
            warnings=[str(w) for w in warnings_raw],
        )
    except ValueError as e:
        raise ValueError(f"invalid plan: items[{idx}]: {e}") from None


def _int_field(value: Any, field_name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field_name} must be an integer") from None


def _int_or_none(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    sval = str(value).strip()
    if sval == "" or sval.lower() == "null":
        return None
    return int(sval)
