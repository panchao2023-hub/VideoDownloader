# 视频下载器

一个独立的 Windows 桌面视频下载工具。界面使用 PySide6，下载、解析与音视频合并由 yt-dlp 和 FFmpeg 完成。

版本变化见 [更新记录](CHANGELOG.md)。

![界面预览](docs/ui-preview.png)

## 当前功能

- 粘贴网页地址并读取标题、作者、时长和可用清晰度
- 下载最佳画质，或限制到 4K、1440P、1080P、720P、480P、360P
- 默认输出兼容性更好的 MP4，也可选择保持原格式、MKV 或 WebM
- 提取 MP3、M4A、Opus 音频
- 下载人工字幕或自动字幕；字幕接口受限时继续完成视频下载并给出提示
- 内置抖音网页验证，不要求另外安装 Firefox
- 可选读取 Chrome、Edge、Firefox 浏览器 Cookie 作为备用方案
- 自动检查并安装 yt-dlp 官方稳定版更新，支持手动检查和关闭自动更新
- 可选文件名规则、下载限速、播放列表范围、封面与媒体信息嵌入
- 使用下载记录跳过已经成功保存过的视频，避免重复下载
- 一次添加多个链接，使用持久化任务队列顺序下载、取消或重试；成功任务自动移出队列
- 自动重试临时网络错误，并使用指数退避避免连续请求
- 可搜索下载历史，支持重新下载和打开文件位置；重试成功后自动清理同一链接的旧失败记录
- 集中设置默认目录、命名、限速、重试次数和更新策略
- 自动检查软件 GitHub Release，下载并验证更新包后安全重启替换
- 实时显示下载进度、速度、剩余时间和分片进度
- 取消任务、保留 `.part` 文件以便续传

不支持绕过 Widevine、FairPlay、PlayReady 等 DRM。请只下载你有权保存的内容。

## 开发运行

在 PowerShell 中进入项目目录：

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python app.py
```

项目会按以下顺序查找 yt-dlp：

1. `tools/yt-dlp.exe`
2. 系统 `PATH` 中的 `yt-dlp`
3. 当前 Python 环境中的 `yt_dlp` 模块

FFmpeg、ffprobe 和 Deno 会先在 `tools` 目录查找，再检查系统 `PATH`。

## 外部工具

- [yt-dlp Releases](https://github.com/yt-dlp/yt-dlp/releases)
- [yt-dlp 推荐的 FFmpeg Builds](https://github.com/yt-dlp/FFmpeg-Builds/releases)
- [Deno 安装说明](https://docs.deno.com/runtime/getting_started/installation/)

完整的 YouTube 支持目前需要受支持的 JavaScript 运行时，yt-dlp 推荐 Deno。将 `deno.exe` 放入 `tools` 目录即可由软件自动发现。

抖音等网站可能要求最近生成的 Cookie。默认选择“内置抖音验证”：首次分析抖音链接时，软件会打开独立的抖音网页窗口；完成网站要求的验证码或登录后即可返回下载器，不要求视频在内置窗口中成功播放。部分 Windows 版本的 Qt WebEngine 无法解码抖音使用的 H.264 视频，但这不影响 Cookie 验证以及 yt-dlp 下载。登录状态保存在本软件自己的数据目录，不会读取 Chrome、Edge 或 Firefox。

交给 yt-dlp 的临时 Cookie 文件只包含抖音域名数据，并会在每次分析或下载任务结束后删除。只有 yt-dlp 成功分析或下载后，界面才会标记“验证成功”。Cookie 失效时软件不会反复自动打开验证页，可一键清除内置网页数据、重启并重新验证。Chrome、Edge、Firefox 仍作为备用来源，但需要用户明确选择；软件不会自动读取外部浏览器 Cookie。

项目依赖会同时安装 `curl_cffi`，为 yt-dlp 提供浏览器请求模拟支持。自动字幕由视频网站的独立接口提供，遇到 HTTP 429 时表示该字幕接口暂时限流；软件会保留已经下载的视频，不再把整个任务误报为失败。建议只选择需要的字幕语言，稍后再重试字幕。

## yt-dlp 自动更新

默认启用自动更新，软件启动后每 6 小时最多检查一次 [yt-dlp 官方 GitHub Releases](https://github.com/yt-dlp/yt-dlp/releases)。右上角“更新”菜单可以立即检查，或关闭自动安装。

新版本不会覆盖安装包内置的 yt-dlp。软件会下载官方 `yt-dlp.exe` 和 `SHA2-256SUMS`，验证 SHA-256 后再原子安装到当前用户的数据目录，并只保留当前版本和上一版本用于回退。更新文件损坏、下载中断或清单无效时会被忽略，并自动回退到安装包内置版本。自动更新不会修改 FFmpeg、Deno 或软件主程序。

## 软件更新、队列与历史

软件会定期检查本项目的 GitHub Release。发现新版本后由用户确认是否下载；完整便携包会根据 GitHub Release 提供的 SHA-256 进行校验。便携版安装更新时会先保留当前程序目录作为上一版本备份，再替换并重启。源码运行模式只提示新版本，不会自动覆盖项目文件。

任务队列保存在当前 Windows 用户的数据目录中，意外退出后未完成任务会恢复为等待状态。下载历史使用本地 SQLite 保存任务标题、链接、结果和文件位置，最多保留 2000 条记录。队列与历史都不会保存 Cookie、账号或密码。

## 测试

```powershell
python -m pytest -q
```

测试默认不访问公开视频站点。

## 构建 Windows 便携版

先安装开发与打包依赖：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

确保 `tools\deno.exe` 存在，并且 FFmpeg、ffprobe 位于 `tools` 目录或系统 `PATH`，然后运行：

```powershell
.\build-portable.ps1
```

脚本会获取官方 `yt-dlp.exe`，将 Qt WebEngine、FFmpeg、ffprobe 和 Deno 一起打包，并生成：

- `dist\VideoDownloader\VideoDownloader.exe`：便携版程序目录
- `release\VideoDownloader-v<版本>-win-x64.zip`：可发送给其他 Windows 10/11 64 位电脑的完整压缩包

必须分发并完整解压整个目录，不能只复制单个 EXE。目标电脑无需安装 Python、Firefox、FFmpeg 或 Deno。第三方组件的许可证说明见 `THIRD_PARTY_NOTICES.md`。

如果已经在 Windows 证书存储中安装代码签名证书，可以传入证书指纹：

```powershell
.\build-portable.ps1 -CertificateThumbprint "证书 SHA-1 指纹"
```

脚本会调用 Windows SDK 的 `signtool.exe` 完成 SHA-256 签名、可信时间戳和签名验证。仓库中的 GitHub Actions 会在提交时运行测试，并在推送与应用版本一致的 `vX.Y.Z` 标签时自动构建和上传 Windows Release；正式签名仍需要仓库维护者提供证书。
