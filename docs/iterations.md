# 实现迭代与缺陷记录

本文件记录从需求分析到验收准备的迭代、设计取舍、缺陷和修复。原始方案 `Revoice-Lite-实施方案.md` 为只读依据，未改动。

## 迭代 0：需求、范围与假设

- 读取根方案与现有工作区，确认目标为本地优先的 Windows 语音生产工作台：项目/媒体、转写与版本历史、编辑与字幕导出、翻译、声音库与 TTS、配音快照、质检规则/ASR/AI、三语前端、任务中心、Provider 密钥隔离、备份与维护。
- 建立 `docs/requirements-analysis.md`，将阶段 0–10 的验收要求映射为可实现的模块和检查项。
- 由于工作区缺少方案所述的其他设计文档，以根方案作为唯一依据；创建 `docs/assumptions.md` 记录受影响范围与合理假设。
- 阶段 0 真实 GPU/模型许可证无法验证，明确保持未关闭，后续用 ADR 记录，不伪造通过。

## 迭代 1：后端基础、数据与媒体链路

- 实现配置、数据目录、SQLite WAL 数据库和显式迁移 v1–v4；新增 `schema_migrations`、迁移前备份、`SCHEMA_TOO_NEW` 保护。
- 实现 `Database.migrate` 幂等逻辑：无待执行迁移时不写文件；升级已有数据库时，每个待执行迁移前先在 `backups/` 创建 `pre_migration_v<from>_<time>_<id>.db`。
- 实现 `AppContext`、媒体上传、去重、ffmpeg 探测/转码/封面/音频切片和路径安全校验；提供媒体源文件下载。
- 实现项目 CRUD、导入任务、删除确认；删除项目时先验证无活动任务，提交后清理项目目录、数据库级联记录及关联质检证据目录。
- 实现异步任务表、任务事件、执行器、取消/重试/中断恢复和任务 API。
- 设计决策：使用 `imageio-ffmpeg` 内置二进制，不依赖系统 ffmpeg/ffprobe；原因见 `docs/adr/0001-stage0-gate.md` 的环境背景。

## 迭代 2：转写、修订与字幕

- 实现转写版本、当前版本唯一约束、历史版本只读、分段 PATCH 与 `expected_revision` 冲突检测。
- 每次编辑写入 `segment_revisions`（源文/译文新旧值、来源 manual/translation、revision 号）；支持按项目或分段查询修订历史。
- 实现 SRT/VTT/TXT 字幕导出，可指定源文/译文内容与历史 `version_id`，产物落盘并记录元数据与 SHA-256 校验。
- 修复/加固：删除媒体或项目前检查活动任务，避免文件与任务并发；转写历史版本拒绝编辑并返回 `HISTORY_READONLY`。

## 迭代 3：声音库与逐段 TTS

- 实现声音库创建（同意声明必需、参考音频 3–30 秒、非静音、转 24 kHz 单声道 WAV）、试听、文本元数据更新和软删除；软删除后历史音频保留、新任务拒绝。
- 实现逐段 TTS：按声音、文本、语言、参考文本参数与引擎指纹生成缓存键；支持 `force` 强制生成新条目而不覆盖旧音频；记录完整 generation 历史和 `cache_hit`/`force`。
- 实现整轨组装与 `TTS_NOT_GENERATED` 缺失分段提示；生成音频 SHA-256 校验；无效缓存条目在重新生成时被标记/替换。
- 修复/加固：TTS 缓存校验失败时不复用损坏文件；软删除声音不能用于新合成，但历史片段仍可下载。

## 迭代 4：Provider、翻译、配音与质检

- 实现 Provider CRUD、软删除、角色绑定和 `openai_responses` / `openai_chat` / `custom_http` 三种协议；API Key 写系统密钥库，不回显；额外请求头只写不读；角色/协议不匹配返回明确错误。
- 软删除 Provider 时**保留角色绑定**，不再随删除级联移除；绑定查询返回 `valid=false`，下一次使用报 `PROVIDER_BINDING_INVALID`，直到重新绑定或显式解绑。这是为避免静默丢失角色配置的修复。
- 实现翻译任务：默认只补缺、可选覆盖；每批 25 段；响应必须覆盖全部 ID 且无未知/重复/空译文；批次全部成功后在同一事务中检查当前版本与分段 revision 再写入，失败不覆盖既有译文。
- 实现配音：要求当前转写和带音视频轨的视频媒体；按时间槽适配音频、最大倍速 1.5、超长截断并记录警告；画面流直拷封装 MP4，保存快照、字幕和音轨产物；可自动入队质检任务。
- 实现质检：本地规则（段范围/重叠/空文本/未翻译/未渲染/音频缺失无效/截断/时长溢出）+ ASR 回听相似度；按能力位与请求开关决定是否发送图片/音频证据；未配置、能力关闭、无证据、抽取失败、AI 失败都显式降级并保留规则结果。
- 实现 AI 质检协议 `revoice-quality-v1`：图片/音频 base64 证据、manifest、隐私记录、降级清单、报告 JSON/Markdown 与“清理证据但保留判定”的接口。
- 修复：Provider 密钥和额外请求头在测试中断言不出现在 API 响应、数据库错误信息或日志；修复清理质量证据时同步更新报告文件与 artifact 哈希。

## 迭代 5：三语前端

- 在离线环境中放弃 Vite，采用零依赖原生 ES Modules + CSS（详见 ADR 0002）。
- 实现前端核心：hash 路由、状态订阅、API 客户端（统一错误信封解析）、任务轮询、toast、i18n、UI 帮助函数与工具函数。
- 实现页面：项目列表、项目详情（媒体/转写/翻译/配音/质检/匹配/产物七个标签模块）、声音库、Provider、任务中心、设置、数据管理、404。
- 项目页子模块：媒体上传/预览/删除/转写；版本切换、分段编辑/修订/逐段 TTS/生成历史/整轨；翻译绑定与补缺/覆盖；配音表单、隐私提示、快照分段/警告/音频；质检报告/规则/ASR/AI/证据/清理；AI 匹配报告/维度/逐段/本地检查/证据清理/语音播放；字幕导出/产物下载。
- 数据管理页：数据库/全量备份任务、校验、下载、确认删除；维护状态、活动任务保护、确认复选框、五类维护操作；只展示离线恢复命令，不提供在线恢复。
- 三语：`zh-CN`、`en`、`ja` 资源键集合强制一致；所有界面标签、状态、错误码、质检规则/降级提示均通过 `t()`/`localizeError()`；切换语言写后端 settings 并同步 `localStorage`，即时重渲染。
- 修复 i18n 缺口：扫描发现并补齐 36 个键（`tts.*`、`transcript.noChanges`、`media.deleteQueued`、`media.deleted`、`quality.noSegments`/`noAiIssues`/`finished`、`data.backupFinished` 及动态的 engine/worker 模式键等）；`tts.generated`/`tts.regenerated` 徽章逻辑区分缓存/强制重生成。
- 构建修复：`frontend/build.mjs` 原先 `fs.cpSync` 在当前 Windows/Node 24 环境中静默以退出码 127 结束，导致静态目录为空；改为手工递归复制并校验入口，构建成功。`build-info.json` 增加 `version: "0.2.0"`。
- 测试修复：`node --test tests/` 在当前 Node 版本下因目录解析失败，改为 `node --test`；37 项前端测试全部通过。

## 迭代 6：自动化测试与后端缺陷修复

- 后端测试从 9 项扩展到 19 项（含新增迁移测试 2 项），覆盖完整媒体链路、转写/历史只读/字幕、声音与 TTS 缓存/强制/历史、Provider 密钥隔离与绑定失效、项目删除清理、翻译补缺/覆盖/非法响应不落库、多模态质检与清理/降级、任务取消/重试/中断恢复、调度并发/项目串行/GPU 限制、备份校验/下载/删除/离线恢复、维护操作/确认/活动任务阻断、CLI 与静态托管。
- 发现并修复真实 bug：`src/revoice_lite/services/backups.py::_bundle_file_list` 把 `(path, rel)` 顺序写反，full 包 manifest 生成时对字符串调用 `.stat()` 抛 `AttributeError`，导致全量备份失败。修复为 `(rel, path)`，并新增测试验证 manifest、zip 成员、校验和恢复。
- 测试适配记录：任务取消/重试 API 返回 `{task}` 包装；不可取消/重试为 409；`Settings` 是 frozen dataclass，测试通过 `dataclasses.replace` 构造新上下文；Windows 长路径导致恢复测试临时目录清理失败，改用短前缀临时目录；SQLite 连接统一在测试中关闭，避免 Windows 文件占用。
- 迁移测试：新增 `tests/test_migrations.py`，验证已有 v2 数据库升级到最新时创建迁移前备份、升级后可重复初始化不产生额外备份，以及数据库版本高于应用支持版本时报 `SCHEMA_TOO_NEW`。
- 初轮失败修正（均记录在测试迭代中）：翻译非法响应用例原先错误使用 PATCH 前 revision 断言，改为基线+1；质量 AI 异常的实际错误码是 `AI_REQUEST_FAILED`，断言改为兼容 `AI_FAILED`/`AI_REQUEST_FAILED`/`PROVIDER_BINDING_INVALID`/`AI_RESPONSE_INVALID`。
- 测试约束：所有测试使用 fake 引擎、`imageio-ffmpeg` 真实媒体链路、内存 keyring 替换；不访问真实系统凭据库、不访问外部网络、不写系统临时数据目录。

## 迭代 7：文档、清理与最终验证

- 完成 `README.md`（功能、环境、命令、配置、数据目录、AI/隐私、前端开发、测试、结构、限制、文档索引）。
- 编写 API 与质检协议契约 `docs/api-contract.md`、实现迭代（本文件）、验收清单与 ADR。
- 更新 `docs/assumptions.md` 中过时的 uv/Python 3.12/Vite 假设为实际环境（Python 3.13.9、无 .venv、原生 ES Modules）。
- 清理根目录临时项（`nul`、pip-* 临时目录、`.pytest_cache`、测试生成的 `data/`）及一次性脚本。
- 最终验证包含：pytest 全量、Node 前端测试、`frontend/build.mjs` 构建、CLI `init/check/doctor/backup/verify/restore`、静态托管和人工验收待办核对。

## 迭代 8：真实浏览器冒烟与前端阻断缺陷修复

- 使用临时数据目录在 `127.0.0.1:8766` 启动服务，通过 Chrome DevTools Protocol 驱动无头 Chrome 进行真实页面冒烟。首轮发现应用完全空白：`app.js` 静态导入的 `pages/projects.js` 在非 async 的点击回调中使用了 `await api.deleteProject(...)`，模块解析直接抛 `Uncaught SyntaxError: Unexpected reserved word`，导致整页无法启动。将 `onClick` 改为 `async` 后修复。
- 清除旧缓存并用全新浏览器配置复测，发现第二个启动阻断：`project-media.js` 从 `../utils.js` 导入不存在的 `shortIdentifier`（该函数实际由 `../ui.js` 导出），浏览器报 `The requested module '../utils.js' does not provide an export named 'shortIdentifier'`；`project-artifacts.js`、`project-dub.js`、`project-quality.js` 存在同一错误。已统一改为从 `../ui.js` 导入。
- 新增结构测试防回归：对 `frontend/src` 下每个 `.js` 运行 `node --check` 验证语法；解析全部相对 ES Module 导入并核验目标文件实际导出的命名/默认符号。测试数由 37 增至 39。
- 第二轮真实浏览器冒烟通过：全部顶层路由（项目/声音库/AI 服务商/任务中心/设置/数据与备份）可渲染；通过界面新建项目并进入详情页；当时的六个项目标签（媒体/转写/翻译/配音/质检/产物）无控制台异常；语言在中文与英文之间切换生效；通过输入精确项目名确认删除项目成功；全程无未捕获异常。加入匹配页签后的最终复测见迭代 9 与“当前验证基线”。
- 教训：仅做静态键扫描或 Node 单测不足以证明浏览器能启动应用；对静态导入和 async 回调必须进行真实模块加载验证。`node --check` 只检查语法，不能发现命名导入缺失，因此项目新增了导入/导出解析测试。
- 收尾清理：一次性浏览器探测/操作脚本、临时服务与浏览器进程、临时数据目录、`.pytest_cache` 和 Python 缓存均已删除；验证结果与排查过程保存在本文件，保留的后端测试和前端结构测试可重复执行。

## 迭代 9：AI 内容-画面匹配

- 需求：用户要求在既有质检之外新增独立的“内容-视频匹配”能力，输入文本或由文本生成的语音与视频，判断语音内容与视频画面/时间轴是否匹配，并明确边界、输入输出、匹配维度、评价标准、结果格式与实现方案；结果需包含匹配度、置信度、不匹配片段及原因。
- 设计：新增 `docs/superpowers/specs/2026-12-16-ai-match-design.md`。选择独立报告流水线而不是复用质检：独立 `match` 任务类型、Provider 角色、数据库表、API、项目页签和报告产物，避免匹配结论污染质检判定，也避免与配音快照强绑定。
- 数据层：迁移 v5 重建 `role_bindings` 与 `tasks` 的 CHECK 约束以允许 `match`，新增 `match_reports` 表与索引。为避免重建被外键引用的 `tasks` 表时触发级联/约束错误，`Migration` 新增 `foreign_keys_off`，迁移期间临时关闭外键、提交前执行 `PRAGMA foreign_key_check`、结束后恢复，并沿用迁移前备份。
- 配置与错误：`match_max_images`（默认 6，0–24）、`match_max_audio_clips`（默认 4，0–12）、`match_pass_threshold`（0.75）、`match_mismatch_threshold`（0.45）及对应 `REVOICE_MATCH_*` 环境变量；新增 `NO_MATCH_PROVIDER`、`MATCH_TEXT_REQUIRED`、`MATCH_TEXT_TOO_LONG`、`MATCH_REPORT_NOT_FOUND`、`MATCH_AUDIO_NOT_FOUND`。
- AI 协议：新增 `match` Provider 角色（支持三种协议）和严格响应解析 `parse_match_response`：四维只允许 `semantic/timing/visual/audio`，必需维度由实际发送证据决定；分数/置信度必须是 `0..1` 有限数字；分段必须精确覆盖输入 ID；非 `match` 分段必须有具体类别和原因。`custom_http` 匹配请求使用 `revoice-match-v1`，仅在实际有帧/音频证据时附加 `protocol`、`modalities`、`evidence`。
- 匹配服务：`src/revoice_lite/services/match.py` 支持当前转写分段、纯文本切分（最多 20000 字符/100 段）和可选声音逐段 TTS；生成 `transcription` / `estimated` / `tts` 三种时间轴，不做自动变速或对齐。本地检查包括空文本、越界起点、跨越结尾和 TTS 语音明显提前结束；不依赖 AI。
- 评分：服务端按 `semantic 0.40 / timing 0.25 / visual 0.20 / audio 0.15` 对实际参与维度归一化加权，`match_score` 三位小数；置信度 = 维度置信度加权 × 证据因子（无画面帧 0.35；请求音频但无片段 0.75；其余 1.0），阈值判定 `match/partial/mismatch`；`mismatches` 按输入顺序输出并带 `fail/warn` 严重级别；报告公开权重与阈值。
- 降级：无 Provider、Provider 能力缺失、请求关闭、未生成证据、抽取失败、AI 请求/解析失败均可解释；无 Provider 或 AI 失败时仍保存本地检查与报告，但结论为空、置信度为 0、状态为 `degraded`，不写入部分 AI 结论。Provider 绑定失效沿用既有 `PROVIDER_BINDING_INVALID`。
- 证据与报告：均匀抽帧（默认 6/硬上限 24），从完整 TTS 中抽取不超过上限的短片段（默认 4/硬上限 12，单段 ≤12 秒）发送；完整分段 TTS 保存在 `projects/<pid>/match/<rid>/evidence/` 供报告详情播放，未经抽样不会发送。报告 JSON/Markdown 注册为 `match_report_json` / `match_report_md` 产物；支持清理证据并同步 JSON 产物哈希、清理后语音端点返回 `MATCH_AUDIO_NOT_FOUND`。
- 生命周期集成：`delete_media` 删除媒体时同步清理该媒体的 match 报告目录（数据库行随媒体级联删除）；维护的孤儿文件引用集合纳入匹配证据文件，避免 `cleanup_orphans` 误删；`delete_project` 随项目目录整体清理。
- API/调度：新增匹配报告端点（列表/最新/详情/清理证据/语音播放）与 202 任务提交；`match` 加入 `TASK_TYPES` 与 GPU 类型集合，自动继承项目串行、GPU 并发、取消/重试与任务事件。`/latest` 注册在动态报告路由之前。
- 前端：项目页新增 `match` 页签（质量之后、产物之前），提供视频/内容来源/文本/声音/语言/参考文本/关注点/模态开关/隐私告知表单，以及匹配度、置信度、维度卡、逐段判定、不匹配片段、本地检查、降级、证据清理、语音播放与 JSON/MD 下载；Provider 页增加 `match` 角色绑定与能力提示；三语补齐 match 文案。
- 测试：新增 `tests/test_match.py`（5 项）覆盖 TTS 成功/不匹配/语音播放/清证据/报告产物/维护保留、无 Provider 降级与 API 校验、AI 异常与能力降级、`custom_http` 协议、Provider 软删除/重绑/媒体删除清理；后端测试由 19 增至 24 项。前端测试保持 39 项，新增 match API 路径、页签渲染器与 locale 动态组检查。
- 前端缺陷修复：`project-match.js` 使用 `projectHash` 但漏掉从 `core.js` 导入，会导致运行时 ReferenceError，已补导入；首次补齐 match 页时三语共缺 80 个字面量 key 及 `providers.matchHint` 等，新增 127 个键并更新 i18n 动态组与结构测试页签清单，避免只通过表面测试。
- 验证范围：自动化使用 stub AI Provider 与 fake TTS；真实多模态 Provider 的匹配效果、延迟、配额与真实 GPU 引擎仍属于人工验收，测试不宣称真实模型评分有效。
- 最终浏览器冒烟：在临时数据目录启动服务，上传真实 MP4，以纯文本来源、无 Provider 绑定提交匹配，生成 `degraded` 报告；无头 Chrome 通过 CDP 打开项目 `match` 标签，核对匹配标题、报告/降级/未配置 AI/匹配度/置信度、维度/分段/本地检查/证据区块渲染，并完成 en 与 zh-CN 切换；全程无未捕获异常与控制台错误。该冒烟未覆盖真实媒体上传交互、下载和人工视觉检查。

## 迭代 10：服务商官方协议/模型预设与多角色绑定

- 需求：用户希望同一个服务商可绑定多个功能，并提供常见服务商预设与基本选项，使其通常只需填写 API Key 即可使用；随后要求预设的协议与模型不能过于粗糙，应按各服务商官网列出支持的协议与主流模型选项。
- 设计：新增 `docs/superpowers/specs/2026-12-16-provider-presets-design.md`（修订 2，已获用户确认），采用“内置预设目录 + 服务商实例多角色复选框”，不采用配置集/profile 整组切换。9 个预设（openai/deepseek/qwen/kimi/gemini/zhipu/siliconflow/openrouter/ollama）为代码内静态数据，按官方文档核对协议、各协议 Base URL、主流模型与能力（核对日期 2026-12-16）；不新增数据库迁移，不保存预设来源，不动态拉取模型。每个角色同一时间仍只绑定一个 Provider。
- 后端：新增 `src/revoice_lite/provider_presets.py`，通过 `GET /api/providers/presets` 返回安全字段目录（含按协议的 `base_url`、模型能力、来源与 note），路由注册在 `/api/providers/{provider_id}` 之前；`services/providers.py` 新增 `list_presets()` 与原子 `set_provider_roles(conn, provider_id, roles)`，实现 `PUT /api/providers/{provider_id}/roles` 的整组替换、跨 Provider 切换、空数组解绑、重复/未知角色校验、翻译协议限制与 404/409，失败时不部分写入；旧单角色接口与软删除保留失效绑定的语义不变。
- 前端：新增 `src/provider-presets.js` 纯函数（协议过滤、模型回退、能力默认、角色集合与切换计算）及 API 方法；`pages/providers.js` 增加预设卡片、协议/模型两级联动表单、默认折叠的高级选项、预设 API Key 前端必填拦截、能力联动与自定义模型、每卡片三角色复选框、三角色绑定概览、切换确认、删除影响提示、已删除/失效绑定展示；修复 `loadBindings` 失败回退漏掉 `match` 的旧问题；三语补齐新键并新增失效短标签 `providers.invalid`。
- 测试：后端新增预设目录与批量角色测试 3 项，总数由 24 增至 27；前端新增纯函数/API 测试，总数由 39 增至 43；i18n 扫描 606 个字面量 key 全部命中，三语各 943 个 key。浏览器冒烟在临时数据目录与临时密钥库服务名下用无头 Chrome（CDP）执行 50 项检查：9 预设卡片、Ollama 无 Key 添加、OpenAI 空 Key 拦截与密钥不回显、智谱两协议 Base URL/模型过滤/能力/自定义模型联动、同一 Provider 三角色绑定、第二 Provider 切换确认、解绑、删除后绑定失效与接管、已删除禁用、三语切换；全部通过，0 未捕获异常、0 控制台错误。
- 文档与清理：更新 README、API 契约、假设与验收清单；删除调研临时脚本 `scripts/tmp_fetch_page.py`；临时服务、数据目录、隔离密钥库凭据与 Chrome profile 均已清理。
- 边界：预设目录为静态快照（核对日期 2026-12-16），不验证真实连通性；OpenAI、Gemini 等部分官方文档在本机抓取受限，无法确认的能力保守关闭；Gemini 使用 API Key 的 OpenAI Chat Completions 入口，不包含 Cloud/Vertex OAuth；通义千问默认北京旧域名，其他地域/业务空间需修改 Base URL；`audio` 能力只在当前 `input_audio` WAV base64 路径可用时默认开启。真实厂商 API 连通性、真实协议请求与多模态效果留人工验收，自动化测试和冒烟未发起任何真实厂商调用。

## 迭代 11：统一添加服务商与功能页绑定选择器

- 需求：用户要求把占用空间的内置服务商预设区与“添加自定义服务商”合并成统一的“添加服务商”入口，并把功能绑定选择移到对应的功能页面（m07057）；用户确认绑定全局共享（m07078），添加入口采用“先选预设、再进表单”的两步方案（m07104），并确认设计（m07124）。
- 设计：新增 `docs/superpowers/specs/2026-12-16-provider-add-flow-and-binding-placement-design.md`，取代旧设计中的服务商页预设大区块、绑定概览和角色复选框；预设目录、协议/模型/能力、API Key 规则、后端接口和软删除失效语义不变。每个功能同一时间仍只绑定一个服务商，绑定全局共用，不做项目级绑定。
- 前端（仅前端）：`pages/providers.js` 改为单一“添加服务商”两步流程——页内选择面板显示 9 个精简预设（名称、协议缩写徽章、默认模型）和自定义入口，选定后复用现有表单；移除绑定概览、卡片角色复选框与角色批量切换逻辑；删除带绑定服务商前实时只读查询绑定并列出受影响功能。新增 `src/binding-selector.js` 纯函数（协议/删除过滤、状态与选项、立即绑定/解绑）；翻译、质检、匹配页新增各自的“当前服务商”选择器、全局共享提示、失效禁用项、未绑定状态与“无可用服务商时才显示”的添加入口；切换绑定只重绘绑定卡，不清空表单；翻译只列 OpenAI 兼容协议且没有“不使用 AI”，质检/匹配含全部未删除服务商和“不使用 AI”；配音页提示只指向本项目的翻译页。三语同步新增文案。
- 后端与依赖：不改后端、API、数据库结构或依赖；`docs/api-contract.md` 不变。
- 测试：后端保持 27 项通过；前端新增绑定选择器、服务商页和功能页结构测试，总数由 43 增至 57（计划预期 53，实际多出 4 个 Task 3/4 源码守卫断言）；`npm run build` 成功；i18n 扫描 600 个字面量 key 全部命中，三语各 955 个 key 且键集合一致。
- 浏览器冒烟：在临时数据目录与临时密钥库服务名下，无头 Chrome（Node 24 CDP）执行 10 个流程共 **213 项检查全部通过**：服务商页布局与紧凑两步选择、Ollama、OpenAI 与自定义服务商的添加、智谱 Chat↔Responses 模型与 Base URL/能力/自定义模型联动、翻译协议过滤与全局提示/表单保留/提交状态、删除后失效与改绑恢复、删除守卫与多角色确认、质检/匹配“不使用 AI”与表单保留/能力徽章、仅 `/api/providers` 失败时的降级展示、配音页无服务商页链接及三语切换；0 未捕获异常、0 控制台错误。桌面与 390px 窄屏截图检查无页面级横向溢出。临时服务、数据、profile、脚本与隔离密钥库凭据均已清理。
- 边界：真实厂商 API Key、真实协议/任务、多模态效果与完整人工视觉/无障碍检查仍为人工验收事项；自动化与冒烟未发起真实厂商调用。

## 迭代 12：独立文本转语音

- 需求：用户要求增加“直接输入文本、选择克隆声音、生成并下载音频”的能力（原始需求 m09079），不再局限于项目内逐段 TTS。方案权衡中，用户确认采用顶层独立功能页（方案 A，m09158），并在设计评审后确认该顶层方案（m09224）：不改造逐段 TTS、不要求创建项目/上传视频/转写，独立文本转语音作为全局工具复用声音库、任务中心、备份与三语框架。设计见 `specs/2026-12-17-standalone-text-to-speech-design.md`（内部设计记录，未单独公开），实施计划见 `plans/2026-12-17-standalone-text-to-speech.md`（内部实施计划，未单独公开）。
- 范围与假设：单次文本 1–10,000 个 Unicode 码位（按码位而非字节/UTF-16 码元，首尾空白去除、换行归一化后校验）；超过 400 码位的文本按句末标点与换行切分，长句软切到逗号/顿号/分号/冒号/空白处，必要时按 400 码位硬切，相邻小片段按顺序以单个换行符合并到 ≤400 码位。每块用同一克隆声音与语言逐块合成；引擎输出的每块须经 `ensure_canonical_wav` 校验为 24 kHz 单声道 16-bit PCM WAV 且时长大于 0，不合格则以 `ENGINE_UNAVAILABLE` 失败（不做重采样修复）；相邻有效块之间插入固定 150 ms 静音，流式拼接为单个成品 WAV。重复提交相同文本生成新记录与新文件，不做内容缓存；不支持 SSML、语速/音高/情绪参数、逐次覆盖声音语言、流式播放、MP3 转码、批量多文件或历史编辑/删除/分页。详见 [API 契约的独立文本转语音章节](api-contract.md#独立文本转语音迭代-12) 与 [假设 I](assumptions.md#i-独立文本转语音迭代-12)。
- 数据库与后端：迁移 v6 新增 `speech_generations` 表（记录文本、声音 ID、声音名/语言快照、块数、MIME、大小、SHA-256、时长、采样率、声道、任务 ID 等）并把 `speech` 纳入任务类型，旧库升级前照常自动备份。新增 `services/speech.py`（`validate_speech_text`、`split_speech_text`、`concat_wav_chunks`、`generate_speech` 与历史/音频读取校验）并接入 `tasks.py` 调度：`speech` 属于 GPU 类型、`project_id=null`，支持进度（分块合成到约 90、拼接 95、完成 100）、取消、重试与中断恢复；仅成功任务写历史与落盘 `data/speech/<generation_id>.wav`，失败/取消清理临时目录且不产生记录；引擎异常或返回空/非法/格式不一致音频记为 `ENGINE_UNAVAILABLE`。
- API：`POST /api/speech/generations` 校验 `voice_id`（存在且活跃）与 `text` 后返回 `202 {"task": ...}`；`GET /api/speech/generations?limit=50` 返回最近成功历史（新到旧，`limit` 1–200，默认 50，最多 200 条）；`GET /api/speech/generations/{id}/audio` 校验路径、大小与 SHA-256 后内联返回 WAV，缺失/被篡改返回 `SPEECH_AUDIO_NOT_FOUND`，记录不存在返回 `SPEECH_GENERATION_NOT_FOUND`。新增 400 `SPEECH_TEXT_REQUIRED`（缺失/非字符串/纯空白）与 400 `SPEECH_TEXT_TOO_LONG`（超过 10,000 码位），沿用 `VALIDATION_ERROR`、`VOICE_NOT_FOUND`、409 `VOICE_DELETED`、`ENGINE_UNAVAILABLE`；`/api/meta` 新增 `speech_max_chars=10000`。软删除声音只禁止新建/执行新任务，历史快照（声音名、语言等）、试听与下载不依赖声音仍活跃。全量备份包新增 `speech/` 并在 manifest 中列出，恢复后历史与音频一并可用；数据库备份只含元数据/历史（含 `speech_generations`）不含 WAV；旧全量包仍可恢复；维护孤儿扫描不清理 `speech/`。
- 前端：新增顶层“文本转语音”页面（`#/speech`，路由与导航位于声音库之后）`frontend/src/pages/speech.js` 与纯函数 `frontend/src/speech-utils.js`（`speechCharCount`、`speechFormState`、`speechHistoryPreview`）；页面加载活跃声音与历史，实现声音选择、文本输入与按码位计数/10,000 上限提示、无可用声音时的禁用与前往声音库提示、提交时禁用表单防重复点击、任务轮询与排队/完成/失败提示、历史卡片（声音名快照、语言徽章、200 码位预览与展开全文、`<audio controls>`、下载 WAV 锚点）以及三语（zh-CN/en/ja）文案与错误本地化；窄屏与桌面布局均通过隔离冒烟截图人工检查。同步更新 `api.js`、`core.js`、结构/路由测试与三语资源。
- 自动化验证（最终复跑实际输出）：后端 `python -m pytest -q -p no:cacheprovider` 全通过（因 `pyproject.toml` 的 `addopts = "-q"` 与命令行 `-q` 叠加不打印汇总行，随后以 `python -m pytest -o addopts="" -q -p no:cacheprovider` 复跑观察到 **66 passed, 1 warning**；1 条为既有 Starlette/httpx 弃用告警，退出码 0；较迭代 11 的 27 项新增 `tests/test_speech.py` 38 项与 v6 迁移测试 1 项）；前端 `cd frontend && npm test` → **76 passed**（`tests 76 / pass 76 / fail 0`，含 `speech-utils.test.mjs` 10 项与 `speech-page.test.mjs` 8 项）；`cd frontend && npm run build` → 成功，`src/revoice_lite/static/` 由当前源码重新生成；`cd frontend && node scripts/check-i18n-usage.mjs` → **621 个字面量 key 全部命中、English 982 个 key**，三语各 982 个 key 且键集合一致、无缺失。
- 浏览器冒烟（隔离假引擎）：在临时数据目录（`schema_version=6`）、临时 Chrome profile、`REVOICE_ENGINE_MODE=fake`、`REVOICE_WORKER_MODE=inline`、无头 Chrome 159 下执行独立文本转语音全流程，最终干净运行 **161/161 项断言全部通过**，0 未捕获异常、0 控制台错误、0 日志错误、0 网络加载失败。覆盖页面初始态与字数计数、10,001 码位超限提示与恢复、500 码位中文（两句各 250 码位）2 块合成的排队/防重复提交/任务进度（5→47→90→95→100）、历史卡片与下载、刷新持久化、English→Japanese→中文三语切换、1440×1000 桌面与 390×844 窄屏布局、软删除后表单禁用/警告/409 `VOICE_DELETED` 且历史与音频仍可读取。关键观测：该 500 码位中文样例 `chunk_count=2`、成品 `duration_ms=18150`（2 个 9000 ms 块 + 150 ms 静音）、`size_bytes=871244`、`audio/wav`、24 kHz 单声道 16-bit PCM，音频 HTTP 200 且 `RIFF/WAVE`、字节数与 SHA-256 与记录一致；下载名 `revoice-speech-dd44bc29.wav`。桌面与窄屏截图（含删除后状态）检查无横向溢出、无文字裁切后即删除；隔离服务、Chrome、临时脚本/日志/截图与临时密钥库服务名已清理，真实 `data/` 未被触碰。详细证据见 `.superpowers/sdd/2026-12-17-standalone-text-to-speech/reports/task-7-report.md`。
- 边界与人工待办：上述自动化与冒烟仅使用确定性 fake 引擎，未验证真实 Qwen3-TTS，也未进行真实可听播放/下载。真实 Qwen3-TTS 在中文/英文/日文下的可听性、音色相似度与背景噪声，超过 400 码位长文本的块接缝自然度，真实浏览器试听/下载，真实 GPU 下的进度推进/取消/重试/耗时，以及全量恢复后真实音频可播放性，均保留在 `acceptance-checklist.md` 第 3 节 C 的人工待办（内部历史记录，未单独公开），不得记为已通过；阶段 0 门禁保持未关闭。

## 缺陷与取舍摘要

| 问题 | 处理 | 结果 |
|---|---|---|
| 软删除 Provider 会级联删除角色绑定，造成静默失效且无法识别旧绑定 | 保留绑定，解析时标记失效并报 `PROVIDER_BINDING_INVALID` | 测试覆盖，重绑后可恢复 |
| 删除项目未清理关联质检证据目录 | 删除前收集快照关联的 report 目录，事务提交后清理 | 测试覆盖 |
| full 备份 manifest 元组顺序反了导致备份失败 | 修正 `_bundle_file_list` 返回顺序 | full 备份/恢复测试通过 |
| `fs.cpSync` 在当前环境静默退出，前端构建产物为空 | 手工递归复制 + 入口校验 | 构建成功，静态托管测试通过 |
| `node --test tests/` 在当前 Node 版本下无法解析目录 | 改为 `node --test` | 37 项前端测试通过 |
| 前端 i18n 扫描发现 36 个缺键 | 三语同步补齐并强制键集合一致 | i18n 测试与构建通过 |
| `projects.js` 的同步点击回调中使用了 `await`，浏览器模块解析失败导致整页空白 | 将 `onClick` 改为 `async`，并新增全模块语法检查测试 | 浏览器可正常启动，测试覆盖 |
| 四个项目标签模块从 `utils.js` 导入不存在的 `shortIdentifier` | 统一改为从 `ui.js` 导入，并新增导入/导出一致性测试 | 浏览器无模块错误，测试覆盖 |
| 阶段 0 真实 GPU/模型/许可证无法验证 | 保持未关闭，fake 模式自动化 + 人工清单 | 不宣称通过 |
| `project-match.js` 漏导入 `projectHash`，会触发运行时 ReferenceError | 从 `core.js` 补入导入 | 前端测试、构建与最终浏览器冒烟均通过 |
| 新增 match 页后三语缺 80 个字面量 key、`providers.matchHint`、页签/角色/产物/错误键 | 三语各补齐 127 个键，更新 i18n 动态组和结构测试 | i18n 与结构测试通过 |
| 匹配证据目录若未纳入维护引用会被 `cleanup_orphans` 误删 | 在维护引用集合中加入匹配 images/audio_clips/speech 文件，并测试清理孤儿后证据仍在 | 测试覆盖 |
| 删除媒体后 match 报告文件残留 | 媒体事务删除前收集报告 ID，提交后清理 `projects/<pid>/match/<rid>` | 测试覆盖 |

## 当前验证基线

- 后端：`python -m pytest -q -p no:cacheprovider` → 66 passed（仅 1 条既有 Starlette/httpx 弃用告警，退出码 0）。
- 前端：`cd frontend && npm test` → 76 passed；`npm run build` 成功生成 `src/revoice_lite/static/`；`node scripts/check-i18n-usage.mjs` → 621 个字面量 key 全部存在，English 982 个 key，三语各 982 个 key 且键集合一致。
- 环境自检与静态托管：隔离临时数据目录执行 `init`（`schema_version=6`）、`check --json`（`engine_mode=fake`、`worker_mode=inline`、`frontend=built`、`version=0.2.0`）、`doctor --json`（`ok=true`、`schema=6`、8 项检查全部通过、`warnings=[]`），以及测试内 FastAPI 静态路由断言。
- 真实浏览器冒烟：无头 Chrome 验证全部顶层路由、项目创建/删除、旧有六个项目标签、匹配标签的降级报告渲染与中英语言切换；历史服务商预设与多角色绑定 50 项检查通过（见迭代 10），统一添加服务商与功能页绑定选择器 213 项检查全部通过（见迭代 11）；独立文本转语音（迭代 12）在隔离 fake 引擎下 161/161 项断言全部通过（0 未捕获异常/控制台错误/日志错误），覆盖三语、桌面/窄屏与软删除（见迭代 12）；未覆盖真实厂商 API、真实媒体上传交互、真实引擎听审与完整人工视觉/无障碍检查。
- 真实 GPU、真实 Provider、人工听审与目标机器上的人工验收仍为待办，详见验收清单。

## 公开交付与工程迭代（2026-12-26 起）

以上迭代 1–12 是本地开发期间留下的真实历史记录，不等同于 Git 提交。原开发目录没有可恢复的原生 Git 仓库；2026-12-26 在 GitHub 公开仓库已有 README 初始提交的基础上补建源码快照，然后继续可审计的公开工程迭代。以下只记本次真实提交与可复核结果，不改写或倒签上面的历史。

### G0：经允许列表核验的 v0.3.0 源码快照

- 提交：`9203b374a8e11e085e1648eeee46e20404d4c7f2`（2026-12-26T05:31:55Z）；父提交为公开仓库原有 `b5fed05e6d51e804b4a8ce9b2ce2046b196bf81b`（`docs: add Revoice Lite download landing page`）。树：`3f8c56d6208fe0cf01b0280f3d7d76d1792cce0a`，127 个文件。
- 范围：只导入应用源码、桌面外壳、测试、公开技术文档与 `.gitignore` / 依赖声明；不导入虚拟环境、模型权重、数据库、个人素材、构建产物、密钥或缓存。安装/发布文档中的本机私人目录替换为通用项目目录。
- 目的：让源码在获批边界内可审计；保留既有 Release 标签、在线安装器、分片与 `release-manifest.json`，不重新上传或改写发行历史。
- 验证：通过 GitHub Git Data API 新建该父提交之上的普通提交，非强制改写；上传材料只取白名单目录，未带入 `.git`、模型、数据、凭据、虚拟环境或测试缓存。发布后标签与 Release 资产仍保持原值。

### G1：README 兼作发布入口与项目说明

- 提交：`5b1a23caa56847ffd1b5ba01718fad6001ef8474`（2026-12-26T05:33:55Z）；父提交为 G0，129 个文件，树 `8d527e4cd23001739b8e559fb3b8d342a6886a62`。
- 改动：重写根 README，首屏提供 v0.3.0 下载、大小、校验和使用边界；补充产品问题、功能地图、技术取舍与架构图、本机/外部 AI 边界、快速开始和验证范围。使用真实安装后独立桌面截图 `docs/assets/installed-home-empty.png`，不使用界面测试种子图。保留本历史记录，去掉不能公开访问的内部链接。
- 修正：旧下载页把在线安装器摘要写错；现在写为从 Release 元数据与本地实测文件双重核验的 `1d39fc…85a90`。离线整包不谎称为 GitHub 直下资产。
- 验证：README SHA-256 `d0cad126…f4e70f`；4 个相对文档链接全部存在，历史记录中 3 个不可公开的相对链接已改成纯文本说明；截图 142,498 字节，与安装冒烟得到的 `installed-renderer.png` 字节一致。在线安装器摘要与 GitHub Release 元数据及本地实测文件一致；旧错误摘要不再出现在 README。截图只展示安装后空状态，无账号、密钥或私有素材。该提交哈希由后续记录补齐。

### G2：只读校验真实 Release 文件

- 提交：`91a91788a04d1bee7c79e05d7ee56177e26d7bee`（2026-12-26T05:36:08Z）；父提交为 G1，131 个文件，树 `fe97c8c2fc854c8ccbc7851436c65dc50cc6dc94`。
- 改动：新增标准库只读校验器 `scripts/verify_release.py` 与 `tests/test_verify_release.py`（13 项）；README 增加下载后的实际命令、退出码、只读边界与部分下载时的 `--file` 语义。工具只读本地文件，不联网、不写入下载目录、不输出被校验文件的片段内容；拒绝路径逃逸、重复/畸形条目，区分通过、摘要不符、缺失、不可读与清单错误。
- 验证：在隔离的可写工作目录运行 `python -X utf8 -m unittest discover -s tests -p 'test_verify_release.py' -v`，**13 项全部通过**。真实公开 `Revoice-Lite-0.3.0-x64-Online.exe`（2,591,232 字节）由本工具算得 `1d39fc…85a90`，与 Release 资产摘要和公开清单一致，退出码 0；对下载副本追加 1 字节后实际摘要变为 `80c069…7da3f`，正确报告 MISMATCH 并退出 1；点名未下载的 `Offline-002.bin` 正确报告 MISSING 并退出 1；仅下载在线安装器与清单位于目录时校验全清单，结果为 `ok=1, missing=4, exit=1`，未把尚未下载的分片误判为损坏。公开 `SHA256SUMS.txt` 本地文件 SHA-256 `bf86d2…0f7e` 与 GitHub Release 元数据一致。上述负例只操作临时副本，未改发布资产。

### G3：公开源码树卫生门禁

- 提交：`a82086f2fc00d919378504ea1e55cf41b3ad74df`（2026-12-26T05:38:23Z）；父提交为 G2，133 个文件，树 `2b95e83a1f6aee0ee6aa45775ab3b18cd8eeed64`。
- 改动：新增标准库只读检查器 `scripts/check_public_tree.py` 与 `tests/test_check_public_tree.py`（11 项），README 说明 Git 检出默认只检查已跟踪文件、非 Git 导出目录必须加 `--all-files`，以及阈值、显式豁免、`--json`、退出码与适用边界。规则覆盖敏感文件名、缓存/日志/数据库/构建或安装包生成物、超过默认 1 MiB 的大文件与常见凭据形态；发现项只输出规则、相对路径、行号和说明，不回显匹配文本。二进制和超限文件不做内容判定。该工具是辅助门禁，不证明不存在泄露，也不能替代人工授权与许可核对。
- 验证：在隔离可写工作目录复测 `python -X utf8 -m unittest discover -s tests -p 'test_check_public_tree.py' -v`，**11 项全部通过**（退出码 0，约 0.28 秒）。正反例覆盖干净公开树、敏感名、受控生成物、大小阈值边界、常见令牌形态、二进制/普通文字不误报、CLI/JSON 不回显匹配值、豁免仅作用于点名路径，以及 Git 已跟踪模式忽略未跟踪日志但强制纳入已跟踪残留；测试样本在运行时拼接，不写入真实密钥。对去除了本地缓存和私密目录的公开候选快照实际扫描 **133 个文件，发现 0 项需复核，退出码 0**。这次实测只支持所列规则与候选快照，不把通过计数写成绝对安全保证。

### G4：封存公开核验记录

- 提交：本记录随一次仅文档的封存提交进入 `main`；提交自身的哈希不能写进自身，以 GitHub 分支 `main` 与随包交付证据为准。父提交为 G3，不改变应用源码、安装包、模型、许可证、Release 标签或任何发行资产。
- 封存内容：补齐 G2 的真实提交号，写入 G3 的提交号/树/父提交与实测结果，并记录本节的交付链最终核对；所有日期为 UTC，GitHub 中的作者/提交时间可能有正常显示差异。
- 公开链核对：通过 GitHub REST API 读取 `repos/xiaojinyi1/Revoice-Lite/git/ref/heads/main` 与近期提交，确认 G3 `a82086f` 的父提交为 G2 `91a9178`，G2 的父为 G1 `5b1a23c`，G1 的父为 G0 `9203b37`，G0 的父仍为原仓库初始下载页 `b5fed05`。这三次新增工程迭代是快照之后的真实公开记录；更早的迭代 1–12 是历史文档记录，不宣称各自对应独立 Git 提交。
- 工具与资产复核：两个新增工具测试套件分别在隔离可写工作目录运行，校验器 13 项、卫生门禁 11 项均退出 0；最终候选快照重新从 staging 白名单导出 133 文件，门禁扫描 0 项发现、退出 0。Release `v0.3.0` 的标签仍指向 `b5fed05`，发行 id `489919698`；在线安装器摘要仍为 `1d39fcbb9b3b1a61950d6e9f75db2bdaf5836921946fb92174a91819b0185a90`，`SHA256SUMS.txt` 自身摘要仍为 `bf86d28af1f25a73be59d92524971be70ad8bd336c2ad14123ba54c8e1f80f7e`，资产集合与摘要未被本次提交修改。

### D1：交付实录范围补记（2026-12-27，仅文档）

- 交付包新增作者本人提供的真实录屏与原作者原声剪辑成的三分钟 MP4：2 分 57.40 秒，1920×1080、30 fps、H.264 High / AAC-LC 48 kHz 双声道，成片约 −16 LUFS。人声为本人讲解，未使用合成旁白；视频不提交到本仓库，也不改变应用代码、模型、依赖、Release 标签或任何发行资产。
- 制作方式：保留原始画面和原声，做有效区间裁切、章节侧栏、品牌片头与资料片尾、转场、画面放大/协调及线性响度归一。剪辑不改变原声所属以及实际演示范围，不把转场或标题层冒充应用界面或 AI 生成结果。
- 实拍范围：先展示已安装机器上的安装器欢迎界面（未执行安装），后在已打开的 v0.3.0 窗口中走查项目与七个阶段页签、声音库、独立文本转语音、AI 服务商预设、任务中心、设置和数据维护。主片可见项目“111”为空项目（0 媒体、0 转写、0 产物），声音库为已有授权测试声音及版本记录，部分页面有既有历史条目；录制时未发起新的克隆、文本合成、翻译、外部 AI 调用、备份或恢复。
- 证据边界：成片满足三分钟以内的提交体裁与真实录屏/真实讲解的要求，但没有覆盖从首次安装到真实生成、试听、下载/导出的整条主线，也没有演示异常→恢复。它不能替代既有本地真实模型短样本记录、在线安装实测或任何未完成验收；在线安装约 972.4 秒、超过 1 分钟等限制不因剪辑而改变。课程提交材料若继续完善，应优先补拍真实连续安装与生成闭环，而不是把本次功能走查改写成已完成全链路。
