from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

BASE_URL = "https://cal.syoboi.jp/json.php"


class SyobocalClient:
    def __init__(self, cache_dir: Path, timeout_sec: int = 10) -> None:
        self.cache_dir = cache_dir
        self.timeout_sec = timeout_sec
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def get_title(self, tid: int) -> str | None:
        data = self._get_json({"Req": "TitleMedium", "TID": str(tid)})
        if data is None:
            return None
        return _extract_title(tid, data)

    def get_subtitles(self, tid: int) -> dict[int, str]:
        data = self._get_json({"Req": "SubTitles", "TID": str(tid)})
        if data is None:
            return {}
        return _extract_subtitles(data)

    def _get_json(self, params: dict[str, str]) -> Any | None:
        url = f"{BASE_URL}?{urllib.parse.urlencode(params)}"
        cache_path = self._cache_path(url)

        try:
            req = urllib.request.Request(url, headers={"User-Agent": "bdav/0.1"})
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            cache_path.write_text(raw, encoding="utf-8")
            return parsed
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            if cache_path.exists():
                try:
                    return json.loads(cache_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    return None
            return None

    def _cache_path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"


def _extract_title(tid: int, data: Any) -> str | None:
    """Syobocal TitleMedium / Titles API レスポンスから番組タイトルを抽出する.

    実 API は ``{"Titles": {"<TID>": {"Title": "...", "TID": "...", ...}}}``
    という二段ネスト。これを再帰的に辿って ``<TID>`` キーの辞書配下の
    ``"Title"`` フィールドを取り出す。
    """
    tid_key = str(tid)

    if isinstance(data, str) and data.strip():
        return data.strip()

    if isinstance(data, dict):
        # 当階層に TID 文字列キーがあれば優先
        if tid_key in data:
            inner = data[tid_key]
            if isinstance(inner, str) and inner.strip():
                return inner.strip()
            if isinstance(inner, dict):
                for key in ("Title", "title", "TitleMedium"):
                    val = inner.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
        # 当階層に Title 等が直接あれば使う
        for key in ("Title", "title", "TitleMedium"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        # 子ノードを再帰 ("Titles" ラッパーを越えて辿る)
        for value in data.values():
            result = _extract_title(tid, value)
            if result is not None:
                return result

    if isinstance(data, list):
        for item in data:
            result = _extract_title(tid, item)
            if result is not None:
                return result
    return None


def _extract_subtitles(data: Any) -> dict[int, str]:
    out: dict[int, str] = {}

    if isinstance(data, dict):
        for key, value in data.items():
            ep_from_key = _extract_first_int(str(key))
            if ep_from_key is not None and isinstance(value, str):
                out[ep_from_key] = value.strip()
            elif ep_from_key is not None and isinstance(value, dict):
                subtitle = _pick_subtitle_text(value)
                if subtitle:
                    out[ep_from_key] = subtitle

    _walk_subtitles(data, out)
    return {k: v for k, v in out.items() if v}


def _walk_subtitles(node: Any, out: dict[int, str]) -> None:
    if isinstance(node, dict):
        # 形式A: 親辞書のキー自体が話数 (整数) で値がサブタイトル文字列。
        # Syobocal の SubTitles レスポンスは {"SubTitles": {"<TID>": {"<EpNo>": "<text>"}}}
        # という二段ネストで、最内側がまさにこの形。
        for key, value in node.items():
            ep_from_key = _extract_first_int(str(key))
            if ep_from_key is not None and isinstance(value, str) and value.strip():
                out.setdefault(ep_from_key, value.strip())
        # 形式B: エントリ辞書自体に No/SubTitle 等のキーがある(別 API でこの形)
        ep = _pick_episode_no(node)
        subtitle = _pick_subtitle_text(node)
        if ep is not None and subtitle:
            out.setdefault(ep, subtitle)
        # 再帰
        for value in node.values():
            _walk_subtitles(value, out)
    elif isinstance(node, list):
        for item in node:
            _walk_subtitles(item, out)


def _pick_episode_no(node: dict[str, Any]) -> int | None:
    candidates = [
        "No",
        "no",
        "EpNo",
        "ep_no",
        "episode",
        "episode_no",
        "Count",
        "STNo",
        "STCount",
    ]
    for key in candidates:
        if key in node:
            try:
                return int(str(node[key]).strip())
            except (TypeError, ValueError):
                parsed = _extract_first_int(str(node[key]))
                if parsed is not None:
                    return parsed
    return None


def _extract_first_int(text: str) -> int | None:
    m = re.search(r"\d+", text)
    if not m:
        return None
    try:
        return int(m.group(0))
    except (TypeError, ValueError):
        return None


def _pick_subtitle_text(node: dict[str, Any]) -> str | None:
    candidates = [
        "SubTitle",
        "subtitle",
        "STSubTitle",
        "Title",
        "title",
    ]
    for key in candidates:
        val = node.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


