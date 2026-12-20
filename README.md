# Revoice Lite

本地 AI 配音工作台 · Windows 独立桌面端

Revoice Lite 把素材导入、转写、翻译、克隆配音、独立文本转语音、字幕与成片导出、本地质检和备份维护放进一个桌面应用。界面、Python 运行时、ffmpeg、faster-whisper 与 Qwen3-TTS 权重随应用安装，安装后不依赖系统浏览器；转写、克隆合成、配音、字幕导出和本地质检不需要云端服务商。

## 下载安装

### 推荐：在线安装器（约 2.5 MB）

**[下载 Revoice Lite v0.3.0 在线安装器](https://github.com/xiaojinyi1/Revoice-Lite/releases/download/v0.3.0/Revoice-Lite-0.3.0-x64-Online.exe)**

也可以打开 [v0.3.0 Release 页面](https://github.com/xiaojinyi1/Revoice-Lite/releases/tag/v0.3.0) 查看全部发布资产与说明。

1. 在 Windows 10/11 x64 上运行 `Revoice-Lite-0.3.0-x64-Online.exe`，选择安装目录。
2. 安装器自动从本仓库 Release 下载约 3.97 GiB 的完整资源，逐片校验 SHA-256，再安装独立桌面端。请保持联网，支持断点续传。
3. 安装完成后从桌面或开始菜单启动 **Revoice Lite**，即可离线使用已内置的本地引擎和模型。

**空间要求：** 安装后约 6.54 GiB；在线安装过程中下载缓存、还原的安装包与程序会短暂同时存在。安装目录与缓存位于同一磁盘时建议至少预留约 **12.6 GiB**；安装到另一块盘时，安装盘约需 **7.1 GiB**，缓存盘约需 **6.0 GiB**。安装成功后临时缓存会自动清理。

## 安装前须知

- **Windows 10/11 x64**。已在本机 NVIDIA RTX 5050 Laptop GPU（8 GB 显存）环境完成验证；其他硬件上首次加载模型或处理较长素材可能需要更长时间。
- 当前安装包**未做商业代码签名**，Windows SmartScreen 可能提示“Windows 已保护你的电脑／未知发布者”。请先核对下方 SHA-256，确认来源可信后再选择“更多信息 → 仍要运行”；不要关闭整个系统的安全防护。
- 在线安装器需要访问 GitHub Releases。若下载较慢或中断，已下载的部分会保留，重新运行安装器可继续。
- 卸载请使用 Windows“已安装的应用”。卸载不会删除你的个人项目、声音与作品数据。

## 在线安装器校验

文件名：`Revoice-Lite-0.3.0-x64-Online.exe`  
大小：`2,591,232` 字节  
SHA-256：

```text
37808dffd830b3df1102efd7a3b173dd8c3234f02b62790b1ed2515ac7af5186
```

PowerShell 校验示例：

```powershell
(Get-FileHash -Algorithm SHA256 .\Revoice-Lite-0.3.0-x64-Online.exe).Hash.ToLower()
```

安装器会自动核对每个发布分片、还原后的整包以及在线清单的 SHA-256。完整资产校验值见 [SHA256SUMS.txt](https://github.com/xiaojinyi1/Revoice-Lite/releases/download/v0.3.0/SHA256SUMS.txt)。

## 本地能力与 API 的边界

- **无需服务商 API：** 项目与版本管理、媒体导入、faster-whisper 转写、Qwen3-TTS 声音克隆、独立文本转语音、本地配音合成、字幕/音轨/成片导出、本地程序性质检、备份与维护。
- **需要自行配置服务商：** AI 翻译、AI 语义质检、AI 多模态内容匹配。应用不会内置任何 API 密钥，也不会把内容发送给未配置或未授权的服务商。

请仅使用拥有合法权利与必要同意授权的媒体和声音素材。模型中各组件的许可与第三方声明随安装保留，详见发布包；本仓库仅用于发布安装器与下载资源。
