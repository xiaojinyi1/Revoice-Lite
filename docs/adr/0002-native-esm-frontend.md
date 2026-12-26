# ADR 0002：零依赖原生 ES Modules 前端与 Node 内置测试

- 状态：已接受
- 相关文件：`frontend/package.json`、`frontend/build.mjs`、`frontend/src/`、`frontend/tests/`

## 背景

需求要求三语界面（简体中文、英文、日文）、无硬编码界面文案、前端可测试可构建，并由后端静态托管、支持离线使用。原方案假定使用 Vite 构建；但当前工作环境离线，无法安装 npm 依赖，也不应引入 CDN、远程字体或打包器下载。

现有环境只有 Node.js（24.14.0）与 Python，足以运行原生浏览器 ES Modules 和 Node 内置测试运行器。

## 决定

1. 前端采用**零运行时依赖的原生 ES Modules + CSS**，不使用 Vite、React、打包器或第三方 CDN。
2. 使用自行实现的小型路由/状态模块（`frontend/src/core.js`、`app.js`）和手写的页面模块；动态导入和多页面交互都用浏览器原生能力。
3. 三语资源为 `frontend/src/locales/{zh-CN,en,ja}.js`，通过 `frontend/src/i18n.js` 的 `t()` 和 `localizeError()` 统一读取；`validateLocales()` 强制三语键集合一致且非空。
4. 前端测试使用 Node 内置 `node:test`/`node:assert`，覆盖 i18n、工具函数、路由、API 请求与错误解析、UI 本地化、页面模块结构；`frontend/package.json` 的 `test` 为 `node --test`。
5. 构建由 `frontend/build.mjs` 完成：校验三语键集合，递归复制 `frontend/index.html` 与 `frontend/src/**` 到 `src/revoice_lite/static/`（`assets/` 下），写 `build-info.json`，并校验入口文件存在。后端通过 `/assets` 静态挂载和 SPA fallback 托管。
6. 修改前端后**必须**重新执行 `npm run build`；不提供开发服务器/HMR，避免引入额外依赖。

## 备选方案与取舍

- **Vite（原方案）**：需要 npm 在线安装，当前环境无法下载依赖；且构建产物会引入额外工具链和历史缓存，测试环境下不可控。放弃。
- **CDN/远程字体加载**：违背离线可用要求，且可能与隐私边界冲突。放弃。
- **在后端模板里拼 HTML**：会导致三语资源和页面结构难以测试复用，也无法保持前端开发与后端解耦。放弃。
- **Node 测试替代浏览器测试**：本方案接受其限制：Node 测试验证纯模块逻辑与页面/结构契约，不自动执行浏览器布局/交互；真实浏览器人工验收仍列在验收清单，不能由 Node 测试替代。

## 后果

- 无自动依赖升级、无打包压缩和 HMR；页面源码直接由浏览器加载，修改后必须重新构建并由后端验证静态资源。
- 所有 UI 文案必须经过 `t()`；新增语言需同时更新 `frontend/src/i18n.js`、三份 locale、后端 `SUPPORTED_UI_LANGUAGES`/校验和测试，并在 `frontend/src/locales/` 提供资源。
- Node 内置测试不会启动真实 Chromium，无法发现 CSS 溢出、浏览器兼容性差异或文件选择器问题；这些留在人工验收清单。
- `frontend/scripts/check-i18n-usage.mjs` 是可选的开发辅助检查；正式门禁由 `frontend/tests/i18n.test.mjs` 和构建脚本保证。
- 构建脚本使用 Node 文件系统 API 手工递归复制，避免依赖 `fs.cpSync` 在当前环境下出现的静默退出问题（见 `docs/iterations.md`）。
