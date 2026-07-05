# チャンネル定義ファイル

`bdav` は **局名 ↔ 局番号** の対応を TOML ファイルで管理します。

## ロード順 (後勝ち)

1. **同梱デフォルト**: `src/bdav/data/channels.toml`
   主要 BS / 110度CS (AT-X) / 関東地上波を収録。`pip install` / `uv tool install`
   時にパッケージと一緒に配布されます。
2. **ユーザ全体上書き**: `~/.config/bdav/channels.toml`
   関東以外の地上波などはここで追加してください。
3. **案件ごと上書き**: `bdav plan|build|author --channel-map FILE.toml` (繰り返し可)

後で読まれたエントリが先のエントリを上書きします。

## ファイル形式

TOML の **`[[channel]]` 配列形式** で 1 局 1 ブロック:

```toml
[[channel]]
number   = 211           # ARIB 受信機リモコン番号 (3桁), 必須
name     = "BS11"        # 局名, 必須
category = "BS"          # 任意: BS / CS / terrestrial / 等
region   = "kanto"       # 任意: 地上波の地域識別
note     = "..."         # 任意: 自由記述
aliases  = ["BS-11", "BS11デジタル"]  # 任意: 別名 (名前→番号の lookup で同一視)
```

`name` は **NFKC 正規化 + 大文字化 + 長音記号統一** されて比較されるので、
表記揺れ (`AT-X` / `at-x` / `ＡＴ−Ｘ`) は同一視されます。

## CLI 統合: 双方向自動補完

`bdav plan` / `bdav author` のプラン段で、`--channel-name` または
`--channel-number` の **片方しか指定されていない項目** はマップで補完されます。
両方指定された場合はユーザ値がそのまま使われます (マップは参照しない)。

```bash
# 番号は省略 (マップから 333 を自動補完)
bdav author --output /work/disc1 \
  --input file1.m2t --channel-name "AT-X" --title "#1 ..." \
  --input file2.m2t --channel-name "BS11" --title "#2 ..."

# 局名を省略 (マップから "AT-X" を自動補完)
bdav author --output /work/disc1 \
  --input file1.m2t --channel-number 333 --title "#1 ..."
```

ルックアップに失敗した場合は警告なしで素通り (空文字 / None のまま) します。
家電 BD レコーダ側で局名表示が出ない、というだけで他に副作用はありません。

## TS から service_id を読み取って自動補完

`--channel-name` も `--channel-number` も指定されていない項目については、
**入力 TS の SDT/PAT を自動解析**して service_id を読み取り、
channels.toml の `service_id` フィールドで逆引きします。
foltia 命名でない `.m2ts` を放り込むだけで局情報が埋まります。

```bash
# foltia 命名でないファイルでも、TS の SDT から service_id を読んで自動補完
bdav author --output /work/disc1 \
  --input /any/file.m2ts --title "番組X"
# Resolved 1 item(s)  format=default
#   00001: 番組X  [manual]  ch=BS11(211) (from TS)
```

### ARIB の識別子と triplet マッチ

ARIB STD-B10 の **放送リソースの全国一意識別子は
`(network_id, transport_stream_id, service_id)` の三つ組 (triplet)** です。
`service_id` (SID) 単独は全国一意ではありません — NHK は地域横断で同じ
SID 割り当てパターン (NHK総合HD=1024, NHK Eテレ=1032 等) を使うため、
電波が届かない別地域の局と SID が衝突します。これは ARIB の意図的な設計
(電波到達範囲が分かれているので地域ごとに同 SID を再利用しても受信機側で
混同しない) です。

`bdav` のチャンネル逆引きは、次の優先順位でフォールバックします:

| 強度 | 条件 |
|---|---|
| `triplet`    | `(ONID, TSID, SID)` 完全一致 — **全国一意** |
| `onid+sid`   | `(ONID, SID)` 一致 — BS や CS 内で十分一意 |
| `sid`        | `SID` 単独一致 (該当が 1 件しかない場合) |
| `ambiguous`  | SID が複数件ヒットして決定できない → **解決保留** (誤判定防止) |

### TOML フィールド

```toml
[[channel]]
number             = 11             # リモコン表示番号 (BDAV.rpls に書き込まれる)
name               = "NHK総合・東京"
service_id         = 1024           # ARIB SDT/PAT の service_id
network_id         = 32736          # ONID (0x7FE0) — 地域別の地上波で必要
transport_stream_id = 32737         # TSID (0x7FE1) — 同 SID 衝突を triplet で解く
```

| フィールド | 必須? | 説明 |
|---|---|---|
| `number` | **必須** | リモコン表示の 3 桁番号。BDAV `.rpls` に記録される値 |
| `name` | **必須** | 局名 |
| `service_id` | 任意 | ARIB の SID。省略時は `number` と同値とみなす (BS/CS は両者一致) |
| `network_id` | 任意 | ONID。BS=4, 110度CS=7 (環境で 6), 地上波=0x7E80〜0x7FE5 |
| `transport_stream_id` | 任意 | TSID。NHK等で SID が地域横断衝突する場合に必須 |
| `category` / `region` / `note` / `aliases` | 任意 | メタ情報 / 検索別名 |

### 既知の ONID 値

| 放送形態 | ONID |
|---|---|
| BS デジタル | 4 |
| 110度CS (e1) | 7 (環境により 6 のこともあり) |
| スカパー!プレミアム (124/128度CS) | 1 / 3 |
| 地上デジタル | 0x7E80〜0x7FE5 (放送系列+地域ごと、`bdav probe` で確認) |

### 自分の環境の ONID / TSID / SID を調べる

`bdav probe FILE` で TS の SDT/PAT 内容を表示できます:

```bash
bdav probe /recordings/nhk-sample.m2ts
# file                              ONID    TSID     SID  resolved   strength  service_name(raw hex)
#   nhk-sample.m2ts                32736   32737    1024  —          ambiguous ...
```

`strength=ambiguous` の場合は、SID は同梱マップ内のどれかと衝突しているけど
ONID/TSID 情報なしでは決定できない、という状態です。
出力された ONID/TSID/SID をそのまま `~/.config/bdav/channels.toml` に転記してください:

```toml
[[channel]]
number              = 11
name                = "NHK総合・東京"
service_id          = 1024
network_id          = 32736          # ONID — bdav probe の出力をそのまま
transport_stream_id = 32737          # TSID — 同上
```

以降同じ TS を `bdav plan` に渡すと `strength=triplet` で確実に補完されます。

### 無効化

`--no-ts-probe` で TS 解析をスキップできます (CLI/list で明示指定したものだけ使う)。
TS が壊れていたり、確実にユーザー指定だけを使いたい場合に。

## 地上波の地域差について

地上波の 3 桁リモコン番号は **地域ごとに違います**。
たとえば「041」は関東なら日テレ、関西ならよみうりテレビ、中部なら中京テレビ。
同梱デフォルトには関東のみ収録しているので、それ以外の地域は
**必ずユーザ上書きをしてください**。

例 (関西): `~/.config/bdav/channels.toml`

```toml
[[channel]]
number = 41
name   = "よみうりテレビ"
category = "terrestrial"
region   = "kansai"

[[channel]]
number = 51
name   = "朝日放送"
category = "terrestrial"
region   = "kansai"

[[channel]]
number = 61
name   = "MBS毎日放送"
category = "terrestrial"
region   = "kansai"

[[channel]]
number = 81
name   = "関西テレビ"
category = "terrestrial"
region   = "kansai"

[[channel]]
number = 71
name   = "テレビ大阪"
category = "terrestrial"
region   = "kansai"

[[channel]]
number = 91
name   = "サンテレビ"
category = "terrestrial"
region   = "kansai"
```

## 番号の重複

`number` をキーにした逆引き (number → name) では **最後に読まれたエントリが勝ち**ます。
これは「同梱の関東デフォルトをユーザ設定の関西で上書きする」用途で機能します。

名前→番号は `name` (正規化後) と `aliases` のすべてが lookup キーになります。
別表記を許容したい場合は `aliases` を使ってください。

## デフォルト同梱されている局 (関東圏のみ)

### BS デジタル
NHK BS / NHK BSP4K / BS日テレ / BS朝日 / BS-TBS / BSテレ東 / BSフジ /
WOWOWプライム / WOWOWライブ / WOWOWシネマ / スターチャンネル /
BS11 / BS12 / BS松竹東急 / BSよしもと / BSアニマックス

### 110度CS
AT-X (333)

### 地上波 (関東)
NHK総合・東京 / NHKEテレ・東京 / 日テレ / テレビ朝日 / TBS /
テレビ東京 / フジテレビ / TOKYO MX
