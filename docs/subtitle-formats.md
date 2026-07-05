# サブタイトル整形

`bdav` は `--subtitle-format` で次の 3 形式を選択できます。
整形結果は BDAV (`info.bdav` / `*.rpls`) にそのまま格納されます
(ARIB STD-B24 エンコードはビルド側で自動)。

| ID | 出力例 | 使い分け |
|---|---|---|
| `default` | `#1 はじまりの章` | 既定。話数 + サブタイトル。短く読みやすい。 |
| `subtitle-only` | `はじまりの章` | サブタイトル本文のみ。話数は別管理する場合。 |
| `title-episode-subtitle` | `アニメA #1 はじまりの章` | プレーヤー側で番組名表示が弱い場合に有効。 |

ゼロ埋め `--episode-pad N`:

```
pad=0 (既定) -> #1
pad=2        -> #01
pad=3        -> #001
```

---

## 入力に対する出力対応表

| `program_title` | `episode_no` | `subtitle` | `default` | `subtitle-only` | `title-episode-subtitle` |
|---|---|---|---|---|---|
| アニメA | 1 | はじまりの章 | `#1 はじまりの章` | `はじまりの章` | `アニメA #1 はじまりの章` |
| アニメA | 1 | (空) | `#1` | *fallback or `#1` or アニメA* | `アニメA #1` |
| アニメA | None | はじまりの章 | `はじまりの章` | `はじまりの章` | `アニメA はじまりの章` |
| (空) | 1 | はじまりの章 | `#1 はじまりの章` | `はじまりの章` | `#1 はじまりの章` |
| (空) | None | (空) | *fallback or "untitled"* | *fallback or "untitled"* | *fallback or "untitled"* |

`fallback` は通常「入力ファイルの stem」が渡されます。
最終的にすべて空の場合は文字列 `"untitled"` を返します。

---

## API 解決失敗時の挙動

`bdav plan` (または `bdav author`) は次の優先順位でサブタイトルを決定します。

1. `--input` + `--title` 引数指定 → `subtitle = <指定値>`, `source = manual`
2. しょぼいカレンダー API ヒット → `subtitle = <API値>`, `source = syobocal`
3. ファイル名フォールバック → `subtitle = ""`, `source = filename`, `review = true`
   - `formatted_title` はその時点で `fmt + episode_no + fallback (stem)` から組み立てられます。

`--no-api` でしょぼいカレンダー API を呼ばずに直接 3) に飛ぶことも可能です。

`review = true` の項目はプラン JSON にフラグが残り、
`bdav build` 実行時に `--yes` 未指定なら確認プロンプトが出ます。
プラン JSON の `formatted_title` を手で書き換えてから再度 build すれば、
書き換えた値がそのまま BDAV に書き込まれます。

---

## 文字コードに関する注意

整形済み文字列は BDAV に書き込まれる際に **ARIB STD-B24** に
エンコードされます (`src/bdav/arib_text.py`)。
JIS X 0213 第3/第4水準など ARIB B24 で表現できない文字は
近似置換 / 削除される可能性があります。
プレーヤー実機の表示を確認することをおすすめします。
