[English](README.md) | [简体中文](README.zh-CN.md) | **繁體中文** | [日本語](README.ja.md) | [한국어](README.ko.md)

# Lada-LTX

修復帶有馬賽克 / 打碼區域的影片。

<video src="demo/mosaic_restore.mp4" controls muted loop playsinline width="360"></video>

![Lada-LTX 主視窗](screenshot/zh-t.png)

## 概述

Lada-LTX 是一款以 AI 為基礎的影片修復桌面應用程式與命令列工具。它會自動偵測影片中的馬賽克 / 打碼區域，並使用修復模型加以還原，畫面其他部分則維持不變。

本專案以 Lada 0.11.3 原始碼樹為基礎並加入 LTX 修復功能，針對 Windows x64 + NVIDIA GPU 提供桌面圖形介面（**Lada-LTX Studio**）。

## 功能特色

- **自動馬賽克偵測與修復** —— 逐格偵測馬賽克區域（RF-DETR 偵測器），僅修復這些區域。
- **多種修復模型**
  - `basicvsrpp` —— 速度快，預設模型。
  - `ltx` —— 標準品質：細節更多，但慢很多（僅支援 NVIDIA RTX，推薦）。
  - `ltx-4step` —— 良好品質：細節稍多，比 `ltx` 慢約 1.5 倍。
  - `ltx-8step` —— 高品質：細節更多，比 `ltx` 慢約 2.5 倍。
  - `ltx-undistilled` —— 頂級品質：略好一些，比 `ltx` 慢約 5 倍。
- **桌面圖形介面（Lada-LTX Studio）**
  - 拖放影片或資料夾，批次佇列處理。
  - 隨時暫停——自動儲存進度，下次按繼續即可接續。
  - 任務完成後自動清理快取與暫存檔案。
  - 內建系統檢查（安裝路徑、FFprobe、GPU、執行階段、驅動程式、記憶體策略）。
  - 可選擇輸出資料夾、輸出檔名格式，並可填寫額外的命令列選項。
  - 介面支援 English、简体中文、繁體中文、日本語、한국어。
- **命令列與指令碼** —— 透過 `lada-ltx_run.py` 與 `ladaltx_studio.py cli` 使用完整選項。
- **影片功能** —— VR180 左右並排影片支援、HLS 串流模式、輸出編碼選擇（H.264 / HEVC / AV1）、畫質（CQ）、LUT、銳化、場景切換感知追蹤、降噪、二次修復、可選的 Topaz Video AI 整合以及匯出後動作。

## 各語言介面截圖

| 語言 | 截圖 |
| --- | --- |
| English | `screenshot/en.png` |
| 简体中文 | `screenshot/zh-s.png` |
| 繁體中文 | `screenshot/zh-t.png` |
| 日本語 | `screenshot/jp.png` |
| 한국어 | `screenshot/kr.png` |

## 下載與安裝

請從 [Releases 頁面](https://github.com/weimeng1978-create/lada-ltx/releases/latest) 下載最新的 Windows x64 NVIDIA 版本。

安裝包是由 11 個檔案組成的分卷壓縮檔，必須全部下載到同一個資料夾中：

```text
lada-ltx_winx64_nvidia_1.2.0.z01 … lada-ltx_winx64_nvidia_1.2.0.z10
lada-ltx_winx64_nvidia_1.2.0.zip
```

使用 7-Zip（或其他支援分卷壓縮的工具）解壓縮 `lada-ltx_winx64_nvidia_1.2.0.zip`，它會自動合併 `.z01`–`.z10` 分卷。

### 系統需求

- Windows x64。
- NVIDIA 顯示卡，驅動程式版本 610 或更新（使用 LTX 模型建議 RTX 顯示卡）。
- 安裝路徑只能包含 ASCII 字元。
- 需要足夠的可用磁碟空間以容納內建的執行階段、模型與輸出影片。

## 使用方法

### 桌面圖形介面

執行 `LadaLTX.exe`：

1. 透過 **新增檔案** / **新增資料夾** 加入影片或資料夾，也可以直接拖放到視窗中。
2. 選擇 **修復模型**、儲存位置與輸出檔名格式（`{original}` 代表輸入檔名，例如 `{original}_restored.mp4`）。
3. 可選填額外的 Lada-LTX 選項。
4. 按下 **開始**。任務可隨時暫停與繼續；完成後會自動清理快取。

### 命令列

```powershell
# 圖形介面 / 命令列前端
python ladaltx_studio.py cli --input demo.mp4 --output out.mp4

# 其他前端命令
python ladaltx_studio.py cli check
python ladaltx_studio.py cli clean

# 直接啟動（在發行包目錄中使用內建的執行階段與模型）
runtime\python.exe lada-ltx_run.py --input demo.mp4 --restoration-model-name ltx --codec hevc
```

常用選項（完整清單請查看 `--help`）：

```text
--input PATH                      輸入影片、圖片或資料夾
--output PATH                     輸出檔案或資料夾
--restoration-model-name NAME     basicvsrpp（預設）、ltx、ltx-4step、ltx-8step、ltx-undistilled
--ltx-auto-split PERCENT          僅用 LTX 修復高度至少為影片 PERCENT% 的馬賽克，較小的用 BasicVSR++
--codec NAME                      hevc（預設）、h264、av1
--cq N                            畫質：數值越低畫質越好、檔案越大
--vr-mode MODE                    auto（預設）、off、sbs、sbs-fisheye
--stream                          HLS 串流模式（不輸出檔案）
--max-clip-size N                 一次修復的影格數（預設 90）
--compile-basicvsrpp              為你的 GPU 預先編譯 BasicVSR++（首次約需 15–60 分鐘）
```

> 注意：原始碼儲存庫不包含內建的 Python 執行階段、模型權重與編譯完成的 `LadaLTX.exe`，這些檔案透過發行包提供。

## 儲存庫結構

| 路徑 | 說明 |
| --- | --- |
| `lada-ltx_run.py` | 使用內建執行階段與模型執行 Lada-LTX 的啟動器 |
| `ladaltx_studio.py` | 桌面圖形介面與命令列前端（`gui` / `cli`） |
| `ladaltx_worker.py` | 負責任務與系統檢查的背景工作程序 |
| `ladaltx_i18n.py` | 介面翻譯（English、简体中文、繁體中文、日本語、한국어） |
| `lada_ltx/` | 核心修復程式庫（偵測、修復、LTX、處理管線、媒體工具） |
| `scripts/` | 效能基準測試與輔助指令碼 |
| `assets/` | 應用程式圖示、標誌與第三方授權文字 |
| `screenshot/` | 各支援語言的介面截圖 |
| `pyproject.toml` | Python 專案中介資料與相依版本鎖定 |

## 授權條款

除非檔案另有說明，公開的應用程式原始碼依 GNU Affero 通用公共授權條款第 3 版（`AGPL-3.0-only`）授權。源自 Lada 的程式碼與模型仍適用其 AGPL-3.0 聲明；LTX 修復程式碼與模型權重受 LTX-2.x Community License 規範。完整資訊請參閱發行包隨附的授權與聲明文件。
