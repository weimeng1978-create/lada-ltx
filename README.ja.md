[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | **日本語** | [한국어](README.ko.md)

# Lada-LTX

モザイク / ピクセル化された領域のある動画を修復します。

<video src="demo/mosaic_restore.mp4" controls muted loop playsinline width="360"></video>

![Lada-LTX メインウィンドウ](screenshot/jp.png)

## 概要

Lada-LTX は、AI を活用した動画修復のためのデスクトップアプリケーション兼コマンドラインツールです。動画内のモザイク / ピクセル化された領域を自動的に検出し、修復モデルで復元します。その他の部分はそのまま維持されます。

Lada 0.11.3 のソースツリーをベースに LTX 修復機能を追加したもので、Windows x64 + NVIDIA GPU 向けのデスクトップ GUI（**Lada-LTX Studio**）を提供します。

## 主な機能

- **モザイクの自動検出と修復** — フレームごとにモザイク領域を検出し（RF-DETR 検出器）、その領域のみを修復します。
- **複数の修復モデル**
  - `basicvsrpp` — 高速でデフォルトのモデル。
  - `ltx` — 標準品質：より多くのディテール、処理は大幅に遅くなります（NVIDIA RTX 専用、推奨）。
  - `ltx-4step` — 良好な品質：ディテールがやや増加、`ltx` より約 1.5 倍遅い。
  - `ltx-8step` — 高品質：ディテールがさらに増加、`ltx` より約 2.5 倍遅い。
  - `ltx-undistilled` — 最高品質：わずかに向上、`ltx` より約 5 倍遅い。
- **デスクトップ GUI（Lada-LTX Studio）**
  - 動画やフォルダーのドラッグ＆ドロップ、バッチキュー。
  - いつでも一時停止可能 — 進捗は保存され、次回「再開」で続きから処理できます。
  - ジョブ完了時にキャッシュと一時ファイルを自動クリーンアップ。
  - 内蔵システムチェック（インストールパス、FFprobe、GPU、ランタイム、ドライバー、メモリ設定）。
  - 出力フォルダーの選択、出力ファイル名パターン、追加の CLI オプション入力。
  - 対応言語：English、简体中文、繁體中文、日本語、한국어。
- **コマンドラインとスクリプト** — `lada-ltx_run.py` と `ladaltx_studio.py cli` ですべてのオプションを利用できます。
- **動画機能** — VR180 サイドバイサイド対応、HLS ストリーミングモード、出力コーデック選択（H.264 / HEVC / AV1）、画質（CQ）、LUT、シャープ、シーンカットを考慮したトラッキング、デノイズ、二次修復、オプションの Topaz Video AI 連携、エクスポート後のアクション。

## 言語別スクリーンショット

| 言語 | スクリーンショット |
| --- | --- |
| English | `screenshot/en.png` |
| 简体中文 | `screenshot/zh-s.png` |
| 繁體中文 | `screenshot/zh-t.png` |
| 日本語 | `screenshot/jp.png` |
| 한국어 | `screenshot/kr.png` |

## ダウンロードとインストール

[Releases ページ](https://github.com/weimeng1978-create/lada-ltx/releases/latest) から最新の Windows x64 NVIDIA 版をダウンロードしてください。

パッケージは 11 個のファイルからなる分割アーカイブです。すべて同じフォルダーにダウンロードする必要があります：

```text
lada-ltx_winx64_nvidia_1.2.0.z01 … lada-ltx_winx64_nvidia_1.2.0.z10
lada-ltx_winx64_nvidia_1.2.0.zip
```

7-Zip（または分割アーカイブに対応したツール）で `lada-ltx_winx64_nvidia_1.2.0.zip` を展開すると、`.z01`〜`.z10` のパーツが自動的に結合されます。

### 動作環境

- Windows x64。
- NVIDIA GPU（ドライバーバージョン 610 以上。LTX モデルには RTX を推奨）。
- インストールパスは ASCII 文字のみ使用してください。
- 同梱のランタイム、モデル、出力動画を保存するのに十分な空きディスク容量。

## 使い方

### デスクトップ GUI

`LadaLTX.exe` を実行します：

1. **ファイル追加** / **フォルダー追加** で動画やフォルダーを追加するか、ウィンドウにドラッグ＆ドロップします。
2. **修復モデル**、保存先、出力ファイル名パターン（`{original}` は入力ファイル名。例：`{original}_restored.mp4`）を選択します。
3. 必要に応じて追加の Lada-LTX オプションを入力します。
4. **開始** を押します。ジョブはいつでも一時停止・再開でき、完了後はキャッシュが自動で削除されます。

### コマンドライン

```powershell
# GUI / CLI フロントエンド
python ladaltx_studio.py cli --input demo.mp4 --output out.mp4

# その他のフロントエンドコマンド
python ladaltx_studio.py cli check
python ladaltx_studio.py cli clean

# 直接起動（リリースツリー内の同梱ランタイムとモデルを使用）
runtime\python.exe lada-ltx_run.py --input demo.mp4 --restoration-model-name ltx --codec hevc
```

主なオプション（全一覧は `--help` を参照）：

```text
--input PATH                      入力動画、画像、またはフォルダー
--output PATH                     出力ファイルまたはフォルダー
--restoration-model-name NAME     basicvsrpp（デフォルト）、ltx、ltx-4step、ltx-8step、ltx-undistilled
--ltx-auto-split PERCENT          動画の高さの PERCENT% 以上のモザイクのみ LTX で修復し、それより小さいものは BasicVSR++ で修復
--codec NAME                      hevc（デフォルト）、h264、av1
--cq N                            画質：値が低いほど高画質・大容量
--vr-mode MODE                    auto（デフォルト）、off、sbs、sbs-fisheye
--stream                          HLS ストリーミングモード（ファイル出力なし）
--max-clip-size N                 一度に修復するフレーム数（デフォルト 90）
--compile-basicvsrpp              BasicVSR++ を GPU 向けに事前コンパイル（初回は 15〜60 分程度）
```

> 注：ソースリポジトリには同梱の Python ランタイム、モデルウェイト、コンパイル済みの `LadaLTX.exe` は含まれていません。これらはリリースパッケージで配布されます。

## リポジトリ構成

| パス | 説明 |
| --- | --- |
| `lada-ltx_run.py` | 同梱ランタイムとモデルで Lada-LTX を実行するランチャー |
| `ladaltx_studio.py` | デスクトップ GUI と CLI フロントエンド（`gui` / `cli`） |
| `ladaltx_worker.py` | ジョブとシステムチェックを処理するバックグラウンドワーカー |
| `ladaltx_i18n.py` | UI 翻訳（English、简体中文、繁體中文、日本語、한국어） |
| `lada_ltx/` | コア修復ライブラリ（検出、修復、LTX、パイプライン、メディアツール） |
| `scripts/` | ベンチマークと補助スクリプト |
| `assets/` | アプリアイコン、ロゴ、サードパーティライセンス文書 |
| `screenshot/` | 対応言語ごとの GUI スクリーンショット |
| `pyproject.toml` | Python プロジェクトのメタデータと依存バージョン固定 |

## ライセンス

ファイルに別段の記載がない限り、公開されたアプリケーションのソースコードは GNU Affero General Public License v3.0（`AGPL-3.0-only`）の下でライセンスされています。Lada に由来するコードとモデルには適用される AGPL-3.0 の表示が適用され、LTX 修復コードとモデルウェイトは LTX-2.x Community License の対象です。詳細はリリースパッケージに同梱のライセンスおよび通知ファイルを参照してください。
