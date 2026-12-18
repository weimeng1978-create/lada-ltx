**English** | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | [한국어](README.ko.md)

# Lada-LTX

Restore videos with pixelated / mosaic regions.

<video src="demo/mosaic_restore.mp4" controls muted loop playsinline width="360"></video>

![Lada-LTX main window](screenshot/en.png)

## Overview

Lada-LTX is a desktop application and command-line tool for AI-based video restoration. It automatically detects mosaic / pixelated regions in a video and restores them with a restoration model, while the rest of the frame is kept untouched.

It is built on the Lada 0.11.3 source tree with LTX restoration added, and ships with a desktop GUI (**Lada-LTX Studio**) for Windows x64 with an NVIDIA GPU.

## Features

- **Automatic mosaic detection and restoration** — detects mosaic regions frame by frame (RF-DETR detector) and restores only those regions.
- **Multiple restoration models**
  - `basicvsrpp` — fast, the default model.
  - `ltx` — Standard Quality: more detail, much slower (NVIDIA RTX only, recommended).
  - `ltx-4step` — Good Quality: a bit more detail, about 1.5x slower than `ltx`.
  - `ltx-8step` — High Quality: more detail, about 2.5x slower than `ltx`.
  - `ltx-undistilled` — Top Quality: slightly better, about 5x slower than `ltx`.
- **Desktop GUI (Lada-LTX Studio)**
  - Drag & drop videos or folders, batch queue.
  - Pause anytime — progress is saved; press Resume later to continue.
  - Automatic clean-up of cache and temporary files when a job finishes.
  - Built-in system check (install path, FFprobe, GPU, runtime, driver, memory policy).
  - Output folder selection, output name pattern, and optional extra CLI options.
  - UI available in English, 简体中文, 繁體中文, 日本語, and 한국어.
- **Command line and scripting** — full access to all options through `lada-ltx_run.py` and `ladaltx_studio.py cli`.
- **Video features** — VR180 side-by-side support, HLS streaming mode, output codec selection (H.264 / HEVC / AV1), quality (CQ), LUT, sharpening, scene-cut aware tracking, denoise, secondary restoration, optional Topaz Video AI integration, and post-export actions.

## Screenshots by language

| Language | Screenshot |
| --- | --- |
| English | `screenshot/en.png` |
| 简体中文 | `screenshot/zh-s.png` |
| 繁體中文 | `screenshot/zh-t.png` |
| 日本語 | `screenshot/jp.png` |
| 한국어 | `screenshot/kr.png` |

## Download and installation

Download the latest Windows x64 NVIDIA package from the [Releases page](https://github.com/weimeng1978-create/lada-ltx/releases/latest).

The package is a split archive made of 11 files that must all be downloaded into the same folder:

```text
lada-ltx_winx64_nvidia_1.2.0.z01 … lada-ltx_winx64_nvidia_1.2.0.z10
lada-ltx_winx64_nvidia_1.2.0.zip
```

Extract `lada-ltx_winx64_nvidia_1.2.0.zip` with 7-Zip (or another tool that supports split archives). It automatically combines the `.z01`–`.z10` parts.

### Requirements

- Windows x64.
- NVIDIA GPU with driver version 610 or newer (RTX recommended for the LTX models).
- Install path must contain ASCII characters only.
- Enough free disk space for the bundled runtime, models, and output videos.

## Usage

### Desktop GUI

Run `LadaLTX.exe`:

1. Add videos or folders with **Add files** / **Add folder**, or drag and drop them onto the window.
2. Choose a **Restoration model**, the save location, and the output name pattern (`{original}` = input name, e.g. `{original}_restored.mp4`).
3. Optionally enter extra Lada-LTX options.
4. Press **Start**. Jobs can be paused and resumed at any time; finished jobs are cleaned up automatically.

### Command line

```powershell
# GUI / CLI front end
python ladaltx_studio.py cli --input demo.mp4 --output out.mp4

# Other front-end commands
python ladaltx_studio.py cli check
python ladaltx_studio.py cli clean

# Direct launcher (uses the bundled runtime and models in a release tree)
runtime\python.exe lada-ltx_run.py --input demo.mp4 --restoration-model-name ltx --codec hevc
```

Useful options (see `--help` for the full list):

```text
--input PATH                      input video, image, or folder
--output PATH                     output file or folder
--restoration-model-name NAME     basicvsrpp (default), ltx, ltx-4step, ltx-8step, ltx-undistilled
--ltx-auto-split PERCENT          restore only mosaics at least PERCENT of video height with LTX, smaller ones with BasicVSR++
--codec NAME                      hevc (default), h264, av1
--cq N                            quality: lower = better quality and bigger files
--vr-mode MODE                    auto (default), off, sbs, sbs-fisheye
--stream                          HLS streaming mode (no file output)
--max-clip-size N                 frames restored together (default 90)
--compile-basicvsrpp              prepare BasicVSR++ for your GPU (first run takes 15–60 minutes)
```

> Note: the source repository does not include the bundled Python runtime, model weights, or the compiled `LadaLTX.exe`. Those are distributed in the release packages.

## Repository layout

| Path | Description |
| --- | --- |
| `lada-ltx_run.py` | Launcher that runs Lada-LTX with the bundled runtime and models |
| `ladaltx_studio.py` | Desktop GUI and CLI front end (`gui` / `cli`) |
| `ladaltx_worker.py` | Background worker process for jobs and system checks |
| `ladaltx_i18n.py` | UI translations (English, 简体中文, 繁體中文, 日本語, 한국어) |
| `lada_ltx/` | Core restoration library (detection, restoration, LTX, pipeline, media tools) |
| `scripts/` | Benchmark and helper scripts |
| `assets/` | Application icons, logos, and third-party license texts |
| `screenshot/` | GUI screenshots for each supported language |
| `pyproject.toml` | Python project metadata and dependency pins |

## License

Unless a file states otherwise, the public application source is licensed under the GNU Affero General Public License v3.0 (`AGPL-3.0-only`). Code and models derived from Lada remain under their applicable AGPL-3.0 notices; the LTX restoration code and model weights are covered by the LTX-2.x Community License. See the license and notice files distributed with the release packages for full details.

<video src="https://raw.githubusercontent.com/weimeng1978-create/lada-ltx/main/demo/mosaic_restore.mp4" controls width="360"></video>

<video src="https://github.com/weimeng1978-create/lada-ltx/raw/main/demo/mosaic_restore.mp4" controls width="360"></video>
