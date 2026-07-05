"""録画局名 ↔ 番号 のマッピングをロードして双方向解決する.

ソースは下記を順に読み、後で読まれたものが先のエントリを上書きする:

1. パッケージ同梱 ``bdav/data/channels.toml`` (デフォルト)
2. ``~/.config/bdav/channels.toml`` (ユーザ全体上書き)
3. ``--channel-map`` で渡された TOML (案件ごとの上書き)

各エントリは ``[[channel]]`` ブロック:

.. code-block:: toml

    [[channel]]
    number = 211
    name = "BS11"
    category = "BS"          # 任意
    region   = "kanto"       # 任意
    note     = "..."         # 任意

``name`` は正規化 (大文字化・全角→半角・"ー"→"-") して比較されるので、
``"AT-X"`` ``"at-x"`` ``"ＡＴ−Ｘ"`` 等の表記揺れは同一視される。
"""

from __future__ import annotations

import tomllib
import unicodedata
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Iterable

USER_CONFIG_PATH = Path.home() / ".config" / "bdav" / "channels.toml"


@dataclass
class ChannelEntry:
    """局エントリ.

    ARIB STD-B10 の全国一意識別子は **(original_network_id, transport_stream_id,
    service_id) の triplet**。triplet が指定されている場合は厳密一致が優先される。
    SID 単独しか分からない (BS/CS のケースが大半) ならば SID 単独マッチでも可。
    """

    number: int
    name: str
    service_id: int | None = None
    network_id: int | None = None  # ONID (original_network_id)。地域別の地上波で必要
    transport_stream_id: int | None = None  # TSID。多MUX編成内で SID が衝突する場合に必要
    category: str = ""
    region: str = ""
    note: str = ""
    aliases: list[str] = field(default_factory=list)

    @property
    def effective_service_id(self) -> int:
        return self.service_id if self.service_id is not None else self.number


class ChannelMap:
    def __init__(self) -> None:
        self._by_name: dict[str, ChannelEntry] = {}
        self._by_number: dict[int, ChannelEntry] = {}
        # SID単独 (fallback): 同 SID に複数局がぶら下がるケースは "重複あり" として保持
        self._by_sid: dict[int, list[ChannelEntry]] = {}
        # 厳密 triplet
        self._by_triplet: dict[tuple[int, int, int], ChannelEntry] = {}
        # (ONID, SID) — TSID 不明だが ONID は判明している中間ケース
        self._by_onid_sid: dict[tuple[int, int], ChannelEntry] = {}
        self._entries: list[ChannelEntry] = []

    def add(self, entry: ChannelEntry) -> None:
        norm = _normalize(entry.name)
        self._by_name[norm] = entry
        for alias in entry.aliases:
            self._by_name[_normalize(alias)] = entry
        self._by_number[entry.number] = entry
        sid = entry.effective_service_id
        self._by_sid.setdefault(sid, []).append(entry)
        if entry.network_id is not None and entry.transport_stream_id is not None:
            self._by_triplet[(entry.network_id, entry.transport_stream_id, sid)] = entry
        if entry.network_id is not None:
            self._by_onid_sid[(entry.network_id, sid)] = entry
        self._entries.append(entry)

    def name_to_number(self, name: str) -> int | None:
        e = self._by_name.get(_normalize(name))
        return e.number if e else None

    def number_to_name(self, number: int) -> str | None:
        e = self._by_number.get(number)
        return e.name if e else None

    def get_by_name(self, name: str) -> ChannelEntry | None:
        return self._by_name.get(_normalize(name))

    def get_by_number(self, number: int) -> ChannelEntry | None:
        return self._by_number.get(number)

    def find_by_triplet(
        self, onid: int, tsid: int, sid: int
    ) -> tuple[ChannelEntry | None, str]:
        """放送リソース triplet から逆引き。マッチした strength を返す.

        Returns:
            (entry, strength) — strength は ``"triplet"`` / ``"onid+sid"`` /
            ``"sid"`` / ``"none"``。マッチしなければ ``(None, "none")``。
        """
        if sid <= 0:
            return None, "none"
        if tsid > 0 and onid > 0:
            hit = self._by_triplet.get((onid, tsid, sid))
            if hit is not None:
                return hit, "triplet"
        if onid > 0:
            hit = self._by_onid_sid.get((onid, sid))
            if hit is not None:
                return hit, "onid+sid"
        candidates = self._by_sid.get(sid, [])
        if len(candidates) == 1:
            return candidates[0], "sid"
        # SID 重複あり: ONID/TSID が無いと曖昧 → 解決不能
        if candidates:
            return None, "ambiguous"
        return None, "none"

    def find_by_service_id(self, service_id: int) -> ChannelEntry | None:
        """互換: SID 単独で曖昧でない場合のみ返す."""
        entry, strength = self.find_by_triplet(0, 0, service_id)
        return entry if strength != "none" else None

    def entries(self) -> list[ChannelEntry]:
        return list(self._entries)


def load_channel_map(extra_paths: Iterable[Path] = ()) -> ChannelMap:
    """同梱 + ユーザ + extra_paths の順でロードしてマージ."""
    cmap = ChannelMap()
    _merge_text(_bundled_text(), cmap)
    if USER_CONFIG_PATH.is_file():
        _merge_text(USER_CONFIG_PATH.read_text(encoding="utf-8"), cmap)
    for p in extra_paths:
        path = Path(p).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"channel map not found: {path}")
        _merge_text(path.read_text(encoding="utf-8"), cmap)
    return cmap


def _bundled_text() -> str:
    return (files("bdav.data") / "channels.toml").read_text(encoding="utf-8")


def _merge_text(text: str, cmap: ChannelMap) -> None:
    data = tomllib.loads(text)
    for raw in data.get("channel", []):
        name = str(raw.get("name", "")).strip()
        number = raw.get("number")
        if not name or not isinstance(number, int):
            continue
        aliases = [str(a) for a in raw.get("aliases", []) if isinstance(a, str)]
        sid_raw = raw.get("service_id")
        sid = int(sid_raw) if isinstance(sid_raw, int) else None
        onid_raw = raw.get("network_id")
        onid = int(onid_raw) if isinstance(onid_raw, int) else None
        tsid_raw = raw.get("transport_stream_id")
        tsid = int(tsid_raw) if isinstance(tsid_raw, int) else None
        cmap.add(
            ChannelEntry(
                number=number,
                name=name,
                service_id=sid,
                network_id=onid,
                transport_stream_id=tsid,
                category=str(raw.get("category", "")),
                region=str(raw.get("region", "")),
                note=str(raw.get("note", "")),
                aliases=aliases,
            )
        )


def _normalize(name: str) -> str:
    """大文字 + NFKC 正規化 + 'ー'→'-' で表記揺れを吸収."""
    s = unicodedata.normalize("NFKC", name).strip().upper()
    return s.replace("ー", "-").replace("−", "-").replace("‐", "-")
