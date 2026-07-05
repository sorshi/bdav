# bdav — Linux BDAV authoring tool.

[English](README.md) | **日本語**

`bdav` は PT3 などで録画した MPEG2-TS (`.ts` / `.m2t` / `.m2ts`) を、家庭用 Blu-ray
レコーダー/プレーヤー互換の **BDAV ファイルツリー** (`CLIPINF/`, `PLAYLIST/`,
`info.bdav`, `STREAM/`) として書き出す Linux 向けのコマンドです。

- **wine 不要 / 第三者バイナリ不要**。
  公開規格 BD-RE Part3 (BDAV) のネイティブ実装。
- **しょぼいカレンダー** からサブタイトルを自動取得し、
  3 種類のフォーマットから整形を選択可能。
- **foltia ANIME LOCKER** 形式のファイル名 (`{TID}-{EpNo}-...`) を
  自動でパースして TID / 話数を取り出し可能。
- **ディレクトリ単位** でもファイル単位でも入力指定可能。
- **プレビュー → 確認 → ビルド** の 2 段階フローに対応 (CI/自動化用に一発実行も可)。
- **foltia ANIME LOCKER** 連携でCMカット情報を元に自動チャプター作成可能。

検証済みの放送形態と音声構成については
[`docs/bdav-native-format.md`](docs/bdav-native-format.md) を参照。

ライセンス: MIT (`LICENSE`)。第三者ツール・規格・商標の扱いは [`NOTICE.md`](NOTICE.md) を参照。

---

## クイックスタート

### インストール

依存ゼロ (Python 標準ライブラリのみ) なので、以下のどれでも動きます。
**`uv` 経由が一番手軽** です — Python 3.11+ が無くても uv が必要に応じて
自動でセットアップしてくれます。

#### A) uv (推奨)

```bash
# uv 未導入なら 1 回だけ
curl -LsSf https://astral.sh/uv/install.sh | sh

# bdav をグローバル CLI としてインストール
uv tool install --from git+https://github.com/sorshi/bdav bdav

bdav --version
```

`uv tool upgrade bdav` でアップグレード、`uv tool uninstall bdav` で削除。
システム Python を一切触りません。

#### B) pipx

```bash
# Debian/Ubuntu: sudo apt install pipx
# RHEL系:        sudo dnf install pipx  (or pip install --user pipx)
# macOS:         brew install pipx
pipx install git+https://github.com/sorshi/bdav

bdav --version
```

#### C) pip + venv (古典的)

```bash
git clone https://github.com/sorshi/bdav.git
cd bdav
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
bdav --version
```

#### foltia ANIME LOCKER 連携

`foltia-api-server` ディレクトリの中身の `api` ディレクトリを foltia ANIME LOCKER の `/home/foltia/php/` 下に置きます。
こちらの機能についてfoltia ANIME LOCKER 開発メーカーへの問い合わせは一切行わないでください。
foltia ANIME LOCKER がどうなっても自己責任と認識できる人のみ行ってください。

#### 動作確認済み OS バージョン (予想)

このプロジェクトは **glibc 2.17+** を要求する `uv` と
`python-build-standalone` ベースで動くので、対象は非常に広い範囲。
開発と動作確認はUbuntuServer 24.04 LTS(x64)とWindows11上のImgBurnで焼いて再生確認をPS3上で行っています。

| OS | 動作する最低バージョン | 備考 |
|---|---|---|
| **Debian** | 10 (buster, 2019) 以降 | glibc 2.28+。Debian 12 (bookworm) / 13 (trixie) 推奨 |
| **Ubuntu** | 18.04 LTS (bionic) 以降 | glibc 2.27+。22.04 / 24.04 LTS 推奨 |
| **RHEL / AlmaLinux / Rocky** | 8 以降 (実用)、7 でも uv 単体は動作 | RHEL 8: glibc 2.28、RHEL 9/10 推奨 |
| **macOS** | 12 Monterey (Intel) / 11 Big Sur (Apple Silicon) 以降 |  |
| **Windows** | WSL2 のみ動作確認想定 | ネイティブ Windows は未検証 |

(C) の pip + venv ルートを使う場合のみ **システムに Python 3.11+ が必要** で、
その場合は以下が要件:

- Debian: 12 (bookworm, Python 3.11) 以降 / 11 以前は backports または pyenv が必要
- Ubuntu: 24.04 LTS (Python 3.12) 推奨 / 22.04 は universe の `python3.11` を追加
- RHEL/AlmaLinux: 9 (Python 3.11 が AppStream) 以降 / 8 は `dnf module install python3.11`
- macOS: Homebrew の `python@3.11` 以降

### 【作成】一発でBDAVファイルツリーをビルド (foltia 形式の録画ディレクトリ)

```bash
bdav author \
  --input-dir /mnt/foltia/7749 \
  --output    /work/disc1 \
  --channel-name BS11 --channel-number 211
```

実行すると、入力ファイル毎に foltia ファイル名から TID/話数を抽出し、
しょぼいカレンダーから番組タイトル + サブタイトルを取得して整形した上で
プレビューを表示し、続けて BDAV ツリーを書き出します。

### 【作成】プレビューだけ確認したい

```bash
bdav author --input-dir /mnt/foltia/7749 --dry-run
```

### 【作成】プラン JSON を経由する (推奨: 編集して確定したいとき)

```bash
# 1) プラン JSON を生成 + プレビュー
bdav plan \
  --input-dir /mnt/foltia/7749 \
  --plan      /work/7749.plan.json

# 2) 必要なら /work/7749.plan.json の formatted_title を手で書き換える
#    (例: しょぼいカレンダーで未取得だった話数のサブタイトルを入れる)

# 3) ビルド
bdav build \
  --plan   /work/7749.plan.json \
  --output /work/disc1
```

プラン JSON の形式は [`docs/workflow.md`](docs/workflow.md) を参照。

---

## サブタイトル整形 (3 形式)

`--subtitle-format` で選択 (既定: `default`)。

| ID | 出力例 | 用途 |
|---|---|---|
| `default` | `#1 はじまりの章` | 話数 + サブタイトル (既定) |
| `subtitle-only` | `はじまりの章` | サブタイトル本文のみ |
| `title-episode-subtitle` | `アニメA #1 はじまりの章` | 番組タイトル含む |

```bash
bdav author --input-dir /mnt/foltia/7749 --output /work/disc1 \
  --subtitle-format title-episode-subtitle
```

`--episode-pad 2` を併用すると `#01` のようにゼロ埋めします (既定 0)。

詳細は [`docs/subtitle-formats.md`](docs/subtitle-formats.md)。

---

## 入力指定

### A. ディレクトリ / グロブ指定 (foltia 形式)
```bash
# ディレクトリ: 中の .ts/.m2ts/.m2t/.mts を全部
bdav author --input-dir /mnt/foltia/7749 --output /work/disc1

# グロブパターン: シェルに展開させないようクォートする
bdav author --input-dir '/mnt/foltia/7749-*.m2t' --output /work/disc1
```
`--input-dir` は **ディレクトリ / グロブパターン (`*` `?` `[` を自動検出) /
単一ファイルパス** のいずれも受け付けます。どの場合も foltia ファイル名から
TID / 話数を抽出し、**話数順** にソートして処理します (アルファベット順ではないので
`#1, #2, ... #10, #11` の順で並びます)。

### B. ファイル個別指定 (タイトル + 録画局を 1 ファイルごとに)
```bash
bdav author --output /work/disc1 \
  --input /rec/00001.m2ts --title "#1 はじまりの章" \
    --channel-name "AT-X" --channel-number 333 \
  --input /rec/00002.m2ts --title "#2 出会いの章" \
    --channel-name "BS11" --channel-number 211
```
`--title` / `--channel-name` / `--channel-number` は `--input` と **位置で対応**
します (i 番目の `--input` に i 番目の値)。

* `--title` を渡した場合はその文字列がそのまま `formatted_title` として
  使われ、しょぼいカレンダー API も `--subtitle-format` 整形もスキップされます
  (二重に `#N` が付かない)。
* `--channel-name` / `--channel-number` は **録画局ごとに違う番組を 1 枚に
  焼く**ときに有効。BDAV 規格上はプレイリスト単位 (`.rpls`) に局情報が
  入るので、家電 BD レコーダーで再生したときに番組ごとに正しい局名が表示されます。
* `--channel-name` (および `--channel-number`) を **1 個だけ**指定した場合は
  ディスク全体の既定値として扱われ、すべての項目に適用されます。
* **片方だけ指定すれば、もう片方は同梱のチャンネル定義ファイルから自動補完**
  されます (例: `--channel-name "AT-X"` → 番号 333 が自動で埋まる)。
* **両方とも省略しても、TS の SDT/PAT を自動解析** して service_id を読み取り、
  channels.toml から局名・番号を埋めてくれます (foltia 命名でないファイルでも
  局情報が入る)。`--no-ts-probe` で無効化可。`bdav probe FILE` で TS 内容を表示。
  地上波の地域差や追加局は `~/.config/bdav/channels.toml` で上書き可能。
  詳細は [`docs/channels.md`](docs/channels.md)。

### C. リストファイル (TSV / JSON)
```bash
bdav author --output /work/disc1 --list /work/titles.tsv
```
TSV 形式: `path<TAB>title<TAB>rec_time<TAB>ch_name<TAB>ch_num`
(2列目以降は省略可)。

---

## 入力ファイル形式

| 入力 | 扱い |
|---|---|
| `.m2ts` (192-byte TS) | そのまま STREAM/ に配置 (6144境界へ整列) |
| `.ts` / `.m2t` (188-byte TS) | PCR から到着時刻を補間して 192-byte に自動 wrap |

`ffmpeg` / `tsMuxeR` での再多重化はしません。
PSI / PID / `stream_type` をそのまま保持するので、放送時の音声構成
(ステレオ / サラウンド / 二カ国語) が正しく BDAV メタデータに反映されます。

---

## オプション一覧 (主なもの)

| オプション | 説明 |
|---|---|
| `--input-dir PATH` | ディレクトリ / グロブパターン (`'/path/7784*.m2t'`) / 単一ファイル (foltia 命名推奨) |
| `--input PATH` (複数) | ファイル個別入力 |
| `--title TITLE` (複数) | `--input` に対応するタイトル |
| `--list FILE` | TSV / JSON リスト |
| `--output DIR` | 出力 BDAV ディレクトリ |
| `--subtitle-format ID` | `default` / `subtitle-only` / `title-episode-subtitle` |
| `--episode-pad N` | 話数のゼロ埋め桁 (既定 0) |
| `--channel-name NAME` (繰り返し可) | 録画局名 (例: BS11)。`--input` と同数 → 個別ペア、1 個 → 全体既定。番号未指定なら map から自動補完 |
| `--channel-number N` (繰り返し可) | 録画局番号 (例: BS11=211, AT-X=333)。同上、名前未指定なら map から自動補完 |
| `--channel-map FILE` (繰り返し可) | 局名↔番号の TOML 上書きファイル ([`docs/channels.md`](docs/channels.md)) |
| `--no-ts-probe` | 入力 TS の SDT/PAT 自動解析を無効化 |
| `--chapter-interval SEC` | 周期チャプター間隔秒 (既定 300、0 で無効) |
| `--chapters CSV` (繰り返し可) | 明示チャプター点 (クリップ先頭からの秒数、カンマ区切り、`1:23.4` 形式も可)。`--input` と位置対応 |
| `--chapters-file FILE` (繰り返し可) | 同上をテキストファイルから読む (1行1点、`#` でコメント) |
| `--no-marks` | PlayListMark を生成しない |
| `--copy-mode {copy,move,link}` | STREAM 配置方法 (既定 copy)。`move` は入力ファイルを消費するため、原本を残す用途では `copy` または `link` を使用 |
| `--no-backup` | BACKUP/ ミラーを作らない |
| `--no-api` | しょぼいカレンダー API を呼ばない |
| `--api-cache-dir DIR` | API キャッシュディレクトリ |
| `--overwrite` | 既存出力を上書き |
| `--dry-run` (author) | プレビューのみで終了 |
| `--yes`, `-y` (build/author) | review=true があっても確認せず実行 |
| `--report PATH` | ビルドレポート JSON 出力 |
| `-q`, `--quiet` | エラー以外の出力を全部抑制 (`--yes` も自動有効)。シェルスクリプト用途 |
| `-v`, `--verbose` | デバッグ情報も表示 (ソースパス・パケット数など) |
| `--foltia-url URL` | foltia ホスト URL (例: `http://foltia.local`、`/api/v1/` が無ければ自動補完)。指定すると CM カット由来チャプターをファイル毎に取得 |
| `--foltia-user USER`, `--foltia-pass PASS` | Basic Auth 認証情報 (環境変数 `FOLTIA_USER` / `FOLTIA_PASS` でも可) |
| `--foltia-fields LIST` | foltia の値で **強制上書き** する項目: `chapters,subtitle,channel,all`。既定 (未指定) では foltia は **fallback** として、ローカルで解決できなかった項目 (未知地域の地上波局名等) だけを自動補完する |

すべてのオプションは `bdav <sub> --help` で確認できます。

### ディスク容量サマリ

`bdav plan` / `bdav author` の preview に、入力ファイル合計サイズと
適合する Blu-ray メディアの判定が表示されます:

```
Total disc usage estimate: 22.47 GB across 11 clip(s)
  [OK]  BD-R SL     Single layer (25 GB)        89.8% full (25.03 GB capacity)
  [OK]  BD-R DL     Dual   layer (50 GB)        44.9% full (50.05 GB capacity)
  [OK]  BD-R XL TL  Triple layer (100 GB)       22.4% full (100.10 GB capacity)
  [OK]  BD-R XL QL  Quad   layer (128 GB)       17.6% full (128.00 GB capacity)
  → Recommended media: BD-R SL
```

`.ts` / `.m2t` 入力は packet wrap 後 (`* 192/188`) のサイズで計算されます。
UDF ファイルシステムオーバーヘッド (~10 MB) と `BACKUP/` ミラー (~数十 KB)
は無視されますが、ストリームデータと比べると誤差範囲です。
合計が全メディアを超える場合はディスク分割の警告が出ます。

### ビルド進捗の表示

既定の出力レベルでは、`bdav build` (および `bdav author` のビルド段) で
クリップごとに進捗行が出力されます。各クリップの処理は数秒〜数分かかるので便利です:

```
Building 11 clip(s) -> /work/disc1/BDAV
  [ 1/11] 00001  7784-1-20260414-2300-333.m2t (1521 MB)... 12.3s  →  BS11 #1 まさかの上京 (1448s, 4827 EP)
  [ 2/11] 00002  7784-2-20260421-2300-333.m2t (1518 MB)... 12.1s  →  BS11 #2 ヘッジホッグ閉店 (1445s, 4820 EP)
  ...
BDAV written: /work/disc1/BDAV
```

`-q` でシェルスクリプト用に全抑制、`-v` で各クリップに追加のデバッグ行。

---

## 生成物

```
/work/disc1/BDAV/
├── STREAM/
│   ├── 00001.m2ts        # 入力を配置 (copy/link、または明示 move) し 6144 境界へ整列
│   └── 00002.m2ts
├── CLIPINF/
│   ├── 00001.clpi
│   └── 00002.clpi
├── PLAYLIST/
│   ├── 00001.rpls
│   └── 00002.rpls
├── info.bdav
└── BACKUP/
    ├── CLIPINF/...
    ├── PLAYLIST/...
    └── info.bdav
```

---

## ドキュメント

- [`docs/workflow.md`](docs/workflow.md) — plan → build フロー詳細とプラン JSON 形式
- [`docs/subtitle-formats.md`](docs/subtitle-formats.md) — 3 形式の挙動とフォールバック
- [`docs/foltia-integration.md`](docs/foltia-integration.md) — foltia 命名 + しょぼいカレンダー連携
- [`docs/channels.md`](docs/channels.md) — チャンネル定義ファイルの編集 / 地域差対応
- [`docs/bdav-native-format.md`](docs/bdav-native-format.md) — BDAV 出力仕様 (実装の根拠)

---

## 補助スクリプト / ツール

### `scripts/ts_to_m2ts_packetwrap.py`
188-byte TS を 192-byte M2TS に変換 (再多重化ではない安全な変換)。
通常は `bdav author` 側で自動 wrap されるので不要ですが、
事前変換しておきたい場合に使えます。

```bash
python3 scripts/ts_to_m2ts_packetwrap.py \
  --source-glob "/recordings/*.ts" --out-dir /work/m2ts
```

### `tools/bdav_dump.py`
出力 BDAV の `*.clpi` / `*.rpls` / `info.bdav` をフィールド単位でダンプ。
2 ファイル指定 + `--diff` で比較も可。

```bash
PYTHONPATH=src python3 tools/bdav_dump.py /work/disc1/BDAV/CLIPINF/00001.clpi
```

### `tools/compare_bdav_dirs.py`
2 つの BDAV ディレクトリ間の差分判定 (CLIPINF/PLAYLIST/info.bdav の byte/diff 集計)。

### `tools/gen_test_corpus.py`
ffmpeg で合成 M2TS テストコーパスを生成 (開発用)。

---

## トラブルシュート

- **`error: no inputs (use --input-dir / --input / --list)`** — 入力指定が無い。
- **しょぼいカレンダー API が応答しない** — `--no-api` でスキップ可。
  失敗時はファイル名フォールバックして `review=true` フラグが付くので、
  プラン JSON を手で編集 → `bdav build` で確定する。
- **`output not empty: ... (use --overwrite)`** — `--overwrite` を付ける。
- **生成 BDAV が実機で認識されない** — 入力 `.m2ts` が tsMuxeR / ffmpeg
  で再多重化されたものだと、`pmt_pid` / `pcr_pid` / `stream_type` が
  変化していることがあります。`scripts/ts_to_m2ts_packetwrap.py` で
  188→192 変換したファイルを使うのが確実です。

---

## 謝辞
- 開発にあたっては chotBDAV をはじめ多くのソフトウェアを参考にさせていただきました。お礼申し上げます。


## ライセンス / 第三者の権利
- 本プロジェクトは DCC-JPL Japan の宗子が開発しました。
- 本プロジェクトのソースコードは MIT License (`LICENSE`)。
- BD-RE Part3 (BDAV) の独立実装で、第三者バイナリ・コードを含まず実行時にも依存しません。
- 規格文書 / 商標 / 第三者ツールの扱いについては [`NOTICE.md`](NOTICE.md) を参照。
