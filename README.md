# Revoice Lite

**本地优先的 AI 视频配音工作台：把素材变成可听、可核对、可导出的新声轨。**

[下载 v0.3.0](https://github.com/xiaojinyi1/Revoice-Lite/releases/tag/v0.3.0) · [桌面安装说明](docs/desktop.md) · [真实引擎配置](docs/local-engines.md) · [迭代与验证记录](docs/iterations.md)

> 当前公开版本为 **v0.3.0**。核心转写、授权声音克隆、项目内配音、独立文本转语音（TTS）和本地回听质检可在本机执行；翻译、AI 语义质检和内容—画面匹配需要用户自行绑定外部模型服务。本文把已实测的范围与仍待验证的部分分开说明。

<p align="center">
  <img src="docs/assets/installed-home-empty.png" width="820" alt="Revoice Lite v0.3.0 安装后独立桌面窗口的空白项目首页">
</p>

<p align="center"><sub>图 1　v0.3.0 实际安装后的独立桌面首页（干净用户数据，空状态）。</sub></p>

## 下载与校验

### 推荐给普通用户：在线引导安装器

1. 从 [v0.3.0 Release](https://github.com/xiaojinyi1/Revoice-Lite/releases/tag/v0.3.0) 下载 **[Revoice-Lite-0.3.0-x64-Online.exe](https://github.com/xiaojinyi1/Revoice-Lite/releases/download/v0.3.0/Revoice-Lite-0.3.0-x64-Online.exe)**，约 **2.47 MiB（2,591,232 字节）**。
2. 运行安装器。它会读取公开的完整资源清单，按需下载分片、校验后解压，并把独立桌面程序和本机真实引擎准备好。分片托管在 GitHub Release；网络中断时可按清单续传。
3. 安装完成后从开始菜单或桌面入口启动，不需要另装 Python、Node.js、CUDA 或 FFmpeg。

在线安装器 SHA-256：

```text
1d39fcbb9b3b1a61950d6e9f75db2bdaf5836921946fb92174a91819b0185a90
```

完整文件的 SHA-256 及分片摘要以 Release 的 [SHA256SUMS.txt](https://github.com/xiaojinyi1/Revoice-Lite/releases/download/v0.3.0/SHA256SUMS.txt) 和 [release-manifest.json](https://github.com/xiaojinyi1/Revoice-Lite/releases/download/v0.3.0/release-manifest.json) 为准。校验时请下载到本地后计算，不要把摘要文本当作文件有效的唯一证明。

> **离线完整安装包。** 维护者还构建了约 **3.97 GiB** 的单文件离线安装器，适合演示机或网络不稳定时使用。它超过 GitHub 单资产限制，因此仓库的公开分片不是“可直接双击的离线安装包”；需要离线整包时由维护者另行交付。文件名与官方摘要见下表。

<details>
<summary>安装包与离线整包的公开摘要</summary>

| 文件 | 大小 | SHA-256 |
| --- | ---: | --- |
| `Revoice-Lite-0.3.0-x64-Online.exe` | 2,591,232 字节 | `1d39fcbb9b3b1a61950d6e9f75db2bdaf5836921946fb92174a91819b0185a90` |
| `Revoice-Lite-0.3.0-x64-Offline.exe`（不在 GitHub 资产中） | 4,262,301,703 字节 | `f9266abec7f600d8d1a9f2274c6362e8e64a07a8ef68558004970e87a09987b0` |

发布记录、在线安装器与离线整包的边界见 [桌面安装、使用与发布](docs/desktop.md)。版本变更摘要见 [v0.3.0 发布说明](desktop/release/RELEASE_NOTES.md)。

</details>

### 已下载后离线核对

仓库附带的只读工具 `scripts/verify_release.py` 可用 Python 3.10+ 标准库核对**已经下载到本地**的文件；它不联网、不下载、不改写文件，只输出检查状态与 SHA-256。先在 Release 下载 `SHA256SUMS.txt`，再把它放进下载目录：

```powershell
# 示例：只下载了在线安装器，只点名校验它
python scripts/verify_release.py --dir "$env:USERPROFILE\Downloads\Revoice-Lite" `
  --file Revoice-Lite-0.3.0-x64-Online.exe

# 五个清单文件都已下载时，可校验全部（本机需要已安装 Python）
python scripts/verify_release.py --dir "$env:USERPROFILE\Downloads\Revoice-Lite"

# 机器可读结果；适合自动化留档
python scripts/verify_release.py --dir "$env:USERPROFILE\Downloads\Revoice-Lite" `
  --file Revoice-Lite-0.3.0-x64-Online.exe --json
```

退出码 `0` 表示所选文件全部一致，`1` 表示至少一个不一致、缺失或不可读，`2` 表示清单/参数错误。清单中的相对路径会被拒绝，只读取下载目录里的普通文件名。默认校验全部条目，因此只下载部分文件时必须用 `--file` 逐个选择，未选中的未下载文件不算失败；`--manifest` 可指定另一份可信清单。摘要清单不会列出自己的摘要，请通过可信的 Release 元数据或其他渠道比对 `SHA256SUMS.txt`；本次交付时公开文件的摘要为 `bf86d28af1f25a73be59d92524971be70ad8bd336c2ad14123ba54c8e1f80f7e`。

### 系统要求与首次使用

- **已验证环境：** Windows 10/11 x64；Windows 11 25H2 x64、NVIDIA RTX 5050 Laptop GPU 8 GB、CUDA、Python 3.13、Node.js 与 FFmpeg 的开发/打包环境。独立安装器输出到当前 Windows 用户目录，不要求管理员权限。
- **本机 AI：** 实际推理使用 CUDA；仅集成 CPU、其他显卡或未正确配置 CUDA 的机器不在本次实机验收范围。未验证 macOS、Linux 与 ARM。
- **空间与时间：** 离线安装约解压到 6.54 GiB；建议同盘预留约 12.6 GiB，跨盘安装时目标盘与缓存盘另需空间。首次模型调用会冷加载；本次打包运行时实测 Whisper 冷启动约 25 秒、Qwen 加载约 14.5 秒，短句合成可能需数十秒，之后再生成会更快。在线端到端实测约 16 分 12 秒，**不满足“安装至进入主线不超过 1 分钟”的课程指标**，耗时不可当作稳定性卖点。
- **未签名提示：** v0.3.0 未作商业代码签名，Windows SmartScreen 可能提示“未知发布者”；请只从本仓库 Release 或维护者确认的渠道下载并核对摘要。不要为此关闭全局安全防护。当前没有自动更新。
- **首次进入：** 空项目页会提示新建项目或导入媒体；`文本转语音` 可直接进入，但需先在 `声音库` 新建经授权的克隆声音。参考音频应为本人录制或已获明确许可的干净素材；本项目不内置或冒用真实人物声音。

## 为什么做这个项目

一段已经拍好的视频若要保留画面、重新配音，传统流程往往在播放器、编辑器、字幕工具和云端服务之间来回切换：听写耗时，修改难回溯，同一角色的声音容易飘，原始素材与配音结果还可能散落无章；依赖在线工具时，又要把未公开的讲述、人声和参考音频交给第三方。

Revoice Lite 选择先解决这个具体麻烦：**让用户在本地把原始素材逐步做成一条经过授权、可以试听和核对、能够导出的配音成片。** 它不是通用视频剪辑器，也不是声称理解一切内容的“全自动神器”。核心 AI 在本机推理；用户保留素材、授权、版本和任务状态的可见性，并可明确选择哪些能力才调用外部模型。

## 产品概览

### 从素材到可交付音轨

```text
导入视频/音频
      ↓
本机 Whisper 转写 → 逐段修订、保留版本、导出字幕
      ↓
声音库创建授权参考声 → 选择声音、按段生成配音 → 核对快照与结果
      ↓
本地回听/规则质检 → 导出独立 WAV / 带新音轨的 MP4 / 字幕

也可以跳过视频，直接：
声音库（授权克隆声） → 文本转语音 → 生成 WAV → 历史记录播放与下载
```

### 功能地图

| 能力 | v0.3.0 的实际实现 | 是否依赖外部 API |
| --- | --- | --- |
| 项目与版本 | 项目、媒体版本、删除与历史追踪；工作区按媒体、转写、翻译、配音、质检、匹配、产物与字幕组织 | 否 |
| 转写与字幕 | `faster-whisper small` 识别、逐段修订、版本记录、SRT/VTT/TXT 导出 | 否 |
| 声音库与授权 | 3–30 秒参考音频、明确授权确认、语音条目、试听、编辑与删除策略 | 否 |
| 项目配音与成片 | 以声音条目分段克隆/合成、保留快照、导出 WAV 或替换/混入新音轨的 MP4 | 否 |
| 独立文本转语音 | 选择可用克隆声音，输入不超过 10,000 码点，生成、回放、下载 WAV | 否 |
| 本地质检 | 时长/响度/静音/削波等规则，加 Whisper 回听与相似度、截断警告 | 否 |
| 翻译 | 可选翻译模型生成译稿，保留来源、修订与授权边界 | 是，自行绑定 |
| AI 语义质检 | 可选大语言模型审阅文本/音频语义，输出问题与建议 | 是，自行绑定 |
| 内容与画面匹配 | 用户选多模态模型，对转写片段与抽样画面给评分、置信度与错配原因；缺配置时降级 | 是，自行绑定 |
| 任务、备份与数据 | 同项目任务串行、GPU 并发限制、取消/重试、进度与事件；备份、校验与恢复入口 | 本机为主 |
| 三语桌面界面 | 简体中文、English、日本語可切换，独立 Electron 窗口 | 否 |

翻译和 AI 语义/匹配只有接口、状态与测试层面的证据时，不应读作所有外部服务已验证。精确边界见下文“验证与已知限制”。

## 设计与技术架构

### 核心取舍

- **本地优先，而非“一切都在本地”。** 无 API Key 时，转写、克隆、配音、独立 TTS、导出与本地质检仍可工作；外部模型是可选增强，不是伪造本地智能的借口。
- **证据优先于“生成即完成”。** 每个项目独立保存媒体、转写版本、配音快照、产物与质检记录；失败或降级明确告知，超时、限流、模型缺失不会写成成功。
- **授权是产品边界。** 参考音频必须声明有权使用；密钥保存在系统凭据库；备份/日志/演示截图不公开真实凭据或未授权原声。
- **桌面交付而非浏览器套壳。** Electron 只承载窗口、托盘、原生文件选择和进程启动；业务仍由本机 Python 服务与网页前端承载，降低重写工具链的风险。
- **能解释的 AI 分工。** 选择可核验的转写/克隆引擎，避免在无凭证或无模型时用假结果包装为“AI 已通过”。

### 模块关系

```mermaid
flowchart LR
    U["用户"] --> E["Electron 桌面壳<br/>独立窗口 · 文件对话框 · 启动与退出"]
    E --> F["前端模块化单页应用<br/>三语 · 暖白与深墨 · 无外部 CDN"]
    F -->|"本机 HTTP / JSON"| A["FastAPI 服务<br/>校验 · 编排 · 证据"]
    A --> D["SQLite / SQLAlchemy<br/>版本与任务事实"]
    A --> J["本机任务中心<br/>同项目串行 · GPU 限流"]
    J --> L["本地推理与媒体<br/>faster-whisper · Qwen3-TTS · ffmpeg"]
    A -. "用户自主配置和绑定" .-> P["外部兼容服务商<br/>翻译 · 语义质检 · 多模态匹配"]
```

**关键目录：**

| 路径 | 责任 |
| --- | --- |
| `src/revoice_lite/` | API、领域服务、数据库迁移、任务调度、本地引擎适配、导出与备份 |
| `frontend/` | 无框架构建依赖的三语单页工作区、设计系统、前端单元与交互测试 |
| `desktop/` | Electron 主进程、预加载安全桥、图标与桌面打包配置 |
| `scripts/` | 启动、真实引擎诊断、离线构建、在线分签发布、文件校验与公开树检查 |
| `tests/` | 服务、数据库、任务、导出、适配器及交付工具测试 |
| `docs/` | 要求与假设、架构决策、桌面/本机引擎/API 合同、迭代证据 |

数据默认保存在当前用户数据目录，媒体与产物落盘，数据库保存相对路径、版本、任务与证据关系。具体配置、备份与恢复行为见 [桌面指南](docs/desktop.md)；本机模型下载、目录和硬件要求见 [本地引擎文档](docs/local-engines.md)。

## 本地快速开始（开发者）

普通用户只需要上面的安装器。以下是**从源码运行**的最小路径，不承诺替代桌面打包。

```powershell
git clone https://github.com/xiaojinyi1/Revoice-Lite.git
cd Revoice-Lite
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
node frontend/build.mjs
revoice-lite doctor
revoice-lite serve --open
```

默认服务监听 `127.0.0.1`，浏览器入口仅用于开发。要启用打包的独立桌面窗口，请使用 `desktop/` 的构建/启动脚本并参考 [桌面文档](docs/desktop.md)。真实本地引擎还需准备模型与 CUDA 运行时，按 [docs/local-engines.md](docs/local-engines.md) 设置环境变量；不要在未配置真实引擎时把默认测试/模拟模式的结果当作真实 AI 运行。安装额外开发依赖可用 `pip install -e ".[dev]"`（若需要），测试命令见下文。

## 质量保证与验证边界

### 已记录的实际证据

- **安装与启动：** 离线静默隔离安装退出码 0，安装后能启动独立 Electron 窗口；在线引导从公网拉取完整分片、超时切备用源、校验、解压与安装退出码 0，在线端到端耗时约 972.4 秒。
- **真实本机 AI 短样本：** 约 10 秒中文视频由真实 `faster-whisper small` 识别，声音库用授权参考声经真实 Qwen3-TTS 克隆/合成；项目导出约 10.08 秒新音轨/H.264/AAC 成片，独立 TTS 生成可播放 WAV；本地回听得到真实相似度数值并出现截断警告。具体时间、配置、样本身份与产物边界见 [迭代记录](docs/iterations.md)。
- **软件工程检查：** 仓库包含后端、前端、桌面与安装器测试；本次交付对新增的只读校验工具、公开树门禁和真实 Release 校验做了独立复测。测试是分层证据，不等同于全部供应商、所有硬件、所有语种的实机验收。

### 明确不宣称

- 不宣称所有外部大模型供应商和模型已经真实端到端通过；真实密钥测试会受到地域、额度、模型更新和隐私边界影响。
- 不宣称长视频吞吐、显存峰值、跨机器稳定性、噪声/多说话人、专业听感或全部语种均已验证。
- 不把界面测试的种子数据、模板动画或模拟引擎截图标为真实模型输出。
- 不把在线安装时间说成小于 1 分钟；不把离线整包 0 退出码等同于跨机器无风险。
- 不把仓库源码公开等同于授予再分发或商业使用许可。本仓库未附独立开源许可证；产品依赖的 Electron、FFmpeg、Whisper、Qwen3-TTS 等及其权重、模型卡、第三方条款应分别遵守。使用前请自行核对适用许可与本人数据权限。

### 运行仓库测试

```powershell
# 后端；沙箱环境给 pytest 一个可写临时目录
python -m pytest --basetemp .pytest_tmp

# 前端/桌面测试（Node.js 22 左右，含 package.json 的模块配置）
node --test frontend/tests/*.test.mjs

# 公开交付工具（见后续迭代记录与 --help）
python scripts/verify_release.py --help
python scripts/check_public_tree.py --help
```

不同 Windows 终端的通配符展开方式可能不同；若 shell 不展开 `*.test.mjs`，可使用项目脚本或按文件列出。测试通过不等于真实模型通过；模型集成验证另见 `docs/iterations.md`、`desktop/release/` 和打包证据。

### 公开源码树自检

`scripts/check_public_tree.py` 是标准库只读辅助门禁。在正常 Git 检出中默认只检查已跟踪文件；对导出的快照目录使用 `--all-files`：

```powershell
# Git 工作树：仅检查已跟踪文件，忽略未跟踪的本地日志等
python scripts/check_public_tree.py --root .

# 非 Git 导出目录：遍历所有普通文件（.git 元数据不扫描）
python scripts/check_public_tree.py --root . --all-files

# 机器可读输出；阈值与人工复核后的单文件豁免
python scripts/check_public_tree.py --root . --all-files --json
python scripts/check_public_tree.py --root . --all-files --max-bytes 1048576 --allow tests/fixtures/reviewed-sample.txt
```

它检查敏感文件名、常见缓存/日志/数据库/打包生成物、超过默认 1 MiB 的文件和若干常见凭据形态。发现项只给规则、相对路径、行号与说明，**不回显匹配到的文本**。退出码 `0` 表示未发现待复核项，`1` 表示有发现，`2` 表示无法枚举或参数错误。它是辅助卫生检查，可能误报，也不能证明绝无凭据、隐私、版权或数据授权问题；不能替代专业秘密扫描、Git 历史审查与人工许可核对。真实凭据一旦出现过，应先撤销/轮换，再清理历史与缓存。

## 迭代与验证记录

本项目从需求讨论、MVP、真实引擎替换、前端简化到独立桌面与安装器，历时多日。历史开发工作主要在本地会话和文档中完成，早期没有可恢复的原生 Git 提交。**公开仓库于 2026-12-26 建立首个 v0.3.0 源码快照提交，随后继续真实文档/工程迭代；不把新提交倒签成 12 月的历史提交。** 具体真实提交哈希、时间、改动、验证结果和剩余边界记录在 [docs/iterations.md](docs/iterations.md)，该文件同时保留先前产品迭代记录。

## 贡献、问题与数据

这是个人课程作品的公开工程仓库。欢迎通过 GitHub Issues 报告可复现问题，但请不要附带密钥、完整个人音频、真实姓名的私有素材或未经授权的声音。提交前请阅读各目录说明并保持真实证据口径；涉及新供应商/模型时同时说明配置、版本、数据由谁发送和实际验证范围。

若发现安全问题或敏感信息，请勿在公开 Issue 中贴出密钥或私人数据正文；先撤销/轮换凭证并私下通知维护者（如无专用邮箱，可通过仓库所有者公开资料联系）。仓库历史中的问题不因删除当前文件而消失。

---

维护者：肖锦义（GitHub [@xiaojinyi1](https://github.com/xiaojinyi1)）。项目为学习与作品交付而公开；感谢 faster-whisper、Qwen3-TTS、FFmpeg、FastAPI、Electron 及所有开源依赖的作者与维护者。
