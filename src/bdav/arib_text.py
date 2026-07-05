"""Unicode -> ARIB STD-B24 8単位符号 encoder for BDAV rpls strings.

rpls の番組名/局名等は放送波(EIT/SDT)と同じ ARIB STD-B24「8単位符号」で
格納される。本モジュールは ARIB STD-B24 標準に基づく独自実装。
初期状態 (標準の既定/受信機既定):

  G0=Kanji(2byte JIS X0208), G1=Alphanumeric, G2=Hiragana, G3=Katakana
  GL=G0, GR=G2

エンコード方針 (標準に沿った最小規則):
  - ひらがな: GR に G2 既定のためそのまま 1byte (JIS下位|0x80)
  - カタカナ: LS3R (1B 7C) で GR を G3 に切替後 1byte
  - ASCII:    LS1 (0E) で GL を G1(英数) に切替後 1byte
  - その他JIS X0208文字(漢字/全角/記号): LS0 (0F) で GL を G0(漢字) に
    戻して 2byte (JIS区点)
"""

from __future__ import annotations

LS0 = 0x0F
LS1 = 0x0E
LS2R = bytes((0x1B, 0x7D))
LS3R = bytes((0x1B, 0x7C))

_GL_KANJI = 0
_GL_ALPHA = 1
_GR_HIRA = 2
_GR_KATA = 3


def _jis_pair(ch: str) -> tuple[int, int] | None:
    """JIS X0208 row/cell bytes (0x21-0x7E) via EUC-JP."""
    try:
        b = ch.encode("euc_jp")
    except UnicodeEncodeError:
        return None
    if len(b) == 2 and b[0] >= 0xA1 and b[1] >= 0xA1:
        return b[0] - 0x80, b[1] - 0x80
    return None


def encode_arib(text: str, max_len: int = 255) -> bytes:
    out = bytearray()
    gl = _GL_KANJI
    gr = _GR_HIRA
    for ch in text:
        frag = bytearray()
        o = ord(ch)
        if ch == " ":
            frag.append(0x20)
        elif 0x21 <= o <= 0x7E:
            if gl != _GL_ALPHA:
                frag.append(LS1)
                gl = _GL_ALPHA
            frag.append(o)
        elif 0x3041 <= o <= 0x3096 or o in (0x309D, 0x309E):  # ひらがな
            pair = _jis_pair(ch)
            if pair is None:
                continue
            if gr != _GR_HIRA:
                frag += LS2R
                gr = _GR_HIRA
            frag.append(pair[1] | 0x80)
        elif 0x30A1 <= o <= 0x30F6 or o in (0x30FD, 0x30FE):  # カタカナ
            pair = _jis_pair(ch)
            if pair is None:
                continue
            if gr != _GR_KATA:
                frag += LS3R
                gr = _GR_KATA
            frag.append(pair[1] | 0x80)
        else:
            pair = _jis_pair(ch)
            if pair is None:
                pair = _jis_pair("？")
                assert pair is not None
            if gl != _GL_KANJI:
                frag.append(LS0)
                gl = _GL_KANJI
            frag += bytes(pair)
        if len(out) + len(frag) > max_len:
            break
        out += frag
    return bytes(out)


_HIRA_BASE = 0x3041  # ぁ = JIS 0x2421
_KATA_BASE = 0x30A1  # ァ = JIS 0x2521


def decode_arib(data: bytes) -> str:
    """Minimal ARIB 8単位符号 decoder (検証用)."""
    out: list[str] = []
    gl = _GL_KANJI
    gr = _GR_HIRA
    i = 0
    while i < len(data):
        b = data[i]
        if b == LS0:
            gl = _GL_KANJI
            i += 1
        elif b == LS1:
            gl = _GL_ALPHA
            i += 1
        elif b == 0x1B and i + 1 < len(data):
            if data[i + 1] == 0x7D:
                gr = _GR_HIRA
            elif data[i + 1] == 0x7C:
                gr = _GR_KATA
            i += 2
        elif b == 0x20:
            out.append(" ")
            i += 1
        elif b < 0x80:
            if gl == _GL_ALPHA:
                out.append(chr(b))
                i += 1
            else:
                if i + 1 < len(data):
                    euc = bytes((data[i] | 0x80, data[i + 1] | 0x80))
                    try:
                        out.append(euc.decode("euc_jp"))
                    except UnicodeDecodeError:
                        out.append("？")
                i += 2
        else:
            cell = b & 0x7F
            if gr == _GR_HIRA:
                euc = bytes((0xA4, b))
            else:
                euc = bytes((0xA5, b))
            try:
                out.append(euc.decode("euc_jp"))
            except UnicodeDecodeError:
                out.append("？")
            i += 1
    return "".join(out)
