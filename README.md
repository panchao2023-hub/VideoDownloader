# 视频下载器

一个独立的 Windows 桌面视频下载工具。界面使用 PySide6，下载、解析与音视频合并由 yt-dlp 和 FFmpeg 完成。

版本变化见 [更新记录](CHANGELOG.md)。

![界面预览](docs/ui-preview.png)

## 当前功能

- 粘贴或直接拖拽网页地址（含分享文本中的链接）即可自动解析，异步读取视频缩略图、标题、作者、时长、可用清晰度及各档位预估体积
- 分析与下载进程独立运行：下载期间可继续粘贴/解析新视频并随时加入队列
- 动态匹配当前视频实际支持的清晰度档位；默认输出高兼容 MP4（优先 H.264 编码，手机/微信/旧电脑可直接播放），也可选择自动原格式、MKV 或 WebM
- 提取 MP3、M4A、Opus 音频
- 下载人工字幕或自动字幕；字幕接口受限时继续完成视频下载并给出提示
- 内置多站点安全网页验证（支持抖音验证、B站扫码解锁 1080P/4K 高清、小红书、快手与 YouTube 登录），按域名隔离临时提供 Cookie，无需关闭外部浏览器
- 支持导入本地 Netscape 格式 `cookies.txt` 文件，或可选读取 Chrome、Edge、Firefox 浏览器 Cookie 作为备用方案
- 支持配置全局网络代理并一键“测试连接”（跟随系统代理、`direct` 直连、`http://`、`https://`、`socks5://`、`socks5h://`），统一作用于视频解析、下载、封面加载与在线更新
- 自动检查并安装 yt-dlp 官方稳定版更新，缺失时自动从官方发布源下载并补充 FFmpeg（含 ffprobe）与 Deno 运行环境（全程 SHA-256 校验），支持手动补齐与关闭自动安装
- 支持多 P / 播放列表按标题可视化勾选集数下载，并实时显示当前下载集数进度
- 智能防重复下载：自动跳过已保存内容并提供一键“播放视频”或“重新下载一份”；从历史重新下载、提取音频或原文件已删除时自动豁免拦截，且不在下载文件夹生成隐藏归档文件
- 一次添加多个链接，使用持久化任务队列顺序下载、取消或重试；下载时自动回填真实视频标题，未完成旧队列在下次启动时显式询问是否继续
- 自动重试临时网络错误，并使用指数退避避免连续请求
- 防抖搜索下载历史，支持重新下载并在 Windows 资源管理器中直接高亮定位已下载文件；重试成功后自动清理同一链接的旧失败记录
- 集中设置默认目录、命名、限速、网络代理、重试次数和更新策略
- 自动检查软件 GitHub Release（支持 Release 资产 digest 与 `SHA256SUMS` 双重校验来源），支持随时取消正在下载的更新包，下载校验通过后安全备份并重启替换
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

项目会按以下优先级顺序查找 yt-dlp：

1. 当前用户数据目录中已通过 SHA-256 校验的自动更新版本（`%LOCALAPPDATA%\LocalVideoTools\VideoDownloader\updates\yt-dlp-*.exe`）
2. 项目 `tools/yt-dlp.exe`（便携版还会查找内置 `_internal/tools/yt-dlp.exe`）
3. 当前 Python 环境中的 `yt_dlp` 模块（源码运行模式：`python -m yt_dlp`）
4. 系统 `PATH` 中的 `yt-dlp`

FFmpeg、ffprobe 和 Deno 按以下优先级查找：

1. 项目 `tools` 目录（及便携版 `_internal/tools`）
2. 当前用户数据目录中已通过 SHA-256 校验的自动补充版本（`%LOCALAPPDATA%\LocalVideoTools\VideoDownloader\updates\ffmpeg` 与 `...\deno`）
3. 系统 `PATH`

## 网站访问、代理与外部工具

- [yt-dlp Releases](https://github.com/yt-dlp/yt-dlp/releases)
- [yt-dlp 推荐的 FFmpeg Builds](https://github.com/yt-dlp/FFmpeg-Builds/releases)
- [Deno 安装说明](https://docs.deno.com/runtime/getting_started/installation/)

完整的 YouTube 支持目前需要受支持的 JavaScript 运行时，yt-dlp 推荐 Deno。默认开启自动补充依赖，也可手动将 `ffmpeg.exe`、`ffprobe.exe`、`deno.exe` 放入 `tools` 目录。

### Cookie 来源说明

- **内置抖音验证（推荐）**：首次分析或下载抖音链接时，软件会打开独立的抖音网页窗口；完成网站要求的验证码或登录后点击“已完成网页操作，返回并校验”即可返回下载器，不要求视频在内置窗口中成功播放。部分 Windows 版本的 Qt WebEngine 无法解码抖音使用的 H.264 视频，但这不影响 Cookie 验证以及 yt-dlp 下载。交给 yt-dlp 的临时 Cookie 文件只包含抖音域名数据，并会在任务结束后自动删除；只有 yt-dlp 成功分析或下载后界面才会标记“验证成功”。
- **导入本地 `cookies.txt`**：对于需要登录态的其他站点，可使用浏览器扩展导出标准 Netscape 格式的 `cookies.txt`，在主窗口“Cookie 来源”中选择“导入本地 cookies.txt”并选中该文件。软件会校验文件格式有效性，仅在本地传给 yt-dlp，不会将 Cookie 内容写入队列或历史数据库。
- **外部浏览器备用项**：可选 Chrome、Edge、Firefox，仅在用户明确选择时读取，使用前建议完全退出对应浏览器以防数据库锁定。

### 网络代理说明

在右上角“设置 → 网络代理”中可按需配置：

- **留空（默认）**：跟随当前系统的环境变量或系统代理设置
- **`direct`**：强制直连，忽略系统代理（向 yt-dlp 传递 `--proxy ""`）
- **自定义代理地址**：支持 `http://host:port`、`https://host:port`、`socks5://host:port`、`socks5h://host:port`（不可包含账号密码或路径参数）

项目依赖会同时安装 `curl_cffi`，为 yt-dlp 及 SOCKS5 在线更新请求提供支持。自动字幕由视频网站的独立接口提供，遇到 HTTP 429 时表示该字幕接口暂时限流；软件会自动降级为无字幕重试一次并保留已下载的视频。

## yt-dlp 更新与缺失依赖自动补充

默认启用自动更新与缺失依赖自动补充：

- **yt-dlp 自动更新**：软件启动后每 6 小时最多检查一次 [yt-dlp 官方 GitHub Releases](https://github.com/yt-dlp/yt-dlp/releases)。下载官方 `yt-dlp.exe` 和 `SHA2-256SUMS`，验证 SHA-256 后再原子安装到当前用户的数据目录，并保留当前版本与上一版本用于回退。
- **FFmpeg / Deno 自动补充**：当检测到 `FFmpeg`（含 `ffprobe`）或 `Deno` 缺失时，软件会自动连接官方 GitHub Releases（`yt-dlp/FFmpeg-Builds` 与 `denoland/deno`）流式下载对应架构压缩包，验证 SHA-256 后安全提取并原子安装到 `%LOCALAPPDATA%\LocalVideoTools\VideoDownloader\updates\`，全程复用软件代理配置并支持随时取消。也可在右上角“更新 → 立即补齐缺失依赖”手动触发，或在“设置 → 安全与更新策略”中关闭自动补充。

## 软件更新、队列与历史

软件会定期检查本项目的 GitHub Release。发现新版本后由用户确认是否下载；完整便携包会验证 GitHub Release 提供的 SHA-256（若 Release 资产未附带 `digest` 字段，则自动下载并解析同版本的 `SHA256SUMS` 校验文件）。下载过程中可随时取消；便携版安装更新时会先保留当前程序目录作为上一版本备份，再替换并重启。源码运行模式只提示新版本，不会自动覆盖项目文件。

任务队列保存在当前 Windows 用户的数据目录中，意外退出后未完成任务会恢复为等待状态并在下次启动时提示用户选择是否继续。下载历史使用本地 SQLite 保存任务标题、链接、结果和文件位置，最多保留 2000 条记录。队列与历史都不会保存 Cookie、账号或密码。

## 静态检查与测试

```powershell
python -m ruff check app.py video_downloader tests
python -m mypy app.py video_downloader tests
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

脚本会获取并校验官方 `yt-dlp.exe`，动态注入 EXE 版本元数据、剔除未使用的重型 Qt 模块，将 Qt WebEngine、FFmpeg、ffprobe 和 Deno 一起打包，并生成：

- `dist\VideoDownloader\VideoDownloader.exe`：便携版程序目录
- `release\VideoDownloader-v<版本>-win-x64.zip`：可发送给其他 Windows 10/11 64 位电脑的完整压缩包
- `release\SHA256SUMS`：发布压缩包对应的 SHA-256 校验清单

必须分发并完整解压整个目录，不能只复制单个 EXE。目标电脑无需安装 Python、Firefox、FFmpeg 或 Deno。第三方组件的许可证说明见 `THIRD_PARTY_NOTICES.md`。

如果已经在 Windows 证书存储中安装代码签名证书，可以传入证书指纹：

```powershell
.\build-portable.ps1 -CertificateThumbprint "证书 SHA-1 指纹"
```

脚本会调用 Windows SDK 的 `signtool.exe` 完成 SHA-256 签名、可信时间戳和签名验证。仓库中的 GitHub Actions 会在提交时运行 `ruff`、`mypy` 与单元测试，并在推送与应用版本一致的 `vX.Y.Z` 标签时自动构建并上传便携版压缩包与 `SHA256SUMS`；正式签名仍需要仓库维护者提供证书。
