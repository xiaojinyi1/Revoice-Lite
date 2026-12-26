# Windows 独立桌面端：在线安装器与离线整包

Revoice Lite 是独立的 Windows 桌面应用：界面由应用自带的 Electron 窗口渲染，Python 后端、ffmpeg、faster-whisper 与 Qwen3-TTS 权重随安装包完整交付。它不需要安装 Node.js、Python 或浏览器，不打开网页，也不依赖云端 AI 服务。

提供两种给其他人的方式，**推荐在线安装器**：它只有约 2.5 MB，适合直接发送；对方双击后自动下载并安装约 3.97 GiB 的完整运行环境和模型。

## 方式一（推荐）：发送一个小安装程序

> **`dist\github-release-v0.3.0\Revoice-Lite-0.3.0-x64-Online.exe`**
>
> 大小 **2,592,768 字节（约 2.47 MiB）**
>
> SHA-256 `1d39fcbb9b3b1a61950d6e9f75db2bdaf5836921946fb92174a91819b0185a90`

把这个 EXE 发给对方，或者把发布后的下载页面链接发给对方即可；不需要再发送三个 `.bin` 分片、模型或源码。

1. 对方在 Windows 10/11 x64 上双击 `Online.exe`。程序显示 Revoice Lite 安装界面，可以点“更改”选择安装目录。
2. 安装器从配对发布页下载三个资源分片（`Offline-001.bin`、`002.bin`、`003.bin`，总计 4,262,301,703 字节）。它支持断点续传；连接超过 20 秒无响应、下载连续 40 秒没有新数据或发生临时网络错误时会自动重试，并在官方地址与公共加速源之间切换，已经下载的部分可以复用。
3. 每片下载完成后校验 SHA-256，按顺序流式还原成完整离线安装包，再核对整包 SHA-256；校验不通过不会安装。
4. 校验通过后解压写入程序、Electron、精简 Python 运行时、ffmpeg、Faster-Whisper、Qwen3-TTS 与卸载程序，创建桌面和开始菜单快捷方式。
5. 安装成功自动清理由三个分片和还原包组成的临时缓存；启动应用即可使用，无需再下载模型。

**主下载源是与安装器配对的 GitHub Release。** 当前构建绑定到 `xiaojinyi1/Revoice-Lite` 的 `v0.3.0` 发布页；当官方源超时或临时不可用时，会改用公共 GitHub 下载加速源 `gh-proxy.com` 传输同一资产。该加速源由第三方提供、可用性不受本项目控制，也不会获得项目的任何私密数据；下载的文件仍必须逐一通过内嵌于安装器的官方分片与整包 SHA-256 校验。若正式仓库名不同，必须按下文的发布步骤重新生成在线安装器；`.bin` 文件、安装器、`release-manifest.json` 与发布页必须同时更新并保持同一版本，不能只替换其中一个文件。

### 给接收者的提示

- 在线安装需要能访问 GitHub Releases 或公共加速源。官方源连接停滞 20 秒或读取超过 40 秒无新数据时不会无限等待，会自动换用备用源；分片已校验通过前不会进入安装步骤，中断后可重新运行继续使用已下载数据。
- 在线安装开始时，如果安装目录和缓存位于同一磁盘，请至少预留 **约 12.6 GiB** 可用空间。下载缓存、还原的 3.97 GiB 整包与展开的程序会短暂同时存在；成功后缓存自动释放，最终安装约 **6.54 GiB**。如果安装到另一块盘，安装盘需约 7.1 GiB，缓存所在系统盘需约 6.0 GiB。
- 缓存位于 `%LOCALAPPDATA%\RevoiceLite\installer-cache\0.3.0\online`，日志位于 `%LOCALAPPDATA%\RevoiceLite\logs\installer-online.log`，也可用 `--log=<绝对路径>` 指定。取消或关闭后再次运行可继续使用已经校验的缓存。
- 请只发送 `Online.exe` 或 Release 页面。三个 `.bin` 分片不是可执行程序，由在线安装器自动取回；单独下载它们没有用。
- 安装程序未做商业代码签名。SmartScreen 可能提示“Windows 已保护你的电脑 / 未知发布者”；请用本页 SHA-256 核对安装器，确认可信后选择“更多信息 → 仍要运行”。不要建议接收者关闭整个系统的安全防护。
- 普通聊天软件或邮箱可能拦截 EXE 附件或限制大小（本安装器仅约 2.5 MB，但不同平台规则不同）。最像常规软件下载的方式是发布到 Release 页面后发送链接。

## 方式二（备用）：一个完整离线安装包

> **`dist\Revoice-Lite-0.3.0-x64-Offline.exe`**
>
> 大小 **4,262,301,703 字节（约 3.97 GiB）**
>
> SHA-256 `f9266abec7f600d8d1a9f2274c6362e8e64a07a8ef68558004970e87a09987b0`

这是一个**单文件、完全离线**的安装器，所有程序与模型都已在 EXE 内。可以上传到支持数 GB 文件的网盘或对象存储后发送链接，也可以用足够大的存储介质交付。安装过程不需要网络。

在 Windows 10/11 x64 上运行后选择目录；目标盘需要约 **7.1 GiB** 可用空间，安装无需管理员权限。默认目录为 `%LOCALAPPDATA%\Programs\Revoice Lite`。可在 Windows“已安装的应用”中卸载；项目、声音和作品数据另行保存在用户数据目录，卸载不会删除这些个人数据。

GitHub Releases 的单个资产上限为 2 GiB，所以 3.97 GiB 的离线整包不放在 GitHub Release 资产里，而由维护者通过网盘等大文件渠道另行分发。在线安装器下载并还原出的整包与此离线 EXE **SHA-256 完全一致**。

## 当前发布状态（请先读）

- 公开仓库与 Release 已上线：[Revoice Lite v0.3.0](https://github.com/xiaojinyi1/Revoice-Lite/releases/tag/v0.3.0)。可以直接发送上表校验值的 `Online.exe`，或者把 [Release 页面](https://github.com/xiaojinyi1/Revoice-Lite/releases/tag/v0.3.0) 链接发给接收者，对方不需要再下载三个分片或模型。
- 三个真实资源分片、`release-manifest.json` 与在线安装器均以 Release 资产为准；离线整包约 3.97 GiB，超过 GitHub 单资产上限，未上传到 Release，需另行通过大文件存储分发。
- 若发布到其他仓库名或标签，必须重新运行 `prepare-online-release.ps1` 生成新的在线 EXE（其内部下载地址会随之改变），不要沿用上表旧哈希。只重新编译安装器时，应传入与 `release-manifest.json` 配对的 `-ManifestPath` 和新的 `-OutputPath`。

## 上线到 GitHub Releases：可执行步骤

以下命令从项目根目录 `<项目目录>` 运行，使用 Windows PowerShell 5.1 或 PowerShell 7。脚本文件均为 UTF-8 BOM，以兼容 Windows PowerShell 5.1 对中文字符串的解析。

### 1. 准备目标仓库

在 GitHub 创建公开仓库（建议初始化一个 README），或让发布脚本为当前令牌对应的个人账户创建。仓库只需要用于 Releases，不要求把源码或模型提交进 Git。

把下列变量改成实际的目标，并生成与仓库名绑定的在线安装器：

```powershell
$repo = "你的GitHub用户名/Revoice-Lite"  # 仅示例，请替换为真实仓库
powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop\scripts\prepare-online-release.ps1 `
  -Repository $repo -Tag v0.3.0
```

此命令读取 `dist\Revoice-Lite-0.3.0-x64-Offline.exe`，流式生成三个分片、整包/分片校验值和 `release-manifest.json`，再编译约 2.5 MB 的在线安装器到 `dist\github-release-v0.3.0`。分片较大，需要数分钟和足够的临时空间。实际生成的在线 EXE 哈希会随仓库地址变化，以新生成的 `SHA256SUMS.txt` 为准。如果继续用当前默认构建的 `xiaojinyi1/Revoice-Lite`，可省略此步。

### 2. 提供有发布权限的 GitHub 令牌

推荐使用仅授权目标仓库的细粒度令牌，至少允许仓库内容和发布相关操作；或使用经典令牌的 `public_repo`（私有仓库需要 `repo`）。不要把令牌写入源码或发给接收安装器的人。在当前终端会话临时设置：

```powershell
$env:GH_TOKEN = "<你的 GitHub Token>"  # 不要回显或提交到版本库
```

当前机器没有登录 `gh`，发布脚本直接调用 GitHub REST API 与系统自带的 `curl.exe`，不要求安装 Git 或 gh。令牌错误或无权限时脚本会报出 GitHub 的 HTTP 错误且不会继续上传。

### 3. 先校验，再发布

可先做不联网的演练。它会读取并核对每个资产的大小和 SHA-256，不上传任何内容：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop\scripts\publish-release.ps1 `
  -Repository $repo -Tag v0.3.0 -DryRun
```

正式发布。若仓库还不存在且需要脚本在当前令牌的个人账户下创建，可加 `-CreateRepository`：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop\scripts\publish-release.ps1 `
  -Repository $repo -Tag v0.3.0
```

脚本会：验证安装器清单里的仓库名/标签一致并核对全部资产哈希 → 创建或复用 GitHub Release（说明文字来自 [发布说明](../desktop/release/RELEASE_NOTES.md)，已有 Release 的说明也会同步更新）→ 通过 `curl.exe` 将在线 EXE、三个分片、清单与 `SHA256SUMS.txt` 逐个流式上传（单个均不超过 GitHub 2 GiB 限制）→ 远端大小与 GitHub 返回的 SHA-256 摘要都一致的资产跳过，内容变化的资产（例如新安装器和校验清单）才替换 → 最后读取 Release 资产列表核对并打印页面 URL。

上传约 3.97 GiB 可能需要较长时间，取决于上行带宽。中途断开可直接重跑：远端摘要一致的资产会跳过，未完成的资产会重新上传。若发布失败，检查令牌权限、仓库是否为空仓库（需先有初始提交）以及网络。上传成功后，**实际对外分享的是 `https://github.com/<repo>/releases/tag/v0.3.0` 页面或其中的 `Online.exe`**；离线整包另行通过网盘分发。发布动作会把资产公开给所有能访问该仓库的人，执行前请确认模型、依赖与素材的再分发许可。

## 校验

PowerShell：

```powershell
# 查看发布资产的全部分片/安装器校验值
Get-Content .\dist\github-release-v0.3.0\SHA256SUMS.txt

# 校验要发送的在线安装器
Get-FileHash -Algorithm SHA256 .\dist\github-release-v0.3.0\Revoice-Lite-0.3.0-x64-Online.exe

# 校验单文件离线整包
Get-FileHash -Algorithm SHA256 .\dist\Revoice-Lite-0.3.0-x64-Offline.exe
```

`dist\github-release-v0.3.0\release-manifest.json` 记录了完整资源包的预期大小与 SHA-256、每个分片的下载地址和对应哈希。重新构建或更换发布仓库后必须重新生成它，不能手动拼凑不完整的文件集合。

## 在线安装器的实现与验证范围

- 引导安装器 `desktop\installer\bootstrap` 使用 C# WinForms 安装界面，固定为 `online-direct` 构建时只嵌入三个分片所需的下载/校验/重组逻辑，不附带 3.97 GiB 归档，因此约 2.5 MB。三个真实分片和完整模型不在 EXE 内，由首次在线安装取回。
- 下载支持 HTTP Range 断点续传与校验失败重试；已验证下载中途断开后，从恢复点继续取回并最终安装。下载内容写入临时分片并逐个校验哈希，损坏的分片不会被送入安装步骤。
- 每次连接设置 20 秒响应超时、每次读取设置 40 秒空闲超时，避免服务器无响应时安装器永久卡住。最多五轮尝试在官方 Release 地址和备用加速源间轮换；某个源一旦成功，后续文件会优先使用它，不再为每个分片重复等待失效源。超时、HTTP 408/425/429/5xx、连接中断和响应长度异常均为可恢复错误，错误提示会建议保留缓存后重试。
- 正式构建的主地址来自 `release-manifest.json` 的 HTTPS 资产地址；`build-installer.ps1` 与 `prepare-online-release.ps1` 的 `-MirrorPrefixes` 参数可为每个主地址追加备用下载前缀，默认包含 `https://gh-proxy.com/`。传入自定义列表或 `-MirrorPrefixes @()` 可调整或关闭公共备用源。备用地址只改变传输路径，所有分片仍逐一校验内嵌 SHA-256，损坏或被替换的内容不会进入安装步骤。
- 本地镜像端到端测试实际启动生成的在线 EXE，指向同一套真实分片，确认三片分别校验、按序还原整包、整包 SHA-256 正确、解压并启动。故障测试确认了下载中断、缓存续传和重试路径；测试用回环 HTTP 地址仅通过 `-ManifestPath` 显式传入，正式发布清单要求每个主地址为 HTTPS。
- 重组后的归档与已真实验证过的离线归档 SHA-256 相同；公网实测从官方源超时切换到备用源后取回三片并通过全部哈希校验，安装出的独立 `RevoiceLite` 主窗口成功启动，日志显示 packaged 模式、后端 `engine_mode: "real"`，退出后子进程正常结束。
- 安装完成后的桌面应用、原生窗口、下载保存、数据位置和真实本地推理能力均沿用在下面列出的离线桌面端验证，不因安装来源不同而使用不同的程序内容。

## 数据与运行方式

| 路径 | 内容 |
|---|---|
| `%LOCALAPPDATA%\RevoiceLite\data` | 项目、声音、媒体、产物、数据库与备份 |
| `%LOCALAPPDATA%\RevoiceLite\desktop` | 窗口状态、桌面端缓存与日志 |
| `%LOCALAPPDATA%\RevoiceLite\downloads` | 未另选目录时的导出文件 |
| `%LOCALAPPDATA%\RevoiceLite\installer-cache\0.3.0\online` | 在线安装临时分片与还原包；成功后自动释放 |
| `%LOCALAPPDATA%\RevoiceLite\logs\installer-online.log` | 在线安装日志 |
| `%LOCALAPPDATA%\Programs\Revoice Lite` | 默认程序安装位置，可卸载 |

- 关闭窗口默认最小化到系统托盘，后台任务继续；托盘菜单可重新显示、打开数据目录或退出。
- 单实例运行，再次启动会唤醒已有窗口。
- 上传、参考音频和导出使用系统原生文件对话框。
- 界面进程禁用 Node 集成、启用上下文隔离，主进程只导航到本次启动的受保护本机回环地址，不调用系统浏览器。
- 部分受限 Windows 桌面会话无法初始化 Chromium 沙箱，因此快捷方式显式使用 `--no-sandbox`；上下文隔离、访问令牌与导航白名单仍启用。

## 本地能力与 API 边界

桌面端以 `real` 引擎和内联任务进程启动，模型与 ffmpeg 位于安装目录。以下能力完全在本机完成：项目管理、媒体导入、语音转写、声音库与授权、音色克隆试听、不启用翻译的逐段配音、文本转语音、时间轴适配、成片与字幕导出、规则质检、ASR 回听、备份与维护。

翻译、AI 语义质检、AI 内容-画面匹配等原本需要大语言模型的能力，仍要在“AI 服务商”填写自己的服务地址和密钥，不包含在安装包内，也不会把规则结果冒充 AI 结果。真实本地引擎的输出质量、速度取决于机器硬件；本包未声明能在任何低显存电脑上实时运行。

## 本版实际验证

离线成品验收使用隔离目录，不改动日常项目数据。

| 项目 | 实测结果 |
|---|---|
| 离线整包大小与哈希 | 4,262,301,703 字节；SHA-256 见上表与 `dist\SHA256SUMS.txt` |
| 静默离线安装到隔离目录 | 退出码 0；安装日志记录成功并启动独立桌面窗口 |
| 隔离目录启动 | 独立 `RevoiceLite` 桌面进程，`/api/meta` 返回 `engine_mode: "real"`，退出后子进程正常结束；窗口截图见 `.tmp\desktop-smoke\installed-renderer.png` |
| 最终精简运行时的 ASR | faster-whisper 使用 CUDA、float16 成功转写 10 秒中文样本，输出两段对应文本；冷启动转写约 25 秒 |
| 最终精简运行时的 TTS | Qwen3-TTS 加载到 `cuda:0` 成功克隆参考声音并输出 8 秒、24 kHz、单声道 WAV（384,078 字节）；模型加载约 14.5 秒，随后合成约 38.4 秒 |
| 在线安装器故障回归 | 本地回环真实分片端到端与断点恢复测试通过；另验证了官方源无响应时单次连接在 20 秒后超时，重试不会永久卡住 |
| 新版安装器公网实测 | 官方 GitHub 地址 20 秒超时后自动切换备用源；三个分片分别校验、重组整包并校验、解压安装成功，退出码 0，全过程 972.4 秒（约 16 分 12 秒）；日志见 `.tmp\github-e2e\install-v3.log` |
| 发布资产复核 | GitHub API 返回的六个远端资产 SHA-256 摘要均与本地一致；独立下载的新版在线安装器与本地 SHA-256 相同（`1d39fcbb…b0185a90`） |
| 在线安装产物 | 含 Faster-Whisper、Qwen3-TTS、ffmpeg 与 Electron；从公网安装出的隔离目录启动独立桌面端，后端 packaged、`engine_mode: "real"`，退出码 0 |
| 回归测试 | 前端 76 项通过；后端单元测试通过；桌面端 5 项通过；重建后的安装器/发布脚本语法、发布 DryRun 与发布后资产摘要核对通过 |

实测环境为带 RTX 5050 Laptop GPU 的本机 Windows。短句冷启动合成接近 40 秒是这台机器上的真实表现；CPU 或更低显存的机器会更慢，长文本也会更耗时。安装包**未包含**商业代码签名、自动更新服务或第三方素材再分发授权审查；公共加速源为第三方服务，其速度与可用性不受本项目保证。若对外发布，请先确认模型与依赖许可证、分发渠道的大文件限制，并自行完成代码签名。

## 维护者信息

- 前端构建：`node .\frontend\build.mjs`；桌面壳位于 `desktop\src`，打包入口为 `desktop\scripts\pack-desktop.cjs`。
- 桌面源文件、运行时与模型准备好后，由 `desktop\scripts\stage-runtime.py` 写入桌面暂存目录；本次发行版本对暂存目录中的缓存、重复编译器、诊断库和非必要 CUDA 组件做了精简，因此不要假设直接重新运行脚本就会得到相同体积。
- 离线直装由 `desktop\installer\bootstrap` 下的安装 UI 与引擎源码编译，`desktop\installer\build-installer.ps1 -Mode offline-direct -AppendArchivePath <完整应用归档.7z>` 把归档直接附加到安装入口；归档保持 `.7z` 的 LZMA2 压缩以将总大小控制在 4 GiB 以内。
- 在线直装由 `prepare-online-release.ps1 -Repository owner/repo -Tag v0.3.0` 构建，安装器为 `online-direct` 模式，不内嵌大归档；它读取相邻的 manifest 获取 GitHub Release 资产 URL 与校验值。`publish-release.ps1` 只负责发布；它不会修改安装器内的仓库绑定。只更新安装器二进制时，应保留原清单和分片，重新运行 `desktop\installer\build-installer.ps1 -Mode online-direct -ManifestPath <清单路径> -OutputPath <输出路径>`，并同步更新发布页的 `SHA256SUMS.txt` 与对外提供的校验值。
- 安装与在线发布脚本位于 `desktop\scripts`；安装 UI、下载/缓存/重组/安装引擎位于 `desktop\installer\bootstrap`；发布说明位于 `desktop\release\RELEASE_NOTES.md`；桌面端测试位于 `desktop\test`。
