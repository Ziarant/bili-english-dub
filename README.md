# Bili English Dub

把 B 站视频的语音替换成英语配音，并叠加英文字幕。支持官方 Windows 客户端注入和 Chrome 扩展。识别、翻译和音色克隆在本机完成，只下载音频轨。

当前版本：0.2.1 · Windows 10/11 · RTX 3060 12GB 实测 · MIT License

## 功能

- 官方 Windows 客户端注入（CDP 9229）与 Chrome MV3 扩展，共用同一套 UI 和后端。
- 长视频滚动生成：按约 20–45 秒切块，首块就绪即可播放，后续块边播边生成。
- faster-whisper 语音识别、批量机器翻译、Chatterbox Turbo 零样本音色克隆。
- Web Audio 关闭原声，保留英语独立音量；字幕叠加，支持 SRT 下载。
- 后端启动时在后台预加载 Whisper 与 TTS，模型跨任务复用。

不含 B 站视频、成片、截图、字幕原文和运行数据；公开的只有代码、文档和聚合指标。

## 性能

测试环境：RTX 3060 12GB，Windows，CUDA。完整数据见 [samples/README.md](samples/README.md)。

| 场景 | 结果 |
|---|---|
| 短片段预览，45 秒，Multilingual | 总耗时 90.1 秒（含加载），8 句，音色相似度 0.870，回听 WER 0.0 |
| Turbo 合成基准，8 句 / 40.16 秒音频 | 19.66 秒，RTF 0.49，平均音色相似度 0.831 |
| 259 秒整片滚动，Turbo | 9 块 / 40 句 / 0 句失败；总耗时 102.4 秒（含首次加载），约 2.5 倍实时；预热后块 RTF 0.21–0.44；平均音色相似度 0.729；回听 WER 7.97% |
| 755 秒视频（BV1R119zgEAs）的前 120 秒，Turbo，升级前冷启动 | 首块 201 秒；第二块 29.6 秒原声用时 18.0 秒（块 RTF 0.61） |
| 755 秒视频的前 120 秒，Turbo，0.2.1 预热后 | 首块 16.5 秒（提交到可用 18.6 秒）；4 块 / 20 句 / 0 句失败；整段 88.5 秒；块 RTF 0.69–0.76；平均音色相似度 0.919 |

RTF 是生成时间除以音频时长，越小越快。0.2.1 的启动预热与共享 Whisper 用于减少冷启动和切换视频时的等待；实际时间取决于 GPU、磁盘缓存和首次加载。

按 0.2.1 实测的块 RTF 0.69–0.76 估算，755 秒整片约需 9–10 分钟生成，短于 12.6 分钟播放时长。这是前 120 秒实测的外推，整条视频没有跑完整。前 120 秒的完整数据见 [samples/efficiency-bv1r119.json](samples/efficiency-bv1r119.json)。

## 环境

- Windows 10/11 x64，Python 3.12。
- NVIDIA GPU，12GB 显存（RTX 3060 实测）；可用 `BILI_DUB_DEVICE=cpu`，但速度很慢。
- Node.js 22+（仅桌面注入桥需要）、FFmpeg、Git。
- 磁盘约 12GB（模型约 7.7GB，另有 Python/CUDA 环境）。
- 桌面方式需要官方 Windows 哔哩哔哩客户端 1.10.0.2235，安装在标准目录（`E:\Program Files\哔哩哔哩\bilibili\`、`C:\...` 或 `D:\...`）或已在运行。

## 安装

```powershell
git clone https://github.com/Ziarant/bili-english-dub.git
cd bili-english-dub
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -U pip

# CUDA 版 PyTorch（验证版本 2.6.0+cu126）
.\.venv\Scripts\python.exe -m pip install "torch==2.6.0+cu126" "torchaudio==2.6.0+cu126" --index-url https://download.pytorch.org/whl/cu126
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 下载模型（ModelScope，约 7.7GB）；最小集合用 --set turbo --set whisper
.\.venv\Scripts\python.exe .\scripts\download_models.py

# 只检查模型文件
.\.venv\Scripts\python.exe .\scripts\download_models.py --check

# 检查环境（只读；可加在安装后或排错时运行）
.\.venv\Scripts\python.exe .\skills\bili-english-dub\scripts\check_env.py
```

确认 CUDA 可用：

```powershell
.\.venv\Scripts\python.exe -c "import torch; print(torch.__version__, torch.cuda.is_available())"
```

如果 `chatterbox-tts` 把 torch 换成了 CPU 版，请重新安装对应的 CUDA wheel。模型目录为 `models/chatterbox-turbo/`（默认引擎，约 2.9GB）、`models/chatterbox/`（Multilingual 回退，约 3.2GB）和 `models/faster-whisper-turbo/`（ASR，约 1.55GB）。下载器默认从 ModelScope 获取；`--source huggingface` 可选，但在当前网络未验证。

## 使用

### 官方桌面客户端

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-bili-dub.ps1
```

也可以双击 `start-bili-dub.cmd`。启动器会启动后端（8766）和注入桥，必要时用本地调试端口 9229 重启 B 站客户端；不修改 `app.asar`。如果客户端已带调试端口运行，不会重启。

打开普通投稿视频，点击右上角「EN 英语配音」，或在视频画面上右键。面板里的选项：

| 选项 | 行为 |
|---|---|
| 从当前进度看到结尾 | 从当前播放位置生成到片尾 |
| 从片头滚动到结尾 | 从 0 秒生成到片尾 |
| 前 30 / 45 / 60 秒 | 生成指定长度的预览 |
| 从当前进度起 45 秒 | 从当前位置取 45 秒预览 |

点击生成后视频会暂停，首块就绪时自动定位到起点并播放。工具栏显示「已预生成至 mm:ss」。播放到未生成区域时视频自动暂停并显示等待提示，新块到达后自动恢复。按钮包括「停止生成」「还原原声 / 启用英语配音」「静音英语 / 恢复英语音量」和「SRT 字幕」。切换到其他视频会取消当前生成会话。

### Chrome 扩展

1. 只启动后端：`powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-backend.ps1`。
2. 打开 `chrome://extensions`，开启开发者模式，加载未打包扩展，选择 `extension/`。
3. 打开或刷新 B 站视频页。点右上角「EN 英语配音」或右键使用扩展菜单。
4. 可在扩展弹窗中确认后端地址（默认 `http://127.0.0.1:8766`）和健康状态。

Chrome/Edge 稳定版需要在扩展页手动加载；命令行 `--load-extension` 只适用于 Playwright Chromium 或 Chrome for Testing。更新前端文件后请刷新 B 站页面。

### 停止

```powershell
# 停止后端与注入桥，不关闭 B 站客户端
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\stop-bili-dub.ps1

# 同时关闭带调试端口的 B 站客户端；之后用官方快捷方式打开即恢复原生启动
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\stop-bili-dub.ps1 -StopBilibili
```

日志在 `runtime/logs/`。日志可能包含视频标题、字幕和请求信息，不要公开分享。

## 配置

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `BILI_DUB_DEVICE` | `auto` | `auto` / `cuda` / `cpu` |
| `BILI_DUB_TTS` | `auto` | `auto`（优先 Turbo，可回退 Multilingual）/ `turbo` / `multilingual` |
| `BILI_DUB_PREWARM` | `1` | 后端启动时后台加载 Whisper 与 TTS；设为 `0` 关闭 |
| `BILI_DUB_TRANSLATOR` | `auto` | `auto` / `edge` / `llm` |
| `BILI_DUB_LLM_BASE_URL`、`_API_KEY`、`_MODEL` | 空 | OpenAI 兼容翻译接口的 `/v1` 根地址、密钥、模型名 |
| `BILI_DUB_GLOSSARY_FILE` | `runtime/glossary.json` | `source_fixes` 纠错与 `terms` 术语保护；示例见 [config/glossary.kpl.example.json](config/glossary.kpl.example.json) |
| `BILI_DUB_MODELS_DIR` | `models` | 模型根目录 |
| `BILI_DUB_TURBO_DIR`、`BILI_DUB_CHATTERBOX_DIR`、`BILI_DUB_WHISPER_DIR` | 各自 `models/*` 子目录 | 单独覆盖模型目录 |
| `BILI_DUB_FFMPEG` | 自动查找 | ffmpeg 可执行文件路径 |
| `BILI_DUB_MAX_STRETCH` | `1.5` | 单句最大保音高加速倍数 |
| `BILI_DUB_MAX_CLIP_SECONDS` | `7200` | 单任务最大范围（秒） |
| `BILI_DUB_STREAM_FIRST_TARGET` / `_MIN` / `_MAX` | `22` / `14` / `32` | 首块目标时长与范围（秒） |
| `BILI_DUB_STREAM_TARGET` / `_MIN` / `_MAX` | `30` / `18` / `45` | 后续块目标时长与范围（秒） |
| `BILI_DUB_STREAM_CONTEXT_PAD` | `1.2` | 每块 ASR 上下文余量（秒） |
| `BILI_DUB_STREAM_CHUNK_BITRATE` | `96k` | 音频块 AAC 码率 |
| `BILI_DUB_RUNTIME_DIR` | `runtime` | 任务和日志目录 |
| `BILI_DUB_PORT` | `8766` | 后端端口；当前启动脚本和扩展弹窗默认使用 8766，修改时需同步调整 |

启用 LLM 翻译：

```powershell
$env:BILI_DUB_TRANSLATOR = 'llm'
$env:BILI_DUB_LLM_BASE_URL = 'https://example.com/v1'
$env:BILI_DUB_LLM_API_KEY = '<key>'
$env:BILI_DUB_LLM_MODEL = '<model>'
```

## API

后端地址 `http://127.0.0.1:8766`，FastAPI 文档在 `/docs`。

```http
GET  /health
POST /api/jobs
GET  /api/jobs/{id}
POST /api/jobs/{id}/cancel
GET  /api/jobs/{id}/blocks/{index}/audio
GET  /api/jobs/{id}/audio
GET  /api/jobs/{id}/subtitles
GET  /api/jobs/{id}/manifest
```

创建滚动任务：

```powershell
$body = @{ bvid = 'BV1wRC9z7Ebf'; start = 0; stream = $true } | ConvertTo-Json
$job = Invoke-RestMethod 'http://127.0.0.1:8766/api/jobs' -Method Post -ContentType 'application/json' -Body $body
$job.id
```

创建预览任务用 `duration`，例如 `{ bvid = '...'; start = 0; duration = 45 }`。`force = $true` 跳过已完成任务的缓存。可选字段：`page`、`title`、`source_lang`、`cookies`；Cookie 不写入任务记录。

`GET /health` 返回模型文件、GPU、当前任务和 `warmup` 状态（`starting` / `loading` / `ready` / `error` / `disabled`）。滚动任务的 `result.blocks[]`、`cues[]` 和 `readyUntil`（绝对视频时间）会随生成增加；块音频地址是 `/api/jobs/{id}/blocks/{index}/audio`。预览结果包含 `audioUrl`、`cues` 和一个单元素 `blocks`。任务状态包括 `queued`、`preparing`、`streaming`、`done`、`cancelled`、`error`。

## 目录

```text
backend/         FastAPI、任务队列、下载、ASR、翻译、TTS、预览与滚动管线
extension/       Chrome MV3 扩展与共享 UI（core.js / core.css）
desktop/         桌面适配与 CDP 注入桥
scripts/         启停脚本、模型下载、环境检查、演示导出
skills/          Agent Skill 包
docs/            工作总结与调研
samples/         公开聚合指标（不含媒体）
tests/           离线单元测试
config/          术语表示例
```

主要模块：`backend/streaming.py` 负责滚动切块与发布，`backend/pipeline.py` 负责短片段，`backend/tts.py` 管引擎与音色参考，`extension/core.js` 管播放器、字幕和缓冲等待。更详细的设计见 [docs/WORK_SUMMARY.md](docs/WORK_SUMMARY.md) 和 [skills/bili-english-dub/references/architecture.md](skills/bili-english-dub/references/architecture.md)。

## Agent Skill

`skills/bili-english-dub/` 是可直接被支持 `SKILL.md` 的 agent 加载的技能包：

- `SKILL.md`：任务路由、操作流程、约束与验证清单。
- `references/architecture.md`：后端、滚动状态机、数据结构、播放器同步。
- `references/operations.md`：安装、模型下载、命令、API、排错。
- `scripts/check_env.py`：只读环境检查。

把该目录复制到你的 agent 的 skills 目录，或让 agent 直接读取本仓库。示例请求：

> 使用 bili-english-dub skill 检查环境，并给这条 B 站视频开启从当前进度到结尾的英语配音。

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

20 项离线单元测试通过，不需要 GPU 或模型。端到端结果与原始数据见 [samples/README.md](samples/README.md)、[259 秒滚动摘要](samples/stream-259-summary.json)、[回听 QA](samples/stream-259-qa.json) 和 [Turbo 基准](samples/turbo-benchmark.json)。

## 已知限制

- 不是逐字同传。滚动模式需要先准备首块，之后才能播放；生成落后于播放时播放器会暂停等待。
- 已完整验证 259 秒整片滚动和 90 秒回归；更长视频受 `MAX_CLIP_SECONDS=7200` 限制，30 分钟以上未压测。
- 默认翻译使用免费 Edge 端点，专名和口语可能译错；259 秒测试 WER 7.97%，40 句中有 21 句变速、3 句裁尾。可改用 LLM 和术语表。
- 音色为克隆近似。259 秒平均 VoiceEncoder 余弦相似度 0.729；单个会话只用一个参考音色，多人或噪声会降低效果。更看重音色可设 `BILI_DUB_TTS=multilingual`，但速度较慢。
- 官方客户端只在 1.10.0.2235 上验证；客户端升级可能改变调试端口行为。桌面端自动续播在客户端内未单独验证，自动开播、跨块和缓冲恢复已在 Chrome 扩展验证。
- 主要适配普通 UGC 投稿的公开 `view`/`playurl`；番剧、直播、课程和付费内容未完整适配。其他 GPU 和 CPU 速度未系统评估。
- 背景是 `(L-R)/2` 侧声道，不是人声分离；无法移除视频里烧录的字幕。
- Chrome 扩展在 Playwright Chromium 中验证，未上架商店。

## 隐私与版权

- 后端只监听 `127.0.0.1:8766`，桌面调试端口是 `127.0.0.1:9229`；不要把这两个端口暴露到外网。
- Cookie 只用于本机后端请求 B 站音频，不保存到任务 JSON。运行记录在 `runtime/`，已被 Git 忽略。
- 原视频、成片、音频、截图、字幕原文和回听原文不随仓库发布；`samples/` 只保留聚合指标。`.gitignore` 排除了模型、运行数据、`.env` 和这些媒体文件。
- 模型、翻译服务和 B 站内容遵循各自条款。本项目不绕过会员、付费或版权限制。

## 许可与第三方

代码使用 [MIT License](LICENSE)。

- [Chatterbox](https://github.com/resemble-ai/chatterbox)（Resemble AI，MIT）及 `ResembleAI/chatterbox-turbo` 权重
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper)（MIT）与 `mobiuslabsgmbh/faster-whisper-large-v3-turbo`
- FFmpeg、FastAPI、uvicorn、soundfile、librosa、Node.js

## 文档与问题

- [工作总结](docs/WORK_SUMMARY.md)
- [开源方案调研](docs/RESEARCH.md)
- [Agent Skill](skills/bili-english-dub/SKILL.md)
- [Issues](https://github.com/Ziarant/bili-english-dub/issues)
