"""サブタイトル整形.

3形式:
- ``default``                  : ``#1 サブタイトル``
- ``subtitle-only``            : ``サブタイトル``
- ``title-episode-subtitle``   : ``タイトル #1 サブタイトル``

``--episode-pad`` (既定 0) で話数の桁を制御:
    pad=0 -> ``#1`` / pad=2 -> ``#01`` / pad=3 -> ``#001``

サブタイトル未取得 (``subtitle`` が空) のときのフォールバック:
- ``default``                  : ``#1`` (サブタイトル省略)
- ``subtitle-only``            : ``fallback`` (ファイル名 stem 等を呼び出し側で渡す)
- ``title-episode-subtitle``   : ``タイトル #1`` (サブタイトル省略)

話数 (``episode_no``) も無いケースのフォールバック:
- ``default``                  : ``fallback`` (サブタイトル) / ``"untitled"``
- ``title-episode-subtitle``   : ``タイトル``

整形結果は BDAV (info.bdav の name フィールド / .rpls の Maker Private Data subtitle) に
そのまま格納されるため、ARIB STD-B24 でエンコード可能な文字列であること
(呼び出し側で ``arib_text.encode_arib`` に通す前提)。
"""

from __future__ import annotations

from typing import Literal

FormatId = Literal["default", "subtitle-only", "title-episode-subtitle"]

FORMAT_IDS: tuple[FormatId, ...] = (
    "default",
    "subtitle-only",
    "title-episode-subtitle",
)


def format_title(
    *,
    fmt: FormatId,
    program_title: str,
    episode_no: int | None,
    subtitle: str,
    fallback: str = "",
    episode_pad: int = 0,
) -> str:
    """サブタイトル整形のメインエントリ.

    Args:
        fmt: 整形フォーマット ID。
        program_title: 番組タイトル (例: "アニメA")。title-episode-subtitle 形式でのみ使用。
        episode_no: 話数 (1-based)。None の場合は ``#N`` を出力しない。
        subtitle: サブタイトル本文 (例: "はじまりの章")。
        fallback: subtitle / program_title が空のときに使う代替文字列
            (典型的にはファイル名 stem)。
        episode_pad: 話数のゼロ埋め桁数 (既定 0 = ゼロ埋めなし)。

    Returns:
        整形済みの文字列。空文字列にはならない (最終フォールバックとして "untitled")。
    """
    sub = subtitle.strip()
    title = program_title.strip()
    ep = _format_episode(episode_no, episode_pad)
    fb = fallback.strip()

    if fmt == "subtitle-only":
        if sub:
            return sub
        if fb:
            return fb
        if ep:
            return ep
        return title or "untitled"

    if fmt == "title-episode-subtitle":
        parts: list[str] = []
        if title:
            parts.append(title)
        if ep:
            parts.append(ep)
        if sub:
            parts.append(sub)
        if not parts and fb:
            return fb
        return " ".join(parts) if parts else "untitled"

    # default: "#N サブタイトル"
    if ep and sub:
        return f"{ep} {sub}"
    if ep:
        return ep
    if sub:
        return sub
    if fb:
        return fb
    return title or "untitled"


def _format_episode(episode_no: int | None, pad: int) -> str:
    if episode_no is None:
        return ""
    if pad <= 0:
        return f"#{episode_no}"
    return f"#{episode_no:0{pad}d}"
