# NOTICE / 第三者の権利に関する表示

本プロジェクトのソースコードは MIT License (`LICENSE`) で配布されます。
本ファイルは、本プロジェクトが依拠する規格・商標・第三者ツールとの関係を明示します。

## 1. 実装している規格

本ソフトウェアは、Blu-ray Disc Association (BDA) が策定・公開する
**BD-RE Part3 "Audio Visual Application Format" (BDAV)** で定義される
ファイルフォーマット（`CLIPINF/*.clpi`, `PLAYLIST/*.rpls`, `info.bdav`,
`STREAM/*.m2ts`）の独立実装です。

ファイルフォーマットそのもの（フィールド配置・識別子・ビット構造などの
機能的事実）は著作権の保護対象ではなく、本実装は公開規格に基づく独自の
コードです。文字符号化は **ARIB STD-B24（8単位符号）** 標準に基づいて
独自に実装しています。

## 2. 商標

"Blu-ray"、"Blu-ray Disc"、"BDAV"、"BDMV" 等は Blu-ray Disc Association
の商標です。本プロジェクトは BDA その他の権利者とは無関係であり、いかなる
提携・承認も受けていません。

## 3. 無保証

本ソフトウェアは無保証で提供されます（`LICENSE` 参照）。生成された BDAV の
再生互換性や、本ソフトウェアの利用により生じたいかなる損害についても、
作者は責任を負いません。
