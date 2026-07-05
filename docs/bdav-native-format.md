# BDAV メタデータ生成仕様 (native実装の根拠)

生成する CLIPINF(.clpi) / PLAYLIST(.rpls) / info.bdav の全フィールド仕様。

一次情報は **BD-RE Part3 "Audio Visual Application Format" (BDAV)** 規格
(BDA White Paper) である。本ドキュメントは、その規格に基づく各フィールドの
具体値・配置を、以下の手順で確定したものをまとめる:

1. BD-RE Part3 (BDAV) 規格の構造定義
2. 本ツールで生成・解析した BDAV ファイルの全バイトを構造として説明できることの確認
   (`tools/bdav_dump.py`)
3. 第三者ツール `chotBDAV.exe` を **ブラックボックスのテストオラクル**
   (同一入力に対する出力を比較する対象) とした互換性確認
   (`tools/gen_test_corpus.py`)。
   `chotBDAV.exe` は本リポジトリに**同梱せず**、検証を行う場合のみ利用者が各自で用意する。

規格が値を定めていない実装固有のフィールド（例: TS_recording_rate のデフォルト、
EP_map の `I_end_position_offset` 量子化境界）は、互換目的で経験的に定めた値であり、
生成済みファイルの出力から観測・導出できる（`tools/bdav_dump.py` で確認可能）。

時刻単位: 45kHz = PTS(90kHz)/2。SPN = source packet number (192byte単位)。

## 入力ストリーム規約

- 入力は 192byte source packet の M2TS (PT3等の188byte TSは PCR線形補間で
  ATS(27MHz)を生成して wrap する)
- ファイル長は 6144byte (32 source packets) 境界まで null packet
  (`ATS=直前+3`, `47 1F FF 1F` + 0xFF×184) を追記して揃える (chotBDAV互換)

## CLIPINF (M2TS0100)

| 位置 | 内容 |
|---|---|
| 0x00 | "M2TS0100" |
| 0x08/0x0C/0x10/0x14 | SequenceInfo/ProgramInfo/CPI/ClipMark の各開始アドレス |
| 0x28 | ClipInfo length=0xB0 |
| 0x2E | clip_stream_type=1, application_type=0 |
| 0x34 | TS_recording_rate = 0x386666 (chotBDAV固定値) |
| 0x38 | num_of_source_packets (パディング後) |
| 0xBC | TS_type_info_block: len=0x1E, validity=0x7C, 0, format_id=0, 0x04, **TSID(PAT)**, **service_id(PAT先頭program)**, "JPN", 0xFF×16 |

SequenceInfo (len=0x16, ATC×1, STC×1):

- PCR_PID: PMTのPCR_PID
- SPN_STC_start: **最初のPATパケットのSPN**
- presentation_start/end_time: **最初/最後のEP(Iピクチャ)のPTS** (45kHz)

ProgramInfo (program_sequence×1):

- SPN_program_sequence_start: PAT解釈後最初のPMTパケットのSPN
- stream毎のStreamCodingInfo:
  - 映像(0x02/0x1B): len=3, type, (video_format<<4|frame_rate), (aspect<<4)
    - sequence_header未検出時は 0xFF, 0xF0
  - 音声(0x0F=MPEG-2 AAC等): len=3, type, (audio_presentation_type<<4|sampling_frequency), 0x00
    - `audio_presentation_type`: 1=mono, 3=stereo, 6=multi-channel, 12=combo
    - `sampling_frequency`: 1=48kHz, 4=96kHz, 5=192kHz
    - **chotBDAVは音声を解析せず 0xFF(=不定/不定)を書くため、ステレオ放送が
      プレーヤーでマルチチャンネルと誤認される**。本実装は AAC ADTS の
      `channel_configuration`/`sampling_frequency_index` を解析して実値を書く
      (例: ステレオ48kHz = 0x31)。AAC以外(0x03/0x04/AC3 0x81等)や解析不能時は 0xFF。
    - 二カ国語/多言語: 実放送の多くは **主音声/副音声が別々の音声ES(2本)** として
      多重化される(各々ステレオ ch_config=2)。本実装はPMTの全ストリームを列挙して
      各々に属性を書くため、2本のステレオ音声として記録され、プレーヤー側で
      主/副を切り替えられる(検証済み: AT-X系 2本=各0x31, 5.1=0x61)。
    - 単一ESのAAC dual-mono(ch_config=0 + PCE 2×SCE)も検出するが、BD-RE Part3 に
      dual-mono 専用コードが無いため stereo(3) として記録する(防御的実装。実放送
      サンプルでは2本ES形式が観測され、単一ES dual-monoは未確認)。
  - その他(0x06/0x0D等): len=1, type のみ

CPI (CPI_type=1, EP_map):

- EP対象 = 映像PIDのIピクチャ先頭 (payload_unit_start から
  sequence_header(B3)/GOP(B8)/I picture を検出した video PES)
- EP_fine (4byte): `I_end_position_offset(4bit) | PTS45[18:8](11bit) | SPN[16:0](17bit)`
- EP_coarse (8byte): `ref_to_fine_id(18bit) | PTS45[31:18](14bit)` + SPN(32bit)
  - 挿入条件: 最初のEP、または pts_fine/spn_fine が前EPから**wrapした(≦前回)** とき
- I_end_position_offset = EP開始から次の映像PES開始までのSPN差を量子化:
  ≤682→1, ≤1364→2, ≤2046→3, ≤3069→4, ≤4774→5, ≤6820→6, else 7

ClipMark: length=0 のみ。

## PLAYLIST (PLST0100)

- AppInfoPlayList (len=0x5DE 固定):
  - +0x08 timezone=0x12(+9h)
  - +0x0A 録画開始日時 BCD (年4桁/月/日/時/分/秒)
  - +0x11 長さ BCD (OUT//45000 − IN//45000 を時分秒で)
  - +0x14 maker_ID=0, model=0
  - +0x18 channel_number (不明時 0xFFFF)
  - +0x1B チャンネル名 (len + ARIB 8単位符号, 最大20byte)
  - +0x30 番組名 (len + ARIB 8単位符号, 最大255byte)
  - +0x130 番組詳細 (u16 len + 本文)
- PlayList: PlayItem×1 (clip_id 5文字, "M2TS", connection_condition=1,
  IN/OUT = presentation_start/end)
- PlayList: STCシーケンス(=PCR不連続区間)毎に PlayItem を1つ。
  PlayItem は ref_STC_id を 0,1,2... と振り、IN/OUT は各STC区間の最初/最後のEP PTS。
- PlayListMark: 46byte/エントリ
  `type(1) 00 maker(2) item(2) timestamp(4) FFFF FFFF zeros(32)`
  - メタ情報由来(Sony maker=0x0108): type4 @IN, type1 @IN+10s,
    type4 @各STC区間内300s毎(チャプター)
  - PCR不連続由来: type5, maker=0x0000, ref_PlayItem_id=後続区間 (chotBDAV互換)
- PlayList→PlayListMark 間は4byte境界へ整列。Sonyメーカーマークがある場合は
  さらに+4byte (chotBDAV観測: 単一PlayItem時 mark_start=pl_end+4)。
- MakersPrivateData(256byte, +0x0CにSony maker 0x0108)は **Sonyメーカーマークがある時のみ**。
  16byte境界に配置。PCR不連続のtype5マーク単独や無マーク時は付与せず
  MakersPrivateData_start=0。
- ファイル全体は最後に4byte境界へゼロ整列。

ARIB 8単位符号エンコード (`arib_text.py`): 初期状態 G0=漢字(GL), G2=ひらがな(GR),
G1=英数, G3=カタカナ。ひらがな=GRそのまま、カタカナ=LS3R切替、ASCII=LS1、
その他JIS X0208=LS0で2byte。

## info.bdav (BDAV0100)

- 0x08: TableOfPlayLists開始(0x140)
- UIAppInfoBDAV: len=0x114, `00 00 01 00` + "0000" + 10×00 + FFFF + 0埋め
- TableOfPlayLists: u16 件数 + "XXXXX.rpls" ×n (昇順) + 4byte境界へパディング

## 検証状況 (tools/verify_chotbdav.py)

合成コーパス+実放送相当ストリームで
clpi/rpls/info.bdav が chotBDAV.exe とバイト完全一致:

- MPEG-2 + AAC / MP2 / AC-3
- 字幕(0x06)・データ(0x0D) ES付き (PT3相当のPMT構成)
- 短尺(3秒) / 長尺(660秒) / PCR不連続(STCシーケンス分割)

H.264(MPEG-4 AVC): オラクル側は合成 x264 ストリームに対し空の EP_map を
出力する(=シーク不可)ため、本実装の出力(NAL の SPS/IDR から規格準拠の
EP_map を生成)とは一致しない。PT3 が扱う日本の地上波(ISDB-T)・BS/CS HD
(ISDB-S)はすべて MPEG-2 のため実運用上の影響はない。

## chotBDAVからの変更点

- 録画日時: chotBDAVは実行時刻を書くが、本実装はメタ情報(またはfoltia形式
  ファイル名/mtime)から設定する
- マーク/番組名: chotBDAVはEIT/SDT由来 (EITが無いと生成しない) だが、
  本実装はメタ情報から常に生成できる
- info.bdav は毎回全体を再生成 (chotBDAVは追記)
