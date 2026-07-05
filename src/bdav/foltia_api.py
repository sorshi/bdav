"""foltia ANIME LOCKER HTTP API v1 クライアント.

サーバ実装は `foltia-api-server/` を参照。エンドポイント:

- ``GET {base}recordings.php?filename={basename}``  → 録画メタ + cminfo + chapters_sec
- ``GET {base}cminfo.php?pid={pid}``                → cminfo + chapters_sec のみ
- ``GET {base}health.php``                          → ヘルスチェック

Basic Auth サポート。URL ベースは ``http://foltia.local/foltia/php/api/v1/``
のような末尾 ``/`` 付きを想定 (無くても自動追加)。
"""

from __future__ import annotations

import base64
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any


@dataclass
class FoltiaStation:
    stationid: int = 0
    name: str = ""
    remote_no: int | None = None
    band: int | None = None
    band_name: str = ""
    network_id: int | None = None
    callsign: str = ""
    cm_expected: bool | None = None

    @classmethod
    def from_dict(cls, d: dict | None) -> "FoltiaStation":
        if not d:
            return cls()
        return cls(
            stationid=int(d.get("stationid") or 0),
            name=str(d.get("name") or ""),
            remote_no=_int_or_none(d.get("remote_no")),
            band=_int_or_none(d.get("band")),
            band_name=str(d.get("band_name") or ""),
            network_id=_int_or_none(d.get("network_id")),
            callsign=str(d.get("callsign") or ""),
            cm_expected=d.get("cm_expected") if isinstance(d.get("cm_expected"), bool) else None,
        )


@dataclass
class FoltiaRecording:
    pid: int = 0
    filename: str = ""
    tid: int = 0
    countno: int = 0
    subtitle: str = ""
    startdatetime: str = ""
    enddatetime: str = ""
    lengthmin: int = 0
    syobocal_rev: int | None = None
    station: FoltiaStation = field(default_factory=FoltiaStation)
    cminfo: list[dict] = field(default_factory=list)
    chapters_sec: list[float] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> "FoltiaRecording":
        return cls(
            pid=int(d.get("pid") or 0),
            filename=str(d.get("filename") or ""),
            tid=int(d.get("tid") or 0),
            countno=int(d.get("countno") or 0),
            subtitle=str(d.get("subtitle") or ""),
            startdatetime=str(d.get("startdatetime") or ""),
            enddatetime=str(d.get("enddatetime") or ""),
            lengthmin=int(d.get("lengthmin") or 0),
            syobocal_rev=_int_or_none(d.get("syobocal_rev")),
            station=FoltiaStation.from_dict(d.get("station")),
            cminfo=[dict(c) for c in d.get("cminfo", []) if isinstance(c, dict)],
            chapters_sec=[float(s) for s in d.get("chapters_sec", []) if _is_number(s)],
        )


class FoltiaApiError(Exception):
    pass


class FoltiaNotFound(FoltiaApiError):
    pass


class FoltiaClient:
    def __init__(
        self,
        base_url: str,
        *,
        username: str | None = None,
        password: str | None = None,
        timeout_sec: float = 10.0,
    ) -> None:
        self.base_url = _normalize_base_url(base_url)
        self.username = username
        self.password = password
        self.timeout_sec = timeout_sec

    def health(self) -> dict:
        return self._get_json("health.php")

    def get_recording(self, filename: str) -> FoltiaRecording | None:
        """basename で録画を引く. 404 なら None、その他エラーは例外."""
        params = urllib.parse.urlencode({"filename": filename})
        try:
            data = self._get_json(f"recordings.php?{params}")
        except FoltiaNotFound:
            return None
        return FoltiaRecording.from_dict(data)

    def get_cminfo(self, pid: int) -> dict | None:
        params = urllib.parse.urlencode({"pid": str(pid)})
        try:
            return self._get_json(f"cminfo.php?{params}")
        except FoltiaNotFound:
            return None

    # ---------- private ----------

    def _get_json(self, path: str) -> dict:
        url = self.base_url + path
        req = urllib.request.Request(url, headers={"User-Agent": "bdav/0.1"})
        if self.username is not None:
            token = base64.b64encode(
                f"{self.username}:{self.password or ''}".encode("utf-8")
            ).decode("ascii")
            req.add_header("Authorization", f"Basic {token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise FoltiaNotFound(f"not found: {url}") from None
            raise FoltiaApiError(f"HTTP {e.code}: {url}") from None
        except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
            raise FoltiaApiError(f"connection error to {url}: {e}") from None
        try:
            return json.loads(raw)
        except json.JSONDecodeError as e:
            raise FoltiaApiError(f"invalid JSON from {url}: {e}") from None


def _normalize_base_url(url: str) -> str:
    """``--foltia-url`` の値を正規化.

    - パスに ``/api/v1`` を既に含む → そのまま (末尾 ``/`` だけ補完)
    - そうでない (ホストだけ等)        → 末尾に ``/api/v1/`` を追加

    例:
        http://foltia.local                  -> http://foltia.local/api/v1/
        http://foltia.local/                 -> http://foltia.local/api/v1/
        http://foltia.local/api/v1           -> http://foltia.local/api/v1/
        http://foltia.local/api/v1/          -> http://foltia.local/api/v1/
        http://foltia.local/foltia/php/      -> http://foltia.local/foltia/php/api/v1/
        http://foltia.local/foltia/php/api/v1/ -> http://foltia.local/foltia/php/api/v1/
    """
    if "://" not in url:
        url = "http://" + url
    if "/api/v1" not in url:
        if not url.endswith("/"):
            url += "/"
        url += "api/v1/"
    elif not url.endswith("/"):
        url += "/"
    return url


def _int_or_none(v: Any) -> int | None:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _is_number(v: Any) -> bool:
    if isinstance(v, (int, float)):
        return True
    if isinstance(v, str):
        try:
            float(v)
            return True
        except ValueError:
            return False
    return False
