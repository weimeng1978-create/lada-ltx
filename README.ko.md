[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | **한국어**

# Lada-LTX

모자이크 / 픽셀화된 영역이 있는 동영상을 복원합니다.

<video src="demo/mosaic_restore.mp4" controls muted loop playsinline width="360"></video>

![Lada-LTX 메인 창](screenshot/kr.png)

## 개요

Lada-LTX는 AI 기반 동영상 복원을 위한 데스크톱 애플리케이션 및 명령줄 도구입니다. 동영상에서 모자이크 / 픽셀화된 영역을 자동으로 감지하고 복원 모델로 되살리며, 나머지 부분은 그대로 유지합니다.

Lada 0.11.3 소스 트리를 기반으로 LTX 복원 기능을 추가한 프로젝트로, Windows x64 + NVIDIA GPU용 데스크톱 GUI(**Lada-LTX Studio**)를 제공합니다.

## 주요 기능

- **자동 모자이크 감지 및 복원** — 프레임별로 모자이크 영역을 감지(RF-DETR 감지기)하고 해당 영역만 복원합니다.
- **다양한 복원 모델**
  - `basicvsrpp` — 빠르며 기본 모델입니다.
  - `ltx` — 표준 품질: 디테일이 더 많지만 훨씬 느립니다(NVIDIA RTX 전용, 권장).
  - `ltx-4step` — 양호한 품질: 디테일이 약간 더 많고 `ltx`보다 약 1.5배 느립니다.
  - `ltx-8step` — 고품질: 디테일이 더 많고 `ltx`보다 약 2.5배 느립니다.
  - `ltx-undistilled` — 최고 품질: 약간 더 우수하며 `ltx`보다 약 5배 느립니다.
- **데스크톱 GUI(Lada-LTX Studio)**
  - 동영상 또는 폴더를 끌어다 놓기, 일괄 대기열 처리.
  - 언제든지 일시정지 가능 — 진행 상황이 저장되며, 다음에 계속을 눌러 이어서 처리할 수 있습니다.
  - 작업 완료 시 캐시 및 임시 파일 자동 정리.
  - 내장 시스템 검사(설치 경로, FFprobe, GPU, 런타임, 드라이버, 메모리 정책).
  - 출력 폴더 선택, 출력 파일 이름 패턴, 추가 CLI 옵션 입력.
  - 지원 언어: English, 简体中文, 繁體中文, 日本語, 한국어.
- **명령줄 및 스크립트** — `lada-ltx_run.py` 및 `ladaltx_studio.py cli`를 통해 모든 옵션을 사용할 수 있습니다.
- **동영상 기능** — VR180 나란히 보기(SBS) 지원, HLS 스트리밍 모드, 출력 코덱 선택(H.264 / HEVC / AV1), 화질(CQ), LUT, 선명화, 장면 전환 인식 추적, 노이즈 제거, 2차 복원, 선택적 Topaz Video AI 연동, 내보내기 후 작업.

## 언어별 스크린샷

| 언어 | 스크린샷 |
| --- | --- |
| English | `screenshot/en.png` |
| 简体中文 | `screenshot/zh-s.png` |
| 繁體中文 | `screenshot/zh-t.png` |
| 日本語 | `screenshot/jp.png` |
| 한국어 | `screenshot/kr.png` |

## 다운로드 및 설치

[Releases 페이지](https://github.com/weimeng1978-create/lada-ltx/releases/latest)에서 최신 Windows x64 NVIDIA 패키지를 다운로드하세요.

패키지는 11개의 파일로 구성된 분할 압축 파일이며, 모두 같은 폴더에 다운로드해야 합니다:

```text
lada-ltx_winx64_nvidia_1.2.0.z01 … lada-ltx_winx64_nvidia_1.2.0.z10
lada-ltx_winx64_nvidia_1.2.0.zip
```

7-Zip(또는 분할 압축을 지원하는 다른 도구)으로 `lada-ltx_winx64_nvidia_1.2.0.zip`의 압축을 풀면 `.z01`~`.z10` 파트가 자동으로 합쳐집니다.

### 시스템 요구 사항

- Windows x64.
- NVIDIA GPU 및 드라이버 버전 610 이상(LTX 모델에는 RTX 권장).
- 설치 경로는 ASCII 문자만 포함해야 합니다.
- 번들 런타임, 모델 및 출력 동영상을 저장할 충분한 여유 디스크 공간.

## 사용 방법

### 데스크톱 GUI

`LadaLTX.exe`를 실행하세요:

1. **파일 추가** / **폴더 추가**로 동영상이나 폴더를 추가하거나 창으로 끌어다 놓습니다.
2. **복원 모델**, 저장 위치, 출력 파일 이름 패턴(`{original}`은 입력 파일 이름, 예: `{original}_restored.mp4`)을 선택합니다.
3. 필요하면 추가 Lada-LTX 옵션을 입력합니다.
4. **시작**을 누릅니다. 작업은 언제든지 일시정지하고 계속할 수 있으며, 완료되면 캐시가 자동으로 정리됩니다.

### 명령줄

```powershell
# GUI / CLI 프런트엔드
python ladaltx_studio.py cli --input demo.mp4 --output out.mp4

# 기타 프런트엔드 명령
python ladaltx_studio.py cli check
python ladaltx_studio.py cli clean

# 직접 실행(릴리스 트리의 번들 런타임과 모델 사용)
runtime\python.exe lada-ltx_run.py --input demo.mp4 --restoration-model-name ltx --codec hevc
```

주요 옵션(전체 목록은 `--help` 참조):

```text
--input PATH                      입력 동영상, 이미지 또는 폴더
--output PATH                     출력 파일 또는 폴더
--restoration-model-name NAME     basicvsrpp(기본값), ltx, ltx-4step, ltx-8step, ltx-undistilled
--ltx-auto-split PERCENT          동영상 높이의 PERCENT% 이상인 모자이크만 LTX로 복원하고 작은 것은 BasicVSR++로 복원
--codec NAME                      hevc(기본값), h264, av1
--cq N                            화질: 값이 낮을수록 고화질, 파일 크기 증가
--vr-mode MODE                    auto(기본값), off, sbs, sbs-fisheye
--stream                          HLS 스트리밍 모드(파일 출력 없음)
--max-clip-size N                 한 번에 복원할 프레임 수(기본값 90)
--compile-basicvsrpp              GPU용 BasicVSR++ 사전 컴파일(첫 실행 시 약 15~60분)
```

> 참고: 소스 저장소에는 번들 Python 런타임, 모델 가중치, 컴파일된 `LadaLTX.exe`가 포함되어 있지 않습니다. 해당 파일들은 릴리스 패키지로 배포됩니다.

## 저장소 구조

| 경로 | 설명 |
| --- | --- |
| `lada-ltx_run.py` | 번들 런타임과 모델로 Lada-LTX를 실행하는 런처 |
| `ladaltx_studio.py` | 데스크톱 GUI 및 CLI 프런트엔드(`gui` / `cli`) |
| `ladaltx_worker.py` | 작업과 시스템 검사를 처리하는 백그라운드 워커 |
| `ladaltx_i18n.py` | UI 번역(English, 简体中文, 繁體中文, 日本語, 한국어) |
| `lada_ltx/` | 핵심 복원 라이브러리(감지, 복원, LTX, 파이프라인, 미디어 도구) |
| `scripts/` | 벤치마크 및 보조 스크립트 |
| `assets/` | 앱 아이콘, 로고, 서드파티 라이선스 문서 |
| `screenshot/` | 지원 언어별 GUI 스크린샷 |
| `pyproject.toml` | Python 프로젝트 메타데이터 및 의존성 버전 고정 |

## 라이선스

파일에 별도로 명시되지 않은 한, 공개된 애플리케이션 소스 코드는 GNU Affero General Public License v3.0(`AGPL-3.0-only`)에 따라 라이선스됩니다. Lada에서 파생된 코드와 모델에는 해당 AGPL-3.0 고지가 적용되며, LTX 복원 코드와 모델 가중치는 LTX-2.x Community License의 적용을 받습니다. 자세한 내용은 릴리스 패키지에 포함된 라이선스 및 고지 문서를 참조하세요.
