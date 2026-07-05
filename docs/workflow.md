# ワークフロー: plan → build / author

`bdav` は 2 つのフローを提供します。
意図的に手動編集を挟みたい場合は **plan → build**、
自動化したい場合は **author** の一発実行を使います。

---

## 共通: プレビュー出力の見方

```
Resolved 3 item(s)  format=default
  00001: #1 はじまりの章          [syobocal]
  00002: #2 出会いの章            [syobocal]
  00003: #3 7581-3-20260419-...   [filename,review]
      ! subtitle not found in syobocal response
```

- `[syobocal]` — しょぼいカレンダー API でサブタイトル取得済み。
- `[filename]` — API 解決失敗、ファイル名フォールバック使用。
- `[manual]`   — `--input`+`--title` または手動編集で指定。
- `[...,review]` — 自動解決に確証が無い、または `episode_no` が
  ファイル名から抽出できなかった。確認したほうがよい項目。

---

## A. plan → build (推奨: 確定前に編集したい)

### 1) `bdav plan`
入力をスキャン → API 解決 → プラン JSON を書き出し + プレビュー表示。

```bash
bdav plan \
  --input-dir /recordings/7581 \
  --plan      /work/7581.plan.json \
  --subtitle-format default \
  --channel-name BS11 --channel-number 211
```

### 2) (必要なら) プラン JSON を編集
`review=true` の項目について `formatted_title` を手で書き換えます。
`source` も合わせて `"manual"` にしておくと履歴が分かりやすくなります。

### 3) `bdav build`
プラン JSON を読んで実 BDAV を書き出します。

```bash
bdav build \
  --plan   /work/7581.plan.json \
  --output /work/disc1
```

`review=true` が残っていれば確認プロンプトが出ます。
スキップしたい場合は `--yes` を付けます (CI 用)。

---

## B. author (一発実行)

`plan` と `build` を内部で連続実行します。`--dry-run` でプレビューのみ。

```bash
# 通常実行
bdav author --input-dir /recordings/7581 --output /work/disc1

# プレビューのみ
bdav author --input-dir /recordings/7581 --dry-run

# プラン JSON も書き残しておく
bdav author --input-dir /recordings/7581 --output /work/disc1 \
  --plan-out /work/7581.plan.json
```

---

## プラン JSON 形式 (version=1)

```json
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
      "input": "/recordings/7581/7581-1-20260405-0100-30-BS11-アニメA.ts",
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
      "review": false,
      "warnings": []
    }
  ]
}
```

`items[].channel_name` / `items[].channel_number` は **録画局がファイル毎に
違う場合** (混在録画) に使います。空文字 / null の項目はトップレベルの
`channel_name` / `channel_number` (ディスク全体既定) にフォールバックします。
CLI から指定する場合:

```bash
bdav plan --output /work/plan.json \
  --input /rec/atx.m2t  --title "..." --channel-name AT-X --channel-number 333 \
  --input /rec/bs11.m2t --title "..." --channel-name BS11 --channel-number 211
```

### フィールド

| フィールド | 意味 |
|---|---|
| `version` | プランフォーマットバージョン (現状 `1` のみ) |
| `subtitle_format` | サブタイトル整形 ID (`default` / `subtitle-only` / `title-episode-subtitle`) |
| `episode_pad` | 話数ゼロ埋め桁 (0=なし) |
| `channel_name` / `channel_number` | info.bdav に格納するチャンネル表示用情報 |
| `chapter_interval_sec` | 周期チャプター間隔秒 (0 で無効) |
| `write_marks` | PlayListMark を出力するか |
| `items[].input` | 入力ファイル絶対パス |
| `items[].clip_id` | STREAM/CLIPINF/PLAYLIST のファイル名に使う 5 桁ID |
| `items[].tid` / `episode_no` | foltia ファイル名から抽出された値 |
| `items[].program_title` | しょぼいカレンダー由来の番組タイトル |
| `items[].subtitle` | しょぼいカレンダー由来のサブタイトル本文 |
| `items[].formatted_title` | **これがビルド時に BDAV に書き込まれる最終値**。手で編集可。 |
| `items[].rec_time` | 録画開始時刻 ISO 8601 (空ならファイル mtime) |
| `items[].channel_name` | この録画固有の局名 (空ならトップレベル既定にフォールバック) |
| `items[].channel_number` | この録画固有の局番号 (null ならトップレベル既定にフォールバック) |
| `items[].chapters` | クリップ先頭からの秒数で指定する明示チャプター点 (float のリスト)。例: `[10.5, 123.4, 456.7]` |
| `items[].chapters_explicit` | true なら `chapters` の値を採用 (空リストなら「明示的にチャプター0個」)。false ならトップレベルの `chapter_interval_sec` で周期生成 |
| `items[].source` | `syobocal` (Syobocal 直接照会) / `foltia` (foltia API キャッシュ — Syobocal にその回が無いときの fallback) / `filename` (どちらもダメでファイル名フォールバック) / `manual` (`--title` 明示指定) |

### チャプター点の指定方法

`bdav plan` で生成した JSON の `items[].chapters` を直接編集する方法と、
CLI から指定する方法の 2 通りがあります。

```bash
# A) --chapters カンマ区切り、--input と位置対応
bdav author --output /work/disc1 \
  --input /rec/ep1.m2t --chapters "10,30,1:00.5,5:30" \
  --input /rec/ep2.m2t --chapters ""               # 空 = 明示 0 個

# B) --chapters-file (1行1チャプター: 秒数 or HH:MM:SS.mmm。# でコメント可)
bdav author --output /work/disc1 \
  --input /rec/ep1.m2t --chapters-file /work/ep1.cm.txt \
  --input /rec/ep2.m2t --chapters-file /work/ep2.cm.txt
```

時刻フォーマット:
- 単純秒数: `123.4`
- `MM:SS.mmm`: `2:03.400`
- `HH:MM:SS.mmm`: `0:02:03.400`

foltia ANIME LOCKER の CM カット結果を入れたい場合は、各録画ファイル
に対応する CM カット情報を上記いずれかの形式に変換して渡すか、
`bdav plan` で生成した JSON の `items[].chapters` に直接書き込んで
ください。`chapters_explicit: true` を併記すれば、空リスト `[]` で
「明示的にチャプター 0 個」も指定できます (BDAV 内には PlayItem 開始の
type=4 マーク 1 本のみ残る)。
| `items[].review` | 自動解決に確証が無い項目フラグ |

### 手動編集のヒント

- サブタイトルだけ直したい: `subtitle` と `formatted_title` の両方を編集
  (ビルド時に使われるのは `formatted_title`)。
- 話数表示を `#01` に揃えたい: トップレベルの `episode_pad` を `2` にして
  `bdav plan` をやり直すか、各 `formatted_title` を手で書き換える。
- 番組タイトルを変えたい: `program_title` を編集 →
  `subtitle_format` が `title-episode-subtitle` の場合のみ `formatted_title`
  にも反映されるので、必要なら `formatted_title` も編集。

---

## ビルド時の動作

`bdav build` (および `bdav author` のビルド段) は以下を実行します。

1. 各 `items[].input` を `STREAM/<clip_id>.m2ts` に配置
   (`.ts` / `.m2t` は 188→192 wrap、`.m2ts` はそのまま、`--copy-mode link` でハードリンク可)
2. 6144 byte 境界に整列 (必要分パディング追記)
3. M2TS を解析して `CLIPINF/<clip_id>.clpi` を生成 (PMT / EP_map / 音声構成 等)
4. `PLAYLIST/<clip_id>.rpls` を生成 (`formatted_title` をサブタイトルに格納)
5. 全 clip 分まとめて `info.bdav` を生成
6. `BACKUP/{CLIPINF,PLAYLIST,info.bdav}` をミラー (`--no-backup` で抑制)

実装の細部は [`bdav-native-format.md`](bdav-native-format.md) を参照。
