# Revoice Lite HTTP API 与 AI 质检/匹配协议契约

当前 API 版本：`0.2.0`。服务默认监听 `http://127.0.0.1:8765`，所有业务接口位于 `/api` 下；服务无登录鉴权，仅面向本机单用户使用。FastAPI 自动生成的交互式文档位于 `/api/docs`，OpenAPI JSON 位于 `/api/openapi.json`。

## 1. 通用约定

- 请求/响应除文件下载和 multipart 上传外均为 UTF-8 JSON。
- 未特别注明的成功状态码为 `200`；创建资源为 `201`，创建异步任务为 `202`。
- 删除媒体、删除备份等破坏性接口必须显式确认：查询参数 `confirm=true`，或按接口声明在 JSON 中传 `confirm`；删除项目要求 `confirm` 等于项目名称原文。
- 文件响应使用 `Content-Disposition: attachment` 和保存时的文件名。
- 本机静态资源 `/assets/*` 不经过鉴权；非 `/api` 的 GET/HEAD 请求回退到 `index.html`，未知 `/api/*` 返回 JSON 404。
- 资源使用 `new_id()` 生成的短 UUID 字符串标识；时间戳为 UTC ISO-8601 字符串。

### 1.1 错误响应

所有应用错误、参数校验错误和 404/405 使用同一信封：

```json
{
  "error": {
    "code": "REVISION_CONFLICT",
    "message": "Segment revision changed",
    "details": {"segment_id": "...", "current_revision": 3}
  }
}
```

`details` 可为 `null`。前端按 `code` 映射三语错误文案，`message` 作为回退。常见状态映射：

| HTTP | 含义 | 典型错误码 |
|---|---|---|
| 400 | 缺少确认、路径/参数不安全、业务规则不满足 | `CONFIRMATION_REQUIRED`、`PATH_TRAVERSAL`、`RESTORE_UNSAFE_PATH`、`HISTORY_READONLY` |
| 404 | 资源不存在或已删除 | `PROJECT_NOT_FOUND`、`MEDIA_NOT_FOUND`、`ARTIFACT_NOT_FOUND`、`NOT_FOUND` |
| 409 | 当前状态冲突 | `REVISION_CONFLICT`、`TRANSCRIPTION_NOT_CURRENT`、`PROVIDER_BINDING_INVALID`、`MAINTENANCE_BLOCKED`、`TASK_NOT_CANCELLABLE`、`TASK_NOT_RETRYABLE` |
| 413 | 上传超过限制 | `MEDIA_TOO_LARGE` |
| 422 | FastAPI 请求结构校验失败 | `VALIDATION_ERROR` |
| 500 | 未预期内部错误 | `INTERNAL_ERROR` |

### 1.2 异步任务

转写、翻译、配音、质量检查、AI 匹配、独立文本转语音、字幕导出、项目导入、媒体删除和备份通过任务执行。提交接口返回：

```json
{"task": {"id": "...", "type": "transcribe", "status": "queued", "progress": 0, "payload": {}, "result": null}}
```

任务对象字段：`id`、`project_id`、`type`、`status`、`progress`（0–100）、`payload`、`result`、`attempts`、`cancel_requested`、`error_code`、`error_message`、`created_at`、`updated_at`、`started_at`、`finished_at`、`can_cancel`、`can_retry`。详情接口额外带 `events`。

状态机：

- 活动态：`queued`、`running`、`cancelling`。
- 终态：`succeeded`、`failed`、`cancelled`、`interrupted`。
- 取消 queued 任务会直接变为 `cancelled`；取消 running 任务先置 `cancelling`，由执行器协作终止。
- 只有失败/取消/中断任务可重试，重试会创建新任务并把原任务 ID 写入 `payload._retry_of`。
- 调度约束：同一项目同时最多一个运行任务；GPU 类型（`transcribe`、`translate`、`dub`、`quality`、`match`、`speech`）受 `REVOICE_GPU_CONCURRENCY` 限制；全局受 `REVOICE_MAX_PARALLEL_TASKS` 限制。项目无关任务（如 `speech`，`project_id=null`）只受全局与 GPU 并发限制。服务启动时会把遗留的 `running`/`cancelling` 任务标为 `interrupted`。
- `worker_mode=disabled` 适合测试，不自动消费任务；`external` 由独立 `python -m revoice_lite worker` 进程消费。

## 2. 系统接口

### `GET /api/health`

返回 `status`、`version`、`db_ping_ms`、`engine_mode`、`worker_mode`、`frontend_built`、`languages`。

### `GET /api/meta`

返回 `version`、`engine_mode`、`languages`、`max_upload_bytes`、`max_voice_audio_bytes`、`speech_max_chars`（独立文本转语音单次文本上限，当前为 `10000` 个 Unicode 码位）、`voice_constraints`（时长/大小/格式限制）。

## 3. 项目与媒体

### 项目

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/projects` | 列出未删除项目，带统计字段与最新任务状态 |
| `POST` | `/api/projects` | JSON `{name, description?, source_language?, target_language?}`，返回 201 |
| `GET` | `/api/projects/{project_id}` | 返回项目详情 |
| `PATCH` | `/api/projects/{project_id}` | 更新 `name` / `description` / `source_language` / `target_language` |
| `DELETE` | `/api/projects/{project_id}?confirm=<项目名>` | 精确匹配项目名后物理删除 |

项目字段包含 `id`、`name`、`description`、`source_language`、`target_language`、`created_at`、`updated_at`、`deleted_at`、`media_count`、`transcription_version_count`、`artifact_count`、`current_transcription_version_id`、`latest_snapshot_id`；详情和列表还带 `latest_task_status`。语言取值为 `zh-CN`、`en`、`ja`；源语言额外允许 `auto`。

删除项目前必须没有活动任务，否则 `PROJECT_ACTIVE_TASKS`。成功删除会清理数据库级联记录、`data/projects/<id>/` 和关联质检报告目录 `data/quality/<report_id>/`。

### 媒体

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/projects/{project_id}/media` | 列出媒体 |
| `POST` | `/api/projects/{project_id}/media` | multipart：`file`，可选 `kind=auto\|audio\|video`，返回 201 |
| `GET` | `/api/projects/{project_id}/media/{media_id}/source?download=false` | 原始/标准化媒体文件 |
| `DELETE` | `/api/projects/{project_id}/media/{media_id}` | `confirm=true`（query 或 JSON body），返回 202 `{task}` |

媒体字段：`id`、`project_id`、`kind`、`original_name`、`relative_path`、`mime_type`、`size_bytes`、`sha256`、`duration_ms`、`has_video`、`has_audio`、`sample_rate`、`channels`、`width`、`height`、`fps`、`created_at`。重复内容上传会返回既有记录并标记 `duplicate: true`。上传大小上限由 `REVOICE_MAX_UPLOAD_MB` 控制；无法解析、空文件、无可用轨道会被拒绝。

### 项目导入

`POST /api/projects/import`（multipart）返回 202 `{project, task}`。

| 字段 | 说明 |
|---|---|
| `name` | 项目名称（必填） |
| `file` | 单个音频/视频文件（必填） |
| `description` | 可选 |
| `source_language` / `target_language` | 默认 `auto` / `zh-CN` |
| `kind` | `auto`、`audio`、`video` |

## 4. 转写与分段

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/projects/{project_id}/transcribe` | JSON `{media_id?, language?}`，返回 202 `{task}` |
| `GET` | `/api/projects/{project_id}/transcriptions` | 版本列表（每个版本带 `segment_count`） |
| `GET` | `/api/projects/{project_id}/transcriptions/current` | 当前版本及分段 |
| `GET` | `/api/projects/{project_id}/transcriptions/{version_id}` | 指定版本及分段 |
| `GET` | `/api/projects/{project_id}/segments` | 当前版本分段 |
| `PATCH` | `/api/projects/{project_id}/segments/{segment_id}` | 编辑源文/译文 |
| `GET` | `/api/projects/{project_id}/segments/{segment_id}/revisions` | 单段修订记录（升序） |
| `GET` | `/api/projects/{project_id}/revisions` | 项目全部修订记录（升序） |

转写任务的 `language` 为空时使用项目 `source_language`；`auto` 解析为自动检测。转写版本字段：`id`、`project_id`、`media_id`、`version_no`、`is_current`、`provider_info`、`language`、`created_at`、`media`，按需带 `segment_count` 或 `segments`。同一项目只有一个当前版本；重转写会创建新版本并切换当前版本，旧版本变为只读。

分段字段：`id`、`transcription_version_id`、`idx`、`start_ms`、`end_ms`、`text`、`translated_text`、`revision`、`revision_updated_at`、`created_at`、`updated_at`、`readonly`。

`PATCH .../segments/{segment_id}` 请求体：

```json
{
  "text": "新源文（可选）",
  "translated_text": "新译文（可选）",
  "expected_revision": 2,
  "source": "manual"
}
```

至少提供一个文本字段。历史版本返回 `HISTORY_READONLY`；`expected_revision` 不匹配返回 `REVISION_CONFLICT` 并带 `details.current_revision`。每次成功编辑递增 `revision` 并写入一条修订记录（`source` 可为 `manual` 或 `translation`）。修订字段：`id`、`segment_id`、`transcription_version_id`、`project_id`、`revision_no`、`old_text`、`new_text`、`old_translated_text`、`new_translated_text`、`source`、`created_at`。

## 5. 产物与字幕导出

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/projects/{project_id}/artifacts` | 列出产物 |
| `GET` | `/api/projects/{project_id}/artifacts/{artifact_id}` | 产物元数据 |
| `GET` | `/api/projects/{project_id}/artifacts/{artifact_id}/download` | 下载并校验文件 |
| `POST` | `/api/projects/{project_id}/subtitles/export` | 导出一个字幕产物，返回 201 `{artifact, text}` |

字幕导出请求体：`{format: "srt"|"vtt"|"txt", content: "source"|"translation", version_id?: "<transcription version id>"}`。不传 `version_id` 时使用当前版本；历史版本允许导出并在元数据记录版本号与只读来源。

产物字段：`id`、`project_id`、`task_id`、`kind`、`relative_path`、`size_bytes`、`sha256`、`mime_type`、`meta`、`created_at`。`kind` 包括：

`subtitle_source_srt`、`subtitle_source_vtt`、`subtitle_source_txt`、`subtitle_translation_srt`、`subtitle_translation_vtt`、`subtitle_translation_txt`、`dubbed_video`、`dub_subtitles`、`dub_track`、`tts_track`、`quality_report_json`、`quality_report_md`、`match_report_json`、`match_report_md`。

`meta.export_filename` 是下载时的建议文件名；配音相关产物带 `snapshot_id`，质检报告产物带 `report_id`，匹配报告产物带 `match_report_id`、`media_id`、`source`。

## 6. 声音与逐段 TTS

### 声音库

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/voices?include_deleted=false` | 列出声音；`include_deleted=true` 含软删除 |
| `POST` | `/api/voices` | multipart 创建声音，返回 201 |
| `GET` | `/api/voices/{voice_id}?include_deleted=true` | 声音详情 |
| `PATCH` | `/api/voices/{voice_id}` | 更新 `name`、`description`、`reference_text` 等文本字段 |
| `DELETE` | `/api/voices/{voice_id}` | 软删除 |
| `GET` | `/api/voices/{voice_id}/preview` | 试听 WAV |

创建表单字段：`name`、`language`、`reference_text`、`consent_confirmed`（必须为 `true`）、`description`、`consent_version`、`file`。参考音频会统一转为 24 kHz 单声道 WAV，要求 3–30 秒、有语音而非静音、不超过 50 MB。声音字段包括 `id`、`name`、`language`、`description`、`reference_text`、`relative_path`、`mime_type`、`size_bytes`、`sha256`、`duration_ms`、`sample_rate`、`channels`、`consent_version`、`consent_text`、`consent_accepted_at`、`created_at`、`updated_at`、`deleted_at`、`deleted`。

软删除后历史生成音频仍可读取，但新 TTS/配音任务拒绝使用已删除声音（`VOICE_DELETED`）。

### TTS

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/projects/{project_id}/segments/{segment_id}/tts` | 同步生成缓存音频，返回 generation |
| `GET` | `/api/projects/{project_id}/segments/{segment_id}/audio?voice_id=\|generation_id=` | 下载生成音频 WAV |
| `GET` | `/api/projects/{project_id}/tts/history?segment_id=&voice_id=&limit=200` | 生成历史，`limit` 范围 1–2000 |
| `POST` | `/api/projects/{project_id}/tts/assemble` | 把当前版本每段最新匹配音频拼成整轨，返回 201 |

合成请求体：

```json
{
  "voice_id": "必填",
  "language": "可选；使用译文时通常传项目目标语言",
  "use_translation": true,
  "use_reference_text": true,
  "force": false
}
```

只允许当前转写版本。`use_translation=true` 时优先使用非空译文，否则回退源文；`language` 未传时取声音语言。`force=true` 会生成新的缓存条目，不覆盖旧音频。

生成记录字段：`id`、`project_id`、`transcription_version_id`、`segment_id`、`voice_id`、`text_hash`、`text_snapshot`、`text_language`、`cache_key`、`relative_path`、`sha256`、`duration_ms`、`sample_rate`、`channels`、`cache_hit`、`force`、`engine_fingerprint`、`parameters`、`created_at`；历史列表额外带 `segment_idx`、`voice_name`。`parameters` 包含是否使用参考文本、参考文本哈希、声音哈希。

整轨组装请求体为 `{voice_id, language?, use_translation?, use_reference_text?}`，返回：

```json
{
  "artifact": {"id": "...", "kind": "tts_track"},
  "duration_ms": 12345,
  "segment_count": 6
}
```

有分段缺少匹配的生成音频时返回 409 `TTS_NOT_GENERATED`，`details.missing_segment_indices` 列出缺失段序号。

### 独立文本转语音（迭代 12）

顶层“文本转语音”页面（`#/speech`）用全局声音库中的活跃克隆声音朗读普通文本，**不依赖项目、视频、媒体、转写或 AI Provider**。这是独立于项目内逐段 TTS 的流水线：不复用 `tts_generations` 缓存，也不写入项目或产物；分块、合成、拼接与历史由独立的 `speech` 任务与 `speech_generations` 表完成。

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/speech/generations` | 校验请求并异步入队，返回 `202` `{"task": <task>}` |
| `GET` | `/api/speech/generations?limit=50` | 成功的生成历史，按新到旧返回 JSON 数组；`limit` 范围 1–200，默认 50 |
| `GET` | `/api/speech/generations/{generation_id}/audio` | 返回成品 WAV（`Content-Type: audio/wav`，`Content-Disposition: inline; filename="revoice-speech-<id 前 8 位>.wav"`） |

请求体：

```json
{
  "voice_id": "必填；未软删除的活跃声音 ID",
  "text": "必填；要朗读的普通文本，例如：你好。世界。"
}
```

- `voice_id`：必须是非空字符串，否则返回 422 `VALIDATION_ERROR`（`voice_id is required`）。随后按既有声音规则校验：声音不存在返回 404 `VOICE_NOT_FOUND`，已软删除返回 409 `VOICE_DELETED`。
- `text`：只接受字符串；先去除首尾空白并把 `\r\n`/`\r` 归一化为 `\n`（内部换行保留）。空、纯空白、缺失或非字符串返回 400 `SPEECH_TEXT_REQUIRED`；去除首尾空白后超过 10,000 个 Unicode 码位返回 400 `SPEECH_TEXT_TOO_LONG`（Python `len` 按 Unicode 码位计数，与前端 `Array.from(text).length` 一致，不按 UTF-8 字节或 UTF-16 码元计数）。上限也可从 `GET /api/meta` 的 `speech_max_chars` 读取（当前 `10000`）。
- 校验顺序为 `voice_id` 格式/存在/活跃 → 文本；任何校验失败都不创建任务、不写历史、不落盘音频。入队任务的 `payload.text` 是去除首尾空白、换行归一化后的文本。
- POST 只入队（进度与取消见任务中心），不等待合成完成。任务成功后历史才会出现记录；失败、取消或中断的任务只在任务记录/事件中留痕，不产生 `speech_generations` 记录或成品 WAV。

请求示例与响应：

```http
POST /api/speech/generations
Content-Type: application/json

{"voice_id": "voice-id", "text": "  你好。世界。  "}
```

```json
{
  "task": {
    "id": "task-id",
    "project_id": null,
    "type": "speech",
    "status": "queued",
    "progress": 0,
    "payload": {"voice_id": "voice-id", "text": "你好。世界。"},
    "result": null
  }
}
```

`speech` 已加入 `TASK_TYPES` 与 `GPU_TYPES`，由现有调度器（`inline` 或独立 `worker`）执行，可取消、重试、中断恢复；排队期间声音被软删除时，任务以 `VOICE_DELETED` 失败且不写历史/不留下音频。成功时任务 `status="succeeded"`、`progress=100`，`result` 字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `generation_id` | string | 新建的生成记录 ID，可用于音频端点 |
| `voice_id` | string | 本次使用的声音 ID |
| `chunk_count` | integer | 实际合成的文本块数（≥1） |
| `duration_ms` | integer | 成品 WAV 实测总时长（毫秒，含块间静音） |
| `size_bytes` | integer | 成品 WAV 字节数 |

任务进度示例：开始约 `5`（`Synthesizing speech`），每完成一块递增、最后一块到 `90`，拼接阶段 `95`（`Assembling speech audio`），任务完成后 `100`。引擎未就绪/异常，或返回空、非法、格式不一致的音频时任务失败，`error_code` 为既有 `ENGINE_UNAVAILABLE`，不写历史记录并清理临时目录。

历史列表项（成功生成记录）字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | string | 生成记录 ID |
| `voice_id` | string | 声音 ID（用于追溯；软删除后仍保留） |
| `voice_name` | string | 生成时的声音名称**快照** |
| `language` | string | 生成时使用的声音语言**快照**（如 `zh-CN`；使用声音自身 `language`，不支持逐次覆盖） |
| `text` | string | 去除首尾空白后的完整文本 |
| `chunk_count` | integer | 本次合成分块数 |
| `mime_type` | string | 固定 `audio/wav` |
| `size_bytes` | integer | 成品 WAV 字节数 |
| `sha256` | string | 成品 WAV 的 SHA-256 |
| `duration_ms` | integer | 成品 WAV 实测时长（含块间静音） |
| `sample_rate` | integer | 固定 `24000`（24 kHz） |
| `channels` | integer | 固定 `1`（单声道） |
| `task_id` | string | 生成该记录的 `speech` 任务 ID |
| `created_at` | string | UTC ISO 时间 |
| `download_name` | string | 建议下载名 `revoice-speech-<id 前 8 位>.wav` |

不返回 `relative_path`、`text_sha256` 等内部字段；成品文件位于 `data/speech/<generation_id>.wav`。历史默认返回最新 50 条，`limit` 必须在 1–200 之间，越界返回 422 `VALIDATION_ERROR`；排序为 `created_at DESC, rowid DESC`。

**文本分块、WAV 与停顿**：

- 文本以换行与句末标点 `.!?。！？` 切分为片段（英文句末标点仅在其后是空白、结尾或非 ASCII 字符时切分，避免拆小数和缩写）；超过 400 码位的片段优先回退到逗号、顿号、分号、冒号或空白处软切分，找不到则按 400 码位硬切；相邻小片段再按顺序贪心合并（片段之间以单个换行符 `\n` 连接，含该连接符的总长度 ≤400 码位）。每块长度为 1–400 码位；片段边界空白会被去除，块内原有空白保留，因此只规范化空白、不丢正文。
- 每块都使用同一声音的语言、参考文本与 `use_reference_text=true`、经本机当前配置的 TTS 引擎（`fake` 或 `real`）逐块合成；引擎返回的每块音频由 `ensure_canonical_wav` 校验为可读的 24 kHz、单声道、16-bit PCM WAV 且时长大于 0（不合格或空音频不做重采样/修复，直接以 `ENGINE_UNAVAILABLE` 失败），再按顺序流式拼接为单个成品 WAV。**相邻块之间插入 150 ms 静音**（在 24 kHz 单声道 16-bit 下为 3,600 帧 / 7,200 字节零采样）；首块前与末块后不追加静音，只有一个块时不产生额外静音。`duration_ms` 为含停顿的最终 WAV 实测时长（按帧数折算并四舍五入到毫秒）。
- 相同文本再次提交会生成新的任务、记录与音频文件（不做内容缓存，也不覆盖旧文件）。历史快照独立于声音库：声音之后改名或软删除，旧记录的 `voice_name`、`language`、音频与下载仍保持可用；历史/音频读取接口不要求声音仍然活跃。已软删除声音只拒绝新任务（含排队后执行时已删除的任务）。

**音频端点**：仅当记录存在、文件位于受管 `speech/` 目录内、文件存在且大小与 SHA-256 均与记录一致时返回 `200` WAV；记录不存在返回 404 `SPEECH_GENERATION_NOT_FOUND`；文件缺失、被篡改/损坏或路径越界返回 404 `SPEECH_AUDIO_NOT_FOUND`，但历史列表记录仍保留，不自动重新合成。响应为内联 WAV，并带建议文件名。

**错误码（独立文本转语音相关）**：

| HTTP/任务 | 错误码 | 触发条件 |
|---|---|---|
| 422 | `VALIDATION_ERROR`（既有） | `voice_id` 缺失/为空/非字符串；或列表 `limit` 不在 1–200 |
| 400 | `SPEECH_TEXT_REQUIRED`（新增） | `text` 缺失、非字符串、或去除首尾空白后为空 |
| 400 | `SPEECH_TEXT_TOO_LONG`（新增） | `text` 去除首尾空白后超过 10,000 个 Unicode 码位 |
| 404 | `VOICE_NOT_FOUND`（既有） | 声音不存在 |
| 409 / 任务失败 | `VOICE_DELETED`（既有） | 声音已软删除：提交时返回 HTTP 409；已入队任务执行时以 `VOICE_DELETED` 失败且不写历史/不留下音频（任务失败不是 HTTP 409） |
| 任务失败 | `ENGINE_UNAVAILABLE`（既有） | 本机 TTS 引擎不可用/未安装、合成抛错、无音频块、返回空/不可读/格式不一致/非 24 kHz 单声道 16-bit 的音频 |
| 任务失败 | `UNSUPPORTED_LANGUAGE`（既有） | 声音记录的语言不受 TTS 支持（正常创建/校验路径不应出现） |
| 404 | `SPEECH_GENERATION_NOT_FOUND`（新增） | 请求的生成记录不存在 |
| 404 | `SPEECH_AUDIO_NOT_FOUND`（新增） | 记录存在但成品文件缺失、校验不符或路径非法 |

以上错误沿用统一错误信封 `{"error": {"code", "message", "details"}}`；错误码中文/英文/日文界面文案由前端 `errors.<CODE>` 三语本地化。

## 7. 翻译、配音与质检

### 翻译

`POST /api/projects/{project_id}/translate`，请求体 `{override?: false}`，返回 202 `{task}`。

- 当前版本为空时失败。
- 使用绑定的 `translation` Provider；未绑定或绑定失效会明确失败。
- 默认只翻译译文为空的分段；`override=true` 时翻译全部。
- 每批发送最多 25 段；必须是完整有效的翻译响应才能写入；任何批次失败都不会覆盖既有译文。
- 任务结果包含 Provider 摘要、`transcription_version_id`、`segment_count`、`selected_count`、`translated_count`、`skipped`。
- 写入前复核当前版本与各段 revision；发生冲突或切换版本时整批回滚。

### 配音

`POST /api/projects/{project_id}/dub`，返回 202 `{task}`。请求体：

```json
{
  "voice_id": "必填",
  "media_id": "可选；默认选最早上传且带视/音频、并有当前转写的视频",
  "use_translation": true,
  "use_reference_text": true,
  "auto_quality": true,
  "qa_focus": "",
  "ui_language": "zh-CN",
  "use_vision": false,
  "use_audio": false
}
```

`auto_quality`、`qa_focus`、`ui_language`、`use_vision`、`use_audio` 未传时取当前设置。媒体必须是含视频和音频的 MP4 等视频媒体，且所选媒体必须有当前转写（否则 `TRANSCRIPTION_NOT_FOUND` / `TRANSCRIPTION_NOT_CURRENT` / `NOT_VIDEO_MEDIA`）；纯音频项目不能配音。每段播放文本优先使用译文（`use_translation=true` 且存在），否则源文。音频过长时先按不超过 `REVOICE_MAX_DUB_SPEED` 提速，仍超长则截断并写入 `truncated` 与警告。

任务结果：

```json
{
  "snapshot": {"id": "...", "project_id": "...", "media_id": "...", "transcription_version_id": "...", "segments": [], "created_at": "..."},
  "snapshot_id": "...",
  "artifacts": {"video": {}, "subtitles": {}, "track": {}},
  "segment_count": 5,
  "duration_ms": 42000,
  "truncated_count": 0,
  "warnings": [{"segment_id": "...", "idx": 2, "message": "..."}],
  "qa_focus": "",
  "auto_quality": true
}
```

快照分段字段：`id`、`idx`、`start_ms`、`end_ms`、`text`、`translated_text`、`tts_text`、`voice_id`、`language`、`use_translation`、`use_reference_text`、`generation_id`、`generation_path`、`audio_path`、`source_duration_ms`、`duration_ms`、`target_duration_ms`、`speed`、`truncated`、`warning`。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/projects/{project_id}/dubbing-snapshots` | 快照列表 |
| `GET` | `/api/projects/{project_id}/dubbing-snapshots/{snapshot_id}` | 快照详情（含分段） |

配音任务创建时若 `auto_quality=true`，成功后会额外入队一个 `quality` 任务，payload 带 `_auto_after_dub`。

### 质量检查

`POST /api/projects/{project_id}/quality-reports`，返回 202 `{task}`。请求体：

```json
{
  "snapshot_id": "可选；默认最新快照",
  "qa_focus": "",
  "ui_language": "zh-CN",
  "use_vision": false,
  "use_audio": false
}
```

默认值来自 settings。未选择具体快照且项目无快照时任务失败。报告字段：`id`、`project_id`、`snapshot_id`、`version`（同 `version_no`，同一快照递增）、`status`（`complete`/`degraded`）、`overall_verdict`、`final_verdict`、`ai_status`（`succeeded`/`failed`/`skipped`/`unconfigured`）、`rules`、`issues`、`asr_checks`、`summary`、`ai`、`evidence`、`evidence_cleared`、`created_at`、`artifacts`。

规则检查包含段范围、重叠、空文本、未翻译、未渲染段、音频缺失/无效、截断/时长溢出以及 ASR 回听差异（阈值与容差可配置）。质量检查在无 Provider、无 ASR 或 AI 失败时仍保留本地规则结果，但报告标记为 `degraded`。AI 结果按 `pass < warn < fail` 与本地判定取更严重者。

证据对象结构：

```json
{
  "modalities": {
    "rule": true,
    "asr": "succeeded",
    "asr_status": "succeeded",
    "text_ai": true,
    "vision": false,
    "audio": false,
    "requested": {"vision": false, "audio": false},
    "capabilities": {"vision": false, "audio": false},
    "counts": {"images": 0, "audio_clips": 0, "audio_pairs": 0, "segments": 5}
  },
  "provider": {"id": "...", "name": "...", "protocol": "custom_http", "model": "..."},
  "images": [{"filename": "evidence/frame_01.jpg", "at_ms": 1200, "bytes": 1234, "sha256": "...", "mime_type": "image/jpeg"}],
  "audio_clips": [{"segment_id": "...", "idx": 0, "role": "original", "filename": "evidence/segment_0000_original.wav", "start_ms": 0, "clip_ms": 3000, "bytes": 1234, "sha256": "...", "mime_type": "audio/wav"}],
  "degradations": [{"code": "NO_QUALITY_PROVIDER", "modality": "quality", "severity": "warning", "message": "..."}],
  "privacy": {"images_sent": false, "audio_sent": false, "note": "..."}
}
```

证据上限：图片默认 4（硬性不超过 24），音频默认 2 组原声/配音 WAV（硬性不超过 12 组）。降级码包括：`NO_QUALITY_PROVIDER`、`CAPABILITY_DISABLED`、`NO_EVIDENCE_SAMPLED`、`EVIDENCE_EXTRACTION_FAILED`、`AI_FAILED`；ASR 不可用时 `rules.asr.status` 为 `unavailable`，并产生对应降级/状态说明。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/projects/{project_id}/quality-reports?snapshot_id=` | 报告列表（倒序） |
| `GET` | `/api/projects/{project_id}/quality-reports/latest?snapshot_id=` | 最新报告或 `null` |
| `GET` | `/api/projects/{project_id}/quality-reports/{report_id}` | 报告详情 |
| `POST` | `/api/projects/{project_id}/quality-reports/{report_id}/clear-evidence` | 清理已抽样证据，返回 `{report}` |

清理证据会删除 `data/quality/<report_id>/evidence`，清空 `images`/`audio_clips`，将 `modalities.images_sent`/`audio_sent` 与 `privacy` 置为未发送，并标记 `evidence_cleared`/`evidence.cleared`；判定、规则、AI 文字结果与报告产物保留并同步更新文件哈希。

### AI 内容-画面匹配

`POST /api/projects/{project_id}/match-reports`，返回 202 `{task}`。请求体：

```json
{
  "media_id": "可选；默认选择项目内最早上传的视频",
  "source": "transcription | text（默认 transcription）",
  "text": "source=text 时需要的内容文本",
  "voice_id": "可选；活跃声音库 ID，用于逐段合成 TTS",
  "language": "可选；缺省时依次取声音语言、项目源语言、zh-CN",
  "use_reference_text": true,
  "qa_focus": "可选；最多 2000 字符",
  "ui_language": "zh-CN | en | ja",
  "use_vision": true,
  "use_audio": false
}
```

字段与校验：

- `media_id` 必须属于该项目且含视频轨（`has_video`）；未指定时取最早上传的视频。目标为纯音频媒体时任务失败 `NOT_VIDEO_MEDIA`。
- `source=transcription`（默认）使用所选视频的**当前**转写版本；无版本失败 `TRANSCRIPTION_NOT_FOUND`，版本不是当前版本失败 `TRANSCRIPTION_NOT_CURRENT`。空文本分段跳过并记录 `EMPTY_TEXT`；全部为空时任务失败 `MATCH_TEXT_REQUIRED`。
- `source=text` 时按换行和句末标点切分文本，每段 ID 为 `text-<序号>`。文本为空或无有效分段时，提交接口直接返回 422 `MATCH_TEXT_REQUIRED`；超过 20000 字符或切分后超过 100 段时返回 422 `MATCH_TEXT_TOO_LONG`。
- `voice_id` 可为空。提供声音时对该声音的活跃版本逐段调用 TTS 引擎，语音文件保存在项目目录；声音被删除时按 `VOICE_NOT_FOUND` / `VOICE_DELETED` 等既有错误处理。
- `use_vision` 默认 `true`；`use_audio` 仅在提供了 `voice_id` 时有效，未提供声音时强制为 `false`。实际是否发送帧/语音片段还取决于 Provider 绑定、请求开关与能力位，见下文。
- `language` 不是界面语言；界面语言由 `ui_language` 控制。

时间轴生成：

- `transcription`：保留当前转写分段的 `start_ms`/`end_ms`，`timeline_mode=transcription`。
- `text` 无声音：按各段字符数比例把视频时长分配到分段，`timeline_mode=estimated`，并记录 `TIMELINE_ESTIMATED`。
- 提供声音：每段合成后依次从 0 ms 累加时长，`timeline_mode=tts`，不做自动变速或与转写时间对齐；超出视频时长的部分保留，由本地检查与 AI 判定。

本地检查（不依赖 AI，`local_checks` 数组，元素为 `{code, severity, message_key, params, segment_id?, idx?, message}`）：

| code | severity | 触发条件 |
|---|---|---|
| `EMPTY_TEXT` | `info` | 内容源中存在被跳过的空分段 |
| `SEGMENT_OUTSIDE_VIDEO` | `fail` | 分段起点不早于视频总时长 |
| `SEGMENT_ENDS_AFTER_VIDEO` | `warn` | 分段起点在视频内但结束时间超过视频总时长 |
| `SPEECH_ENDS_EARLY` | `warn` | `timeline_mode=tts` 且最后一段语音结束点早于视频时长的 80% |
| `TIMELINE_ESTIMATED` | `info` | 未提供声音，文本时间轴按字符比例估算 |

匹配维度与权重（报告中的 `weights` 与 `thresholds` 始终公开）：

| 维度 | 权重 | 何时必需 |
|---|---|---|
| `semantic` | `0.40` | 始终必需；内容语义与视频主题/画面叙事是否一致 |
| `timing` | `0.25` | 始终必需；语音/文本在时间轴上是否与画面节奏和事件对齐 |
| `visual` | `0.20` | 实际发送了抽样帧时必需；语音内容与画面内容是否相符 |
| `audio` | `0.15` | 实际发送了 TTS 语音片段时必需；语音内容、语气/表达与视频是否相符 |

服务端汇总规则：

- 只对本次 AI 返回且为必需的维度归一化加权：`match_score = Σ(score_i × weight_i) / Σ(weight_i)`；维度分与置信度由 AI 给出并限制在 `0..1`，最终百分比保留 3 位小数。
- `confidence = (Σ(confidence_i × weight_i) / Σ(weight_i)) × evidence_factor`；`evidence_factor` 为：未发送画面帧（或 AI 不可用）`0.35`；已发送帧、已请求音频但未发送语音片段 `0.75`；请求证据均已发送 `1.0`。AI 不可用时总置信度为 `0`。
- 匹配结论：`match_score ≥ REVOICE_MATCH_PASS_THRESHOLD`（默认 `0.75`）为 `match`；`< REVOICE_MATCH_MISMATCH_THRESHOLD`（默认 `0.45`）为 `mismatch`；其余为 `partial`。
- `status` 仅在 AI 成功且无任何降级条目时为 `complete`，否则为 `degraded`。`ai_status` 为 `succeeded` / `failed` / `unconfigured`。AI 不可用或失败时仍保存本地检查与报告，但 `verdict=null`、`match_score=null`、`confidence=0`、`dimensions={}`，不写入部分 AI 结论。
- AI 必须逐段返回 `match_score`、`confidence`、`verdict`（`match|partial|mismatch`）、`category`（`none|content|timing|visual|audio`；非 `match` 段不能为 `none`）和 `reason`。`mismatches` 由 `verdict != "match"` 的分段按输入顺序生成：`{segment_id, idx, start_ms, end_ms, text, verdict, match_score, confidence, category, severity, reason, visual_summary?}`；`mismatch` 的严重级别为 `fail`，`partial` 为 `warn`。

报告字段：`id`、`project_id`、`media_id`、`transcription_version_id`、`source`、`voice_id`、`timeline_mode`、`language`、`status`、`verdict`、`match_score`、`confidence`、`dimensions`（每维 `{score, confidence, reason}`）、`segments`、`mismatches`、`local_checks`、`ai_status`、`ai`（含 Provider、`modalities_sent`、`qa_focus`、成功结果或 `error_code`）、`summary`、`evidence`、`degradations`、`evidence_cleared`、`weights`、`thresholds`、`created_at`、`artifacts`。

证据对象结构：

```json
{
  "modalities": {
    "text": true,
    "vision": true,
    "audio": false,
    "images_sent": true,
    "audio_sent": false,
    "requested": {"vision": true, "audio": false},
    "capabilities": {"vision": true, "audio": true},
    "counts": {"images": 6, "audio_clips": 0, "speech": 2, "segments": 3}
  },
  "provider": {"id": "...", "name": "...", "protocol": "custom_http", "model": "..."},
  "images": [{"filename": "evidence/frame_01.jpg", "at_ms": 1200, "bytes": 1234, "sha256": "...", "mime_type": "image/jpeg"}],
  "audio_clips": [{"segment_id": "...", "idx": 0, "role": "tts", "filename": "evidence/clip_0000.wav", "start_ms": 0, "clip_ms": 3000, "bytes": 1234, "sha256": "...", "mime_type": "audio/wav"}],
  "speech": [{"filename": "evidence/speech_0000.wav", "segment_id": "...", "idx": 0, "start_ms": 0, "end_ms": 1200, "bytes": 1234, "sha256": "...", "mime_type": "audio/wav"}],
  "degradations": [{"code": "CAPABILITY_DISABLED", "modality": "vision", "severity": "warning", "message": "..."}],
  "privacy": {"images_sent": true, "audio_sent": false, "note": "..."},
  "cleared": false
}
```

证据上限：画面帧默认 6（`REVOICE_MATCH_MAX_IMAGES`，硬性不超过 24）；语音片段默认 4（`REVOICE_MATCH_MAX_AUDIO_CLIPS`，硬性不超过 12）；单个语音片段最长 12 秒。完整的分段 TTS 文件也保存在 `projects/<project_id>/match/<report_id>/evidence/`，用于报告详情播放，**不因生成而自动发送**；只有被抽中的短片段进入 AI 请求。证据清单出现在 `user` 提示词与 `evidence` 对象中，原始字节以 base64 随请求发送。

降级码：`NO_MATCH_PROVIDER`（无匹配 Provider 绑定，仅本地检查）、`CAPABILITY_DISABLED`（Provider 未声明的 `vision`/`audio` 能力）、`VISION_DISABLED`（本次关闭视觉）、`AUDIO_DISABLED`（本次关闭语音）、`NO_EVIDENCE_SAMPLED`（请求了某模态但未生成可用证据）、`EVIDENCE_EXTRACTION_FAILED`（抽帧或切片失败）、`AI_FAILED`（请求或响应校验失败，详情在 `ai.error_code`，如 `AI_REQUEST_FAILED` / `AI_RESPONSE_INVALID`）。

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/projects/{project_id}/match-reports` | 发起匹配任务，返回 202 `{task}` |
| `GET` | `/api/projects/{project_id}/match-reports?media_id=` | 报告列表（新→旧，可按视频过滤） |
| `GET` | `/api/projects/{project_id}/match-reports/latest?media_id=` | 最新报告或 `null` |
| `GET` | `/api/projects/{project_id}/match-reports/{report_id}` | 报告详情（含 artifacts） |
| `POST` | `/api/projects/{project_id}/match-reports/{report_id}/clear-evidence` | 清理证据，返回 `{report}` |
| `GET` | `/api/projects/{project_id}/match-reports/{report_id}/segments/{idx}/audio` | 播放该报告尚未清理的第 `idx` 段合成语音 WAV |

清理匹配证据会删除 `projects/<project_id>/match/<report_id>/evidence`，清空 `images`、`audio_clips`、`speech`，将 `modalities.vision`/`audio`/`images_sent`/`audio_sent` 与 `privacy` 置为未发送，标记 `evidence_cleared` 与 `evidence.cleared`/`cleared_at`，同时更新 JSON 报告产物的文件大小与 SHA-256；判定、维度、逐段结果、本地检查、降级信息、AI 文字结果与 Markdown 报告保留。证据清理后语音播放接口返回 `MATCH_AUDIO_NOT_FOUND`；清理前若找不到对应语音文件也返回该错误。每个报告注册两类产物：`match_report_json` 与 `match_report_md`，meta 含 `match_report_id`、`media_id`、`source`。

## 8. Provider、绑定与设置

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/providers` | 列出 Provider（不含密钥/额外请求头值） |
| `GET` | `/api/providers/presets` | 列出内置预设（裸数组；必须注册在 `/api/providers/{provider_id}` 之前） |
| `POST` | `/api/providers` | 创建 Provider，返回 201 |
| `PATCH` | `/api/providers/{provider_id}` | 更新 Provider |
| `DELETE` | `/api/providers/{provider_id}` | 软删除 Provider，保留角色绑定但标记失效 |
| `POST` | `/api/providers/{provider_id}/test` | 发起连通性测试 |
| `GET` | `/api/providers/bindings` | 获取 `translation` / `quality` / `match` 绑定 |
| `PUT` | `/api/providers/bindings/{role}` | JSON `{provider_id}` 绑定角色 |
| `DELETE` | `/api/providers/bindings/{role}` | 解绑角色 |
| `PUT` | `/api/providers/{provider_id}/roles` | JSON `{roles}` 原子替换该 Provider 的角色集合 |

Provider 字段：`id`、`name`、`protocol`、`base_url`、`model`、`timeout_s`、`max_retries`、`capabilities`（`{vision, audio}`）、`has_api_key`、`has_extra_headers`、`extra_header_names`、`deleted_at`、`created_at`、`updated_at`。可写字段：`name`、`protocol`、`base_url`、`model`、`api_key`（只写）、`extra_headers`（JSON 对象，只写）、`timeout_s`（0–600）、`max_retries`（0–5）、`capabilities`。API Key 通过系统密钥库保存，数据库、日志和 API 响应均不返回密钥值或额外请求头值。

协议：`openai_responses`、`openai_chat`、`custom_http`。翻译角色只允许前两种；质检和匹配角色支持全部三种协议。绑定响应：

```json
{
  "translation": {"role": "translation", "provider_id": "...", "valid": true, "provider": {}, "updated_at": "..."},
  "quality": {"role": "quality", "provider_id": null, "valid": false, "provider": null, "updated_at": null},
  "match": {"role": "match", "provider_id": null, "valid": false, "provider": null, "updated_at": null}
}
```

Provider 被软删除后旧绑定保留且 `valid=false`，下一次使用会返回 `PROVIDER_BINDING_INVALID`，直到重新绑定或解绑；把某角色切换到其他 Provider 时，该角色绑定直接改指向新的 Provider。

### 内置服务商预设

`GET /api/providers/presets` 返回裸数组（不是对象包装），条目覆盖 `openai`、`deepseek`、`qwen`、`kimi`、`gemini`、`zhipu`、`siliconflow`、`openrouter`、`ollama`。每项字段：

- `id`、`name`、`docs_url`、`verified_at`、`requires_api_key`、`timeout_s`、`max_retries`、`default_protocol`、`default_model`、`allowed_roles`、`protocols`、`models`，可选 `note_key`。
- `protocols` 为 `[{"id": "openai_chat", "base_url": "..."}]`；同一预设的不同协议可以有不同 Base URL（例如智谱 Chat Completions 使用 `/api/paas/v4`，Responses 使用 `/api/v1`）。
- `models` 为 `[{"id": "...", "name": "...", "capabilities": {"vision": bool, "audio": bool}, "protocols": ["openai_chat"], "recommended": bool}]`；模型的 `protocols` 是预设协议集合的子集，`default_protocol` / `default_model` 存在且兼容。
- 预设只含安全字段，不包含 API Key；`allowed_roles` 按协议计算，当前预设均允许 `translation`、`quality`、`match`（最终绑定翻译时仍要求 Provider 协议为 OpenAI 兼容协议）。

预设目录是 `src/revoice_lite/provider_presets.py` 中的静态数据，核对日期 `2026-12-16` 与来源链接随条目返回，不动态拉取模型。点击预设只是由前端预填普通 `POST /api/providers` 请求；后端不保存 `preset_id`，也不校验 `model` 是否属于某个预设。`requires_api_key` 是前端提交前校验信息，不改变后端 Provider 的通用可选 API Key 行为。

### 多角色批量绑定

`PUT /api/providers/{provider_id}/roles` 接受 `{"roles": ["translation", "quality", "match"]}`，其中 `roles` 必须是字符串数组且不能重复。校验与语义：

- Provider 必须存在且未软删除：不存在返回 404 `PROVIDER_NOT_FOUND`，已删除返回 409 `PROVIDER_DELETED`。
- `roles` 不是数组、包含非字符串或重复角色返回 422 `VALIDATION_ERROR`；未知角色返回 400 `ROLE_INVALID`；包含 `translation` 且该 Provider 的 `protocol` 不是 `openai_chat` / `openai_responses` 时返回 400 `PROVIDER_PROTOCOL_INVALID`。所有校验在写入前完成。
- 单事务内 upsert 请求的角色，并删除该 Provider 原先持有但本次未请求的角色。请求的角色若已由其他 Provider 持有，会切换到该 Provider；其他 Provider 的其他角色不变。`roles: []` 解绑该 Provider 的全部角色。
- 成功返回与 `GET /api/providers/bindings` 相同的完整三角色映射；旧 `PUT` / `DELETE /api/providers/bindings/{role}` 单角色接口继续保留。
- 软删除仍保留旧绑定且 `valid=false`，不会静默解绑。

### 设置

`GET /api/settings` 返回持久化设置；`PATCH /api/settings` 只接受 `ui_language`（`zh-CN`/`en`/`ja`）、`auto_quality`、`use_vision`、`use_audio`、`qa_focus`（字符串，去首尾空白并截断到 2000 字符）。默认值：

```json
{"ui_language": "zh-CN", "auto_quality": true, "use_vision": false, "use_audio": false, "qa_focus": ""}
```

## 9. 任务中心

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/tasks?project_id=&status=&limit=200` | 任务列表（倒序），`limit` 1–1000 |
| `GET` | `/api/tasks/{task_id}` | 详情（含 events） |
| `GET` | `/api/tasks/{task_id}/events?after_id=0` | 增量事件 |
| `POST` | `/api/tasks/{task_id}/cancel` | 返回 `{task}` |
| `POST` | `/api/tasks/{task_id}/retry` | 返回 `{task}`（新任务） |

事件包含 `id`、`task_id`、`event`、`data`、`created_at`；常见事件 `task_queued`、`task_started`、`task_progress`、`task_succeeded`、`task_failed`、`task_cancelled`、`task_cancelled_requested`、`task_interrupted`。

## 10. 备份、维护与离线恢复

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/backups` | 备份元数据列表（按时间倒序） |
| `POST` | `/api/backups` | JSON `{scope: "database"|"full"}`，返回 202 `{task}` |
| `GET` | `/api/backups/{filename}` | 备份详情 |
| `GET` | `/api/backups/{filename}/download` | 下载备份文件 |
| `POST` | `/api/backups/{filename}/verify` | 校验备份，返回 `{valid, filename, kind, schema_version, manifest?, members?}` |
| `DELETE` | `/api/backups/{filename}?confirm=true` | 删除备份，返回 `{deleted: true, filename}` |

备份文件名严格为 `db-YYYYMMDDTHHMMSSZ-<8hex>.db` 或 `full-YYYYMMDDTHHMMSSZ-<8hex>.zip`。`database` 备份只含 SQLite 数据库（`app.db`，仅元数据与历史：包含 `speech_generations` 中的文本/快照/时长/哈希等记录，**不包含** `speech/` 音频文件或其他媒体文件）；`full` 包包含 `manifest.json`（format `revoice-lite-full-v1`）、`app.db`、`projects/`、`voices/`、`quality/`、`speech/`（独立文本转语音成品 `speech/<generation_id>.wav`，manifest `files` 同步列出），不包含 `backups/`、`tmp/`、`models/` 和系统密钥库中的 API Key，但会包含 Provider 配置与额外请求头，因此需妥善保管。全量恢复会一并恢复 `speech/` 并使历史可播放/下载；旧全量包（不含 `speech/`）仍可恢复。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/maintenance/status` | 数据库/目录/磁盘/孤儿/无效缓存/活动任务/worker 模式/引擎模式状态 |
| `POST /api/maintenance` | JSON `{operation, confirm: true}` | 执行维护操作 |
| `POST /api/maintenance/{operation}` | JSON `{confirm: true}` | 同上，操作在路径中 |

支持的操作：`scan_orphans`、`cleanup_orphans`、`cleanup_temp`、`vacuum`、`purge_invalid_cache`。所有操作要求 `confirm=true`，否则 `CONFIRMATION_REQUIRED`；有活动任务、维护锁冲突或配置不允许时返回 409 `MAINTENANCE_BLOCKED`。孤儿扫描仅覆盖受管 `projects/`、`voices/` 中未被数据库引用的文件，不删除 `quality/` 证据、`speech/` 独立文本转语音成品、`backups/`、`models/`、`tmp/`。

返回示例：

- `scan_orphans`：`{operation, orphan_count, entries, total_bytes}`（`entries` 最多 50 项展示）。
- `cleanup_orphans` / `cleanup_temp`：`{operation, removed_entries, freed_bytes}`。
- `purge_invalid_cache`：`{operation, removed_entries, removed_files, freed_bytes}`。
- `vacuum`：`{operation, database_bytes_before, database_bytes_after, freed_bytes}`。

API 不提供在线恢复。恢复必须在停止服务和 worker 后通过 CLI 或 `scripts/restore_backup.py` 执行：

```text
python -m revoice_lite restore database <db-backup> --yes --data-dir data
python -m revoice_lite restore bundle <full-bundle.zip> --yes --data-dir data
```

缺少 `--yes` 报 `CONFIRMATION_REQUIRED`；目标目录存在活动任务报 `RESTORE_ACTIVE_TASKS`；路径逃逸报 `RESTORE_UNSAFE_PATH`；恢复前会在目标 `backups/` 创建预恢复备份。

## 11. 静态资源

- `GET /assets/{path}`：前端静态模块、样式与 locale 资源。
- `GET /`、`GET /projects/...` 等非 `/api` 路径：返回 `index.html` 以支持前端路由。
- `GET /build-info.json`：由 `frontend/build.mjs` 生成，包含版本、构建时间与文件列表。
- `/api/*` 的未知路径始终返回 JSON 错误，不回退到前端页面。

## 12. AI Provider 请求与响应协议

### 12.1 通用请求与重试

所有协议均以 JSON POST 到 Provider 配置的地址。请求头包含 `Content-Type: application/json`、`Accept: application/json`，配置了 API Key 时加 `Authorization: Bearer <key>`，并附带额外请求头（值仅服务端使用）。默认超时 30 秒，`max_retries` 默认 2，即最多尝试 3 次；网络错误、超时、HTTP 408/429/5xx 会指数退避重试（单次等待上限 2 秒，优先采用 `Retry-After`）；HTTP 401/403 与其他 4xx 不重试。重试耗尽或鉴权失败返回 `AI_REQUEST_FAILED`，响应不是合法 JSON 或不符合协议返回 `AI_RESPONSE_INVALID`。

- `openai_responses`：POST `<base_url>/responses`，使用 OpenAI Responses API 的 `input` 结构；文本提取兼容 `output_text` 和 `output[].content[].text`。
- `openai_chat`：POST `<base_url>/chat/completions`，使用 `messages` 数组；文本提取自 `choices[0].message.content`。
- 这两种协议会根据证据附加 `input_image`/`image_url` 与音频输入块；模型必须返回纯文本，文本内容再按任务解析为 JSON。
- `custom_http`：POST 配置的 `base_url`（不再拼接路径）。

### 12.2 `custom_http` 基础请求

```json
{
  "task": "quality",
  "system": "系统提示词",
  "user": "用户提示词（含场景与输出 JSON 约束）",
  "model": "provider.model"
}
```

`task` 为 `quality`、`match`、`translation` 或 `provider_connectivity`。连通性测试只验证 HTTP 与基本响应结构，不执行真实翻译、质检或匹配。

响应必须是 2xx JSON，且 `text` 为非空字符串：

```json
{"text": "{\"verdict\":\"pass\",\"summary\":\"...\",\"issues\":[]}"}
```

对于翻译、质检和匹配任务，`text` 本身必须是可解析的 JSON 字符串；它不允许直接返回嵌套对象（需序列化进 `text`）。

<a id="revoice-quality-v1"></a>

### 12.3 质检多模态协议 `revoice-quality-v1`

当且仅当请求同时满足“绑定有效 + 任务开启该模态 + Provider 能力位开启”时，`custom_http` 请求会附带：

```json
{
  "task": "quality",
  "system": "...",
  "user": "{...用户提示词 JSON 字符串...}",
  "model": "...",
  "protocol": "revoice-quality-v1",
  "modalities": ["text", "image", "audio"],
  "evidence": {
    "images": [
      {"mime_type": "image/jpeg", "data_base64": "/9j/4AAQ..."}
    ],
    "audio": [
      {"mime_type": "audio/wav", "data_base64": "UklGR..."}
    ]
  }
}
```

- `modalities` 始终包含 `text`；启用视觉时追加 `image`，启用音频时追加 `audio`。
- `evidence.images` 是均匀采样帧的 JPEG；`evidence.audio` 是选中分段的原声/配音 WAV 对，按对顺序发送，每项只含 `mime_type` 与 `data_base64`。
- 图片/音频清单（文件名、时间点、角色、哈希等）只出现在 `user` 提示词字符串中，供模型对齐上下文，不重复放进 `evidence`。
- 未发送任何图片/音频时不附加 `protocol`、`modalities` 和 `evidence` 字段（仍可发送文本 AI 评审）。
- Provider 若声明 `capabilities.vision/audio` 但任务请求未开启，或任务开启但 Provider 未声明能力，则不发送对应模态并写入降级条目；在 UI 中会显示隐私告知和实际发送数量。

质检响应（解析 `text` 后）：

```json
{
  "verdict": "pass | warn | fail",
  "summary": "非空总结",
  "issues": [
    {
      "segment_id": "可选；为空或必须是本次快照中的段 ID",
      "severity": "info | warn | fail",
      "category": "非空分类",
      "message": "非空问题说明"
    }
  ]
}
```

校验规则：`verdict` 必须是三者之一；`summary` 非空；`issues` 必须是数组、最多 100 条；`segment_id` 非空时必须在有效 ID 集合内；`severity` 和 `category`/`message` 均需合法非空。任何校验失败都会让 AI 部分失败并产生 `AI_FAILED` 降级，不会丢失规则检查结果。所有问题文案按创建任务时的 `ui_language` 要求输出。

翻译响应（解析 `text` 后）：

```json
{"translations": [{"id": "segment-id", "text": "译文"}]}
```

必须恰好覆盖本批所有期望 ID，不能缺失、重复、出现未知 ID 或返回空译文；否则任务失败且该批及此前批次都不写入。

<a id="revoice-match-v1"></a>

### 12.4 匹配多模态协议 `revoice-match-v1`

`custom_http` 执行匹配任务时，只有当本次确实发送了画面帧或语音片段，请求体才附加 `protocol`、`modalities` 与 `evidence`；否则与 12.2 的基础请求相同（`task` 为 `match`）：

```json
{
  "task": "match",
  "system": "匹配系统提示词",
  "user": "{...匹配上下文 JSON 字符串...}",
  "model": "provider.model",
  "protocol": "revoice-match-v1",
  "modalities": ["text", "image", "audio"],
  "evidence": {
    "images": [
      {"mime_type": "image/jpeg", "data_base64": "/9j/4AAQ..."}
    ],
    "audio": [
      {"mime_type": "audio/wav", "data_base64": "UklGR..."}
    ]
  }
}
```

- `modalities` 始终包含 `text`；发送画面帧时追加 `image`，发送 TTS 片段时追加 `audio`。
- `evidence.images` 是均匀抽样的 JPEG 帧；`evidence.audio` 是选中的 TTS 短片段 WAV，元素只含 `mime_type` 与 `data_base64`。
- `user` 是 JSON 字符串，包含视频信息（`id`/`filename`/`duration_ms`/`width`/`height`/`fps`/`has_audio`）、`timeline_mode`、`source_language`、`content_language`、`ui_language`、`qa_focus`、`local_checks`、`modalities`、`evidence_manifest`、`required_dimensions`、`weights`、`thresholds` 和 `segments`（`id`/`idx`/`start_ms`/`end_ms`/`duration_ms`/`text`）。`evidence_manifest` 只描述证据文件、时间点、分段、字节数、SHA-256 等，不重复包含 base64。
- 只有实际发送帧时 `visual` 才是必需维度，只有实际发送语音片段时 `audio` 才是必需维度；`semantic` 与 `timing` 始终必需。调用 `custom_http` 时 `required_dimensions` 以 JSON 数组给出；OpenAI 协议沿用同一份文本约束。
- 匹配响应必须是 `text` 中的纯 JSON（允许 Markdown 代码围栏，提取后解析）：

```json
{
  "summary": "非空总体结论",
  "dimensions": {
    "semantic": {"score": 0.82, "confidence": 0.9, "reason": "理由"},
    "timing": {"score": 0.74, "confidence": 0.8, "reason": "理由"},
    "visual": {"score": 0.55, "confidence": 0.7, "reason": "理由"},
    "audio": {"score": 0.8, "confidence": 0.75, "reason": "理由"}
  },
  "segments": [
    {
      "id": "text-0",
      "match_score": 0.58,
      "confidence": 0.7,
      "verdict": "partial",
      "category": "timing",
      "reason": "非空原因",
      "visual_summary": "可选；对该段的画面观察"
    }
  ]
}
```

校验规则：

- 顶层必须是对象，`summary` 非空；`dimensions` 的键集合必须**恰好等于** `required_dimensions`，不得缺少或包含未请求维度；每个维度必须有有限数值 `score`、`confidence`（`0..1`，拒绝布尔值、字符串、`NaN`/无穷）和非空 `reason`。
- `segments` 必须恰好覆盖全部输入分段 ID：不能缺失、重复或出现未知 ID；每段 `match_score`/`confidence` 为 `0..1` 有限数值，`verdict` 为 `match|partial|mismatch`，`category` 为 `none|content|timing|visual|audio` 且非 `match` 段不能为 `none`，`reason` 非空；可选 `visual_summary` 必须为字符串。
- 任一校验失败都视为 `AI_RESPONSE_INVALID`，匹配报告标记 `ai_status=failed`、`status=degraded`、`verdict=null`、`match_score=null`、`confidence=0`，只保留本地检查，不写入部分 AI 结论。网络/鉴权/重试等失败按 `AI_REQUEST_FAILED` 处理，同样生成降级报告。
- 降级与未发送模态由服务端计算并写入 `evidence.degradations`，不依赖供应商响应。

## 13. 错误码索引

- 通用：`VALIDATION_ERROR`、`NOT_FOUND`、`METHOD_NOT_ALLOWED`、`INTERNAL_ERROR`、`CONFIRMATION_REQUIRED`、`PATH_TRAVERSAL`、`UNSUPPORTED_LANGUAGE`、`SETTING_INVALID`、`SCHEMA_TOO_NEW`。
- 项目/媒体：`PROJECT_NOT_FOUND`、`PROJECT_ACTIVE_TASKS`、`MEDIA_NOT_FOUND`、`MEDIA_IN_USE`、`MEDIA_INVALID`、`MEDIA_TOO_LARGE`、`MEDIA_EMPTY`、`NO_MEDIA`、`NO_AUDIO`、`NOT_VIDEO_MEDIA`。
- 转写/分段：`TRANSCRIPTION_NOT_FOUND`、`TRANSCRIPTION_NOT_CURRENT`、`HISTORY_READONLY`、`SEGMENT_NOT_FOUND`、`SEGMENT_NOT_IN_CURRENT`、`REVISION_CONFLICT`、`NO_SEGMENTS`。
- 字幕/产物/引擎：`SUBTITLE_FORMAT_INVALID`、`SUBTITLE_CONTENT_INVALID`、`ARTIFACT_NOT_FOUND`、`ARTIFACT_CORRUPT`、`ENGINE_UNAVAILABLE`、`TASK_CANCELLED`、`TASK_INTERRUPTED`。
- 声音/TTS：`VOICE_NOT_FOUND`、`VOICE_DELETED`、`VOICE_NAME_REQUIRED`、`VOICE_TEXT_REQUIRED`、`CONSENT_REQUIRED`、`VOICE_AUDIO_INVALID`、`VOICE_TOO_SHORT`、`VOICE_TOO_LONG`、`VOICE_SILENT`、`TTS_TEXT_EMPTY`、`TTS_NOT_GENERATED`。
- 独立文本转语音：`SPEECH_TEXT_REQUIRED`、`SPEECH_TEXT_TOO_LONG`、`SPEECH_GENERATION_NOT_FOUND`、`SPEECH_AUDIO_NOT_FOUND`（另复用既有的 `VALIDATION_ERROR`、`VOICE_NOT_FOUND`、`VOICE_DELETED`、`ENGINE_UNAVAILABLE`）。
- Provider/AI：`PROVIDER_NOT_FOUND`、`PROVIDER_DELETED`、`PROVIDER_BINDING_INVALID`、`PROVIDER_INVALID`、`PROVIDER_PROTOCOL_INVALID`、`ROLE_INVALID`、`NO_TRANSLATION_PROVIDER`、`NO_QUALITY_PROVIDER`、`NO_MATCH_PROVIDER`、`AI_REQUEST_FAILED`、`AI_RESPONSE_INVALID`、`AI_PROVIDER_UNSUPPORTED`、`SECRET_STORE_UNAVAILABLE`。
- 任务：`TASK_NOT_FOUND`、`TASK_NOT_CANCELLABLE`、`TASK_NOT_RETRYABLE`。
- 配音/质检：`NO_DUBBING_SNAPSHOT`、`SNAPSHOT_NOT_FOUND`、`REPORT_NOT_FOUND`。
- AI 匹配：`MATCH_TEXT_REQUIRED`、`MATCH_TEXT_TOO_LONG`、`MATCH_REPORT_NOT_FOUND`、`MATCH_AUDIO_NOT_FOUND`、`NO_MATCH_PROVIDER`。
- 备份/维护/恢复：`BACKUP_NOT_FOUND`、`INVALID_BACKUP_NAME`、`BACKUP_INVALID`、`BACKUP_IN_USE`、`RESTORE_UNSAFE_PATH`、`RESTORE_MANIFEST_INVALID`、`RESTORE_ACTIVE_TASKS`、`MAINTENANCE_BLOCKED`、`ACTIVE_TASKS`。

## 14. 安全与隐私边界

- 服务无鉴权，只监听 `127.0.0.1`；不要把端口暴露到不可信网络。
- API Key 只存于操作系统凭据库；额外请求头值存库但只写不读，不会出现在 API 响应、日志或异常文本中。全量备份可能包含 Provider 配置与额外请求头值，不包含 API Key。
- 上传文件路径先经文件名清理与数据目录解析，拒绝路径逃逸；备份恢复拒绝绝对路径、`..` 与越界 zip 成员。
- 质检默认不发送图片/音频；证据以报告目录落盘且可由用户清理；清理后报告仍保留规则与 AI 文字结论。
- AI 匹配仅发送文本、均匀抽样的少量 JPEG 帧与短 TTS WAV 片段；不发送完整视频或完整音频。抽样证据和完整分段 TTS 保存在 `projects/<project_id>/match/<report_id>/evidence/`，可由用户清理；清理后报告仍保留结论、逐段结果、降级与文字理由。
- 匹配分数与置信度是模型输出经固定权重/阈值汇总和证据因子修正后的辅助判断，不等同于人工验收结论；模型调用受 Provider 能力位、绑定状态与隐私开关共同约束。
- 不记录请求体、音频内容或密钥日志；不接入 CDN、外部字体或远程前端资源。
