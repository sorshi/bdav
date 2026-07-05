# foltia ANIME LOCKER 連携

`bdav` は foltia ANIME LOCKER 形式の録画ファイル名を自動でパースして
番組ID (TID) と話数を取り出します。
さらに **しょぼいカレンダー** に問い合わせて番組タイトルと
サブタイトルを取得し、整形してプラン JSON に書き込みます。

---

## foltia ファイル名フォーマット

`bdav` が認識する基本形:

```
{TID}-{EpNo}-{YYYYMMDD}-{HHMM}[{SS}]-...{.ts|.m2ts|.m2t|.mts}
```

例:

```
7581-1-20260405-0100-30-BS11-アニメA.ts
   │  │       │     │     │   └ 番組名 (foltia 側情報、参考)
   │  │       │     │     └ チャンネル名
   │  │       │     └ 録画時間 (分)
   │  │       └ 録画開始 HHMM
   │  └ 録画日 YYYYMMDD
   ├ 話数
   └ TID (しょぼいカレンダー番組ID)
```

`bdav` が読むのは `TID` と `EpNo` (1〜2 列目) と
日時 `YYYYMMDD-HHMM[SS]` (どこかに現れる) だけです。
それ以外の列はプレビュー表示や BDAV メタデータには使いません
(番組名はしょぼいカレンダー API から取り直します)。

---

## エッジケース

| ファイル名例 | 挙動 |
|---|---|
| `7581-1-20260405-0100-...m2t` | 通常: TID=7581, EpNo=1。Syobocal SubTitles API でサブタイトル解決 |
| `7581-null-20260405-...m2t` | EpNo を解釈できず `review=true`、サブタイトルはファイル名 stem |
| `6931--20240224-2400-...m2t` | EpNo 列が空 (`TID--` 形式)。**#7.5 など小数話数の特殊回 (総集編・特別編) で foltia が使う命名**。`--foltia-url` を指定していれば foltia API の `subtitle` (例: `#7.5 How to Get Stronger`) を自動取得し `review=false` で解決。指定なしならファイル名 stem |
| `notid-1-20260405-...m2t` | TID 列が数字でない、`review=true` |
| `random_name.m2t` | TID/EpNo 共に取れず、`review=true`、しょぼいカレンダーAPI は呼ばれない |

`review=true` の項目はプレビュー表示でフラグが付き、
`bdav build` で確認プロンプトが出ます (`--yes` でスキップ可)。

### 小数話数 (#7.5 等) の取り扱い

しょぼいカレンダーの `SubTitles` JSON API は **整数の Count キー** でしか subtitle を
引けず、`#7.5` のような特殊回は API には載りません (broadcast page の HTML には
載っているが API には反映されない)。

一方 **foltia ANIME LOCKER は録画時の broadcast 情報を直接 `foltia_subtitle.subtitle`
に保存** しているため、`#7.5 How to Get Stronger` のような小数話数 subtitle を
持っています。

bdav は `--foltia-url` 指定時、**`episode_no` が取れなかったケース (TID--)
に対しても foltia 側 subtitle を自動 fallback** として参照するので、小数話数
回でも自動でサブタイトルが入ります。`--foltia-url` 無しの場合は手動で
plan JSON の `items[].formatted_title` を編集してください。

---

## しょぼいカレンダー API

`bdav plan` (および `bdav author` のプラン段) は、
ファイル名から TID が取れた場合に以下を順に呼びます。

```
https://cal.syoboi.jp/json.php?Req=TitleMedium&TID=<TID>     # 番組タイトル
https://cal.syoboi.jp/json.php?Req=SubTitles&TID=<TID>       # サブタイトル一覧
```

レスポンスは `--api-cache-dir` (既定: `~/.cache/bdav/syobocal/`)
にキャッシュされ、ネットワーク障害時はキャッシュからフォールバックします。
全エピソードまとめて 1 回ずつしか呼ばないので、
同一 TID 内の何話あっても API 呼び出しは TID あたり 2 回です。

### オフライン / API 抑制

```bash
bdav plan --no-api --input-dir /recordings/7581 --plan /work/plan.json
```

`--no-api` を付けると API は一切呼ばず、すべての項目が
`source = filename`, `review = true` になります。
プラン JSON を手で編集して `bdav build` してください。

### API タイムアウト / ユーザエージェント

- タイムアウト: `--api-timeout-sec`(既定 10 秒)
- User-Agent: `bdav/<version>`
- 失敗時はキャッシュ → フォールバック → `review=true` の順に縮退します。

---

## ディレクトリ内に複数 TID が混在する場合

`bdav` は混在を許可しますが、生成される BDAV ツリーは 1 つに統合されます
(プレーヤー側で別番組のプレイリストが並ぶ形)。
意図しない混在を検出したい場合は、事前に `ls -1` で TID プレフィクスを
確認するか、別ディレクトリに分けてから `bdav` に渡してください。

---

## foltia 以外のファイル名で使うには

ファイル名から TID / 話数を抽出できない (= foltia 命名でない) 場合は、
個別指定が便利です。

```bash
bdav author --output /work/disc1 \
  --input /rec/A.m2ts --title "#1 はじまりの章" \
  --input /rec/B.m2ts --title "#2 出会いの章"
```

あるいは TSV リスト:

```tsv
# path<TAB>title<TAB>rec_time<TAB>ch_name<TAB>ch_num
/rec/A.m2ts	#1 はじまりの章	2026-04-05T01:00:00	BS11	211
/rec/B.m2ts	#2 出会いの章	2026-04-12T01:00:00	BS11	211
```

```bash
bdav author --output /work/disc1 --list /work/titles.tsv
```
