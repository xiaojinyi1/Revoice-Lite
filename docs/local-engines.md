# 本机真实引擎

不需要 API Key 的功能使用本机模型运行：转写使用 faster-whisper，配音与文本转语音使用 Qwen3-TTS，媒体处理、字幕导出、规则质检、任务、备份使用本地 ffmpeg / Python。需要大模型的翻译、语义质检与内容-画面匹配仍通过「AI 服务商」配置，本地引擎不会伪造这些结果。

## 启动

**日常使用请安装并启动独立的 Windows 桌面端。** 安装包、数据目录、离线资源和验证方式见 [Windows 独立桌面端](desktop.md)。桌面端总是使用真实引擎，内置所需运行时、ffmpeg、模型权重与修复后的 SoX 探测逻辑，不打开系统浏览器，也不需要联网。

以下 PowerShell 脚本用于开发、诊断和从源码启动；在项目根目录执行：

```powershell
# 只检查运行环境，不启动服务
powershell -ExecutionPolicy Bypass -File .\scripts\start-real.ps1 -Check

# 使用现有 data 目录启动真实后端（供桌面壳或开发调试使用）
powershell -ExecutionPolicy Bypass -File .\scripts\start-real.ps1
```

可选参数：`-Port`、`-DataDir`、`-BindHost`。脚本只在当前进程设置真实引擎配置，不修改 `.env`，也不改动你的项目、音色或 API Key。若端口已被旧服务占用，先停止旧服务再启动。需要浏览器入口的开发脚本是 `-Open` 历史选项，不属于桌面端使用流程。

## 本机已配置的运行环境

以下环境已安装并验证（Windows、Python 3.13.9、NVIDIA RTX 5050 Laptop GPU 8 GB）：

| 组件 | 位置 / 版本 | 用途 |
|---|---|---|
| 项目 Python 依赖（独立运行环境） | `%LOCALAPPDATA%\RevoiceLite\venv`，通过 `--system-site-packages` 复用基础 Python 的 CUDA 版 torch | 不污染基础 Python 或项目目录；路径保持纯 ASCII |
| faster-whisper | 1.2.1，CTranslate2 4.9.4，CUDA float16 | 语音识别、配音质量回听 |
| PyAV | 16.1.0（必须固定） | faster-whisper 解码音频；19.x 的参数变更会导致 `metadata_errors` 报错 |
| qwen-tts | 0.1.1，transformers 4.57.3，soundfile 0.14.0 | 音色克隆、逐段配音、独立文本转语音 |
| Whisper small | `data\models\faster-whisper-small` | 本地转写权重 |
| Qwen3-TTS 0.6B Base | `data\models\Qwen3-TTS-12Hz-0.6B-Base` | 本地合成权重，24 kHz 单声道 WAV |
| ffmpeg | 7.1，含 libx264 / AAC / libmp3lame / atempo | 音视频解码、混音、封装与导出 |

模型权重首次使用前需下载；当前两份权重已就位，启动推理不依赖在线下载。完整精确版本记录在 [`requirements-real.txt`](../requirements-real.txt)；基础依赖见 [`requirements.txt`](../requirements.txt)。

## 功能与依赖

| 功能 | 当前运行方式 | 是否需要 API |
|---|---|---|
| 项目、媒体上传/版本、任务与清理 | 本地服务、ffmpeg | 否 |
| 音频/视频转写 | 本机 faster-whisper，逐字时间戳 | 否 |
| 声音库、授权确认、试听 | 本地存储与 Qwen3-TTS | 否 |
| 配音（不启用翻译）、音轨/成片导出 | 本机 Qwen3-TTS + ffmpeg | 否 |
| 独立文本转语音与历史下载 | 本机 Qwen3-TTS | 否 |
| 字幕导出、本地规则质检、配音回听质检 | 本地规则 + ffmpeg + faster-whisper | 否 |
| AI 语义质检 | 绑定的服务商 + 开启对应能力 | 是 |
| 翻译、翻译驱动配音 | 绑定的 OpenAI 兼容/Responses 服务商 | 是 |
| 内容-画面匹配 | 绑定的多模态服务商；没有服务商时只保留本地预处理，报告会明确标记降级 | 是 |
| 数据备份、离线恢复 | 本地数据库与文件 | 否 |

不需要 API 的流程不会调用服务商；“AI 服务商”页已有配置和密钥保持原样。

## 本机实测记录（2026-12-19）

在不触碰正式数据目录的前提下，用独立临时数据目录启动了同一套真实服务，并完成端到端任务：

- **转写**：10.08 秒合成视频样本由 faster-whisper 真实识别出两段中文及时间戳，热身后约 2.3 秒完成。
- **声音克隆**：上传参考音频创建音色并生成试听；随后用该音色在独立文本转语音中合成 8.4 秒 WAV，冷启动加载 Qwen 模型约 27 秒。
- **逐段配音与导出**：两段文本均由真实 Qwen 生成（数据库中的引擎指纹为 `real:qwen3-tts-base-v1`），得到 10.08 秒 WAV 音轨与带 H.264 视频 / AAC 音频的 MP4 成片。
- **字幕**：导出 SRT，7 条字幕及时间戳正常。
- **本地质检**：规则检查 2 段；真实 faster-whisper 回听 2 段，相似度分别为 0.7222 与 0.9474，均高于 0.65。测试样本的第二段语音长于短视频槽，触发真实的“超出时间槽、截断”警告，因此结论是警告而非全部通过。
- **数据库备份**：备份任务生成文件并通过完整性校验。

这些结果证明本机无 API 链路可以真实执行；不代表所有语言、音色或主观音质已通过人工验收，也没有测过显存峰值或长素材吞吐。语义翻译、语义质检和匹配结论仍需配置可用服务商。

## 从零重建运行环境

需要基础依赖、CUDA 版 PyTorch 与上述权重。创建独立环境并安装固定版本：

```powershell
$runtime = Join-Path $env:LOCALAPPDATA "RevoiceLite\venv"
python -m venv --system-site-packages $runtime
& "$runtime\Scripts\python.exe" -m pip install -r requirements.txt -r requirements-real.txt
powershell -ExecutionPolicy Bypass -File .\scripts\start-real.ps1 -Check
```

不要将运行环境放到含中文的路径。实测在项目的中文路径下创建运行环境时，Qwen3-TTS 的子进程启动失败；迁移到纯 ASCII 的 `%LOCALAPPDATA%\RevoiceLite\venv` 后，同一组依赖可正常克隆与合成。若更新依赖，请保持 `av==16.1.0`，并重新执行 `-Check`。

## 排查

- **`ENGINE_UNAVAILABLE`**：通常是运行环境缺少依赖或权重路径错误。用 `-Check` 查看解析后的 Python、模型路径和缺失模块。
- **启动时报端口占用**：当前已有服务监听该端口。关闭旧实例或通过 `-Port` 换端口；不要把两个实例指向同一数据目录同时写入。
- **启动时出现 SoX 未安装提示**：Qwen3-TTS 会回退到内置 PyTorch 处理路径，本机已在此路径下完成真实克隆、合成和配音；该提示不是任务失败。
- **任务耗时**：Qwen 首次加载模型明显慢于后续合成；本机 `REVOICE_GPU_CONCURRENCY=1`，并发 GPU 任务会排队。
