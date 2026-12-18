[English](README.md) | **简体中文** | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | [한국어](README.ko.md)

# Lada-LTX

修复带有马赛克 / 打码区域的视频。

<video src="demo/mosaic_restore.mp4" controls muted loop playsinline width="360"></video>

![Lada-LTX 主窗口](screenshot/zh-s.png)

## 概述

Lada-LTX 是一款基于 AI 的视频修复桌面应用和命令行工具。它可以自动检测视频中的马赛克 / 打码区域，并使用修复模型将其还原，而画面其他部分保持不变。

本项目基于 Lada 0.11.3 源代码树并加入 LTX 修复功能，面向 Windows x64 + NVIDIA GPU 提供桌面图形界面（**Lada-LTX Studio**）。

## 功能特性

- **自动马赛克检测与修复** —— 逐帧检测马赛克区域（RF-DETR 检测器），仅修复这些区域。
- **多种修复模型**
  - `basicvsrpp` —— 速度快，默认模型。
  - `ltx` —— 标准质量：细节更多，但慢很多（仅支持 NVIDIA RTX，推荐）。
  - `ltx-4step` —— 良好质量：细节稍多，比 `ltx` 慢约 1.5 倍。
  - `ltx-8step` —— 高质量：细节更多，比 `ltx` 慢约 2.5 倍。
  - `ltx-undistilled` —— 顶级质量：略好一些，比 `ltx` 慢约 5 倍。
- **桌面图形界面（Lada-LTX Studio）**
  - 拖放视频或文件夹，批量队列处理。
  - 随时暂停——自动保存进度，下次点击继续即可恢复。
  - 任务完成后自动清理缓存和临时文件。
  - 内置系统检查（安装路径、FFprobe、GPU、运行时、驱动、显存策略）。
  - 可选择输出文件夹、输出文件名格式，并可填写额外的命令行选项。
  - 界面支持 English、简体中文、繁體中文、日本語、한국어。
- **命令行与脚本** —— 通过 `lada-ltx_run.py` 和 `ladaltx_studio.py cli` 使用全部选项。
- **视频功能** —— VR180 左右并排视频支持、HLS 流媒体模式、输出编码选择（H.264 / HEVC / AV1）、画质（CQ）、LUT、锐化、场景切换感知跟踪、降噪、二次修复、可选的 Topaz Video AI 集成以及导出后操作。

## 各语言界面截图

| 语言 | 截图 |
| --- | --- |
| English | `screenshot/en.png` |
| 简体中文 | `screenshot/zh-s.png` |
| 繁體中文 | `screenshot/zh-t.png` |
| 日本語 | `screenshot/jp.png` |
| 한국어 | `screenshot/kr.png` |

## 下载与安装

请从 [Releases 页面](https://github.com/weimeng1978-create/lada-ltx/releases/latest) 下载最新的 Windows x64 NVIDIA 版本。

安装包是由 11 个文件组成的分卷压缩包，必须全部下载到同一文件夹中：

```text
lada-ltx_winx64_nvidia_1.2.0.z01 … lada-ltx_winx64_nvidia_1.2.0.z10
lada-ltx_winx64_nvidia_1.2.0.zip
```

使用 7-Zip（或其他支持分卷压缩的工具）解压 `lada-ltx_winx64_nvidia_1.2.0.zip`，它会自动合并 `.z01`–`.z10` 分卷。

### 系统要求

- Windows x64。
- NVIDIA 显卡，驱动版本 610 或更高（使用 LTX 模型建议 RTX 显卡）。
- 安装路径只能包含 ASCII 字符。
- 需要足够的可用磁盘空间以容纳自带的运行时、模型和输出视频。

## 使用方法

### 桌面图形界面

运行 `LadaLTX.exe`：

1. 通过 **添加文件** / **添加文件夹** 添加视频或文件夹，也可以直接拖放到窗口中。
2. 选择 **修复模型**、保存位置和输出文件名格式（`{original}` 表示输入文件名，例如 `{original}_restored.mp4`）。
3. 可选填写额外的 Lada-LTX 选项。
4. 点击 **开始**。任务可随时暂停和继续；完成后会自动清理缓存。

### 命令行

```powershell
# 图形界面 / 命令行前端
python ladaltx_studio.py cli --input demo.mp4 --output out.mp4

# 其他前端命令
python ladaltx_studio.py cli check
python ladaltx_studio.py cli clean

# 直接启动（在发行包目录中使用自带的运行时和模型）
runtime\python.exe lada-ltx_run.py --input demo.mp4 --restoration-model-name ltx --codec hevc
```

常用选项（完整列表请查看 `--help`）：

```text
--input PATH                      输入视频、图片或文件夹
--output PATH                     输出文件或文件夹
--restoration-model-name NAME     basicvsrpp（默认）、ltx、ltx-4step、ltx-8step、ltx-undistilled
--ltx-auto-split PERCENT          仅用 LTX 修复高度至少为视频 PERCENT% 的马赛克，较小的用 BasicVSR++
--codec NAME                      hevc（默认）、h264、av1
--cq N                            画质：数值越低画质越好、文件越大
--vr-mode MODE                    auto（默认）、off、sbs、sbs-fisheye
--stream                          HLS 流媒体模式（不输出文件）
--max-clip-size N                 一次修复的帧数（默认 90）
--compile-basicvsrpp              为你的 GPU 预编译 BasicVSR++（首次约需 15–60 分钟）
```

> 注意：源代码仓库不包含自带的 Python 运行时、模型权重和编译好的 `LadaLTX.exe`，这些文件通过发行包提供。

## 仓库结构

| 路径 | 说明 |
| --- | --- |
| `lada-ltx_run.py` | 使用自带运行时和模型运行 Lada-LTX 的启动器 |
| `ladaltx_studio.py` | 桌面图形界面与命令行前端（`gui` / `cli`） |
| `ladaltx_worker.py` | 负责任务和系统检查的后台工作进程 |
| `ladaltx_i18n.py` | 界面翻译（English、简体中文、繁體中文、日本語、한국어） |
| `lada_ltx/` | 核心修复库（检测、修复、LTX、处理管线、媒体工具） |
| `scripts/` | 基准测试和辅助脚本 |
| `assets/` | 应用图标、徽标和第三方许可证文本 |
| `screenshot/` | 各支持语言的界面截图 |
| `pyproject.toml` | Python 项目元数据与依赖版本锁定 |

## 许可证

除非文件另有说明，公开的应用源代码基于 GNU Affero 通用公共许可证第 3 版（`AGPL-3.0-only`）授权。源自 Lada 的代码和模型仍适用其 AGPL-3.0 声明；LTX 修复代码和模型权重受 LTX-2.x Community License 约束。完整信息请参阅发行包中随附的许可证和声明文件。
