# Bili English Dub · B 站视频英语配音

把正在播放的 B 站视频换成 **英语语音 + 英文字幕**，保留原画面与说话人的音色特征。提供两条入口：**官方 Windows 客户端注入** 与 **Chrome MV3 扩展**。0.2.0 起加入 **长视频滚动预生成**：首块就绪即可开播，后续音频块按播放进度提前生成并缓存，不必等整片完成。

> 版本 **0.2.0** · 代码 MIT License · Windows 10/11 主路径 · 已在 RTX 3060 12GB 上验证
>
> **公开仓库说明**：本仓库不包含任何 B 站原视频、成片、音频、截图、字幕原文、回听转写或本机运行数据。`samples/` 只发布不含第三方内容的聚合指标；`models/`、`runtime*/`、`.venv/` 等都在 `.gitignore` 中。

[项目概览](#项目概览) · [实测结果](#实测结果) · [快速开始](#快速开始) · [使用方式](#使用方式) · [配置项](#配置项) · [HTTP API](#http-api) · [工作原理与代码结构](#工作原理与代码结构) · [Agent Skill](#agent-skill) · [测试](#测试) · [已知限制](#已知限制)

## 项目概览

这个项目解决两个问题：

1. **把 B 站视频变成英语配音**：本地后端识别原语音 → 翻译成英语 → 用原说话人的一段清晰语音做零样本音色克隆 → 对齐原时间轴 → 混入轻量原片背景 → 在播放器中替换原声并叠英文字幕。ASR、翻译和 TTS 都在本机完成，只下载音频轨，不上传视频。
2. **长视频不用等整片**：0.2.0 用“滚动预生成”代替整片一次性生成。按约 20–45 秒切成音频块，每块一就绪就发布；首块开始播放后，后续块继续在后台生成，工具栏显示已预生成到的位置；播放追平时自动暂停等待，下一块到达后自动续播。

### 从 0.1.0 到 0.2.0 做了什么

| 版本 | 核心工作 | 关键结果 |
|---|---|---|
| 0.1.0 | 打通官方桌面客户端注入、Chrome MV3 扩展、本地 ASR/翻译/音色克隆/对齐/混音、音画同步与字幕叠层；完成 45 秒真实预览与回听 QA | 45 秒预览总耗时 90.1 秒（含加载）；8 句；音色相似度 0.870；回听 WER 0.0 |
| 0.2.0 | 引入 Chatterbox Turbo；修复长任务被单句 TTS 异常拖垮；新增滚动会话、按块发布/缓存/续播、自动缓冲等待与恢复、停止生成与切视频自动取消；新增 18 项离线单测与长片实测 | **259 秒整片滚动：9 块 / 40 句 / 0 失败，102.4 秒全部生成完（约 2.5×实时）**；回听 WER 7.97%；扩展端自动开播、跨块续播、缓冲/恢复与取消验证通过 |

更完整的工作过程、问题定位和决策记录见 [docs/WORK_SUMMARY.md](docs/WORK_SUMMARY.md)；开源方案调研见 [docs/RESEARCH.md](docs/RESEARCH.md)。

### 特性

- **两种入口共用同一套 UI 与后端**：桌面注入通过 CDP 9229 预加载 `extension/core.js` 与 `desktop/adapter.js`；Chrome 扩展通过 service worker 取回音频并缓存为 `blob:` URL。不修改官方客户端的 `app.asar`。
- **本地优先**：后端只监听 `127.0.0.1:8766`；只下载音频轨；B 站 Cookie 只用于请求本机后端的音频地址，不写入任务 JSON；视频画面由原播放器继续播放。
- **高保真音色克隆**：默认 Chatterbox **Turbo**（英语，约 2.9GB 权重，低步数解码），保留 **Multilingual** 回退；参考音频取自原片，并非从预置音色里猜。
- **完整字幕与对齐**：faster-whisper 带词时间戳，短句合并、长句按词拆分；按句槽做保音高变速（最大 1.5×），允许借用句间空隙，最后才裁尾；生成 SRT 与英文字幕叠层。
- **可配置翻译**：默认微软 Edge 免密钥批量翻译（MyMemory 单句回退）；可接 OpenAI 兼容 LLM；`source_fixes` 纠错词与 `terms` 占位符术语保护。
- **长视频滚动**：块边界选在低能量切点；单句 TTS 失败先拆句重试、仍失败就跳过并计数，不拖垮整单；取消时保留已生成的块。
- **播放器细节**：Web Audio GainNode 关闭原声（不触碰官方播放器会联动清零音量的 `video.muted`）；独立英语音量与静音；跟随播放/暂停/拖动/倍速；追平边界自动缓冲并续播。
- **可复用 Agent Skill**：[`skills/bili-english-dub/`](skills/bili-english-dub/SKILL.md) 可被支持 `SKILL.md` 的 agent 直接加载，用于安装、操作、排障和二次开发。

## 实测结果

> 所有数据来自本机真实运行；公开仓库只提供聚合指标，原始音视频、字幕原文与运行日志不进仓库。

| 测试 | 配置 | 结果 |
|---|---|---|
| 0.1.0 短片段预览（45 秒，BV1PkC7zSE2z） | Multilingual，CUDA | 90.1 秒（含模型加载）；8 句；音色相似度 **0.870**；回听 119/119 词、**WER 0.0** |
| Turbo 微基准（同一段 9.07 秒参考、同一组 8 句译文） | Chatterbox Turbo，RTX 3060 | 生成 40.16 秒音频仅耗时 **19.66 秒**（RTF **0.49**，冷加载 15.49 秒）；平均音色相似度 **0.831** |
| Multilingual 对照 | 同上 | 约 70 秒生成；平均相似度约 0.87。Turbo 是速度与音色的折中 |
| 90 秒滚动回归（BV1wRC9z7Ebf） | Turbo，`stream=true, start=0` | 3 块 / 15 句，0 失败；总耗时 54.2 秒（含冷加载） |
| **259.1 秒整片滚动（BV1wRC9z7Ebf）** | Turbo，`stream=true, start=0`，从片头到片尾 | **9 块 / 40 句，0 失败；102.4 秒全部生成完（含首次加载，约 2.5×实时）**；预热后块级 RTF 0.21–0.44；平均音色相似度 **0.729**；回听 389 词 / 385 听到 / 31 次编辑，**WER 7.97%**；21/40 句变速、3/40 句裁尾 |
| 扩展端端到端（Playwright Chromium + MV3） | 隔离后端 8770，同一条 259 秒视频 | 热启动约 13 秒首块就绪并自动开播；跨块切换音轨（约 0.03 秒同步差）；跳到未生成区（80.2 秒）自动暂停并显示“等待下一段…”，后台覆盖 86.9 秒后自动恢复；点停止后后台 `cancelled`、UI 回到可重试 |
| 官方桌面端 0.2.0 接入 | 强制重载当前播放页后加载新 core；45 秒滚动测试 | 新界面/新范围选项加载；45 秒任务 2 块 / 7 句、0 失败；按本机 `8766` 块 URL 加载音轨（readyState=4），字幕与状态同步正常。测试时视频原本暂停，因此未在该客户端进一步验证自动续播；自动开播、跨块与自动缓冲由扩展端验证 |
| 离线单元测试 | 无 GPU | **18/18 通过**（Cookie 头注入防护、术语保护、TTS 文本拆分、切块/裁剪等） |

口径：音色相似度是 Chatterbox VoiceEncoder 余弦值，不等于人工听感评分；回听 WER 是“英语 ASR 重新转写合成音轨再与字幕逐词比较”的模型链自检，不是人工校对。逐块数据与复现环境见 [samples/README.md](samples/README.md)。

已公开的聚合指标：

- [259 秒滚动实测摘要](samples/stream-259-summary.json)（块时间轴、耗时、相似度、WER）
- [259 秒回听 QA](samples/stream-259-qa.json)
- [Turbo 基准](samples/turbo-benchmark.json)

## 快速开始

### 前置条件

- **Windows 10/11 x64**（当前主路径；Chrome 扩展 + 后端在其他系统未验证）。
- **Python 3.12**（已测）、**Node.js 22+**（仅桌面注入桥需要；Chrome 扩展不需要 Node）、**FFmpeg**（`C:\ffmpeg\bin\ffmpeg.exe` 或 PATH 中可找到）、**Git**。
- **NVIDIA GPU / 12GB 显存**已实测（RTX 3060）。CPU 回退存在（`BILI_DUB_DEVICE=cpu`）但很慢；其他 GPU 未系统评估。
- 磁盘约 12GB 可用（模型约 7.7GB + CUDA/Python 环境），下载模型与 pip 安装需要网络。
- 桌面客户端路径：官方哔哩哔哩 Windows 客户端 **1.10.0.2235**，需在标准安装目录（`E:\Program Files\哔哩哔哩\bilibili\`、`C:\...` 或 `D:\...`）或当前正在运行；启动器会从运行进程路径兜底。

### 1. 获取代码与虚拟环境

```powershell
git clone https://github.com/Ziarant/bili-english-dub.git
cd bili-english-dub
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -U pip
```

### 2. 安装 CUDA 版 PyTorch 与依赖

验证环境为 `torch==2.6.0+cu126`、`torchaudio==2.6.0+cu126`（CUDA 12.6 wheel）。先装 CUDA wheel，再装 `requirements.txt`：

```powershell
.\.venv\Scripts\python.exe -m pip install "torch==2.6.0+cu126" "torchaudio==2.6.0+cu126" --index-url https://download.pytorch.org/whl/cu126
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

网络无法访问 PyTorch 官方源时，可使用可信镜像（本项目验证时使用过南京大学镜像；镜像可用性随环境变化）。若 `chatterbox-tts` 安装时把 torch 替换为 CPU 版，请重装对应 CUDA wheel。然后确认：

```powershell
.\.venv\Scripts\python.exe -c "import torch; print(torch.__version__, torch.cuda.is_available())"
```

应输出 `2.6.0+cu126 True`（或你的 CUDA 版本 + `True`）。

### 3. 下载模型（约 7.7GB）

仓库提供了已验证来源（ModelScope）的并行分段下载器，带文件大小校验：

```powershell
.\.venv\Scripts\python.exe .\scripts\download_models.py
# 只下最小集合（Turbo + Whisper，约 4.5GB）：
# .\.venv\Scripts\python.exe .\scripts\download_models.py --set turbo --set whisper
# 只检查已有文件：
.\.venv\Scripts\python.exe .\scripts\download_models.py --check
```

模型放置位置（脚本默认根目录下 `models/`，也可用环境变量覆盖）：

| 目录 | 来源仓库（ModelScope） | 用途 | 大小 |
|---|---|---|---|
| `models/chatterbox-turbo` | `ResembleAI/chatterbox-turbo` | 默认英语引擎（T3 + MeanFlow decoder） | ~2.9GB |
| `models/chatterbox` | `ResembleAI/chatterbox` | 可选 Multilingual 回退（`BILI_DUB_TTS=multilingual`） | ~3.2GB |
| `models/faster-whisper-turbo` | `mobiuslabsgmbh/faster-whisper-large-v3-turbo` | ASR（faster-whisper large-v3-turbo） | ~1.55GB |

如果 ModelScope 也不可达，可从 Hugging Face 对应仓库（`ResembleAI/chatterbox-turbo`、`ResembleAI/chatterbox`、`mobiuslabsgmbh/faster-whisper-large-v3-turbo`）整仓下载到同名目录（本项目验证时 HF API 在本机网络不可达，未走通此路径；下载器也可试 `--source huggingface`）。缺文件时先跑 `--check`。

然后运行只读环境检查：

```powershell
.\.venv\Scripts\python.exe .\skills\bili-english-dub\scripts\check_env.py
```

它会检查 Python 包、CUDA、FFmpeg、Node、三套模型文件和本地服务；缺少必需项时返回非零退出码。

### 4. 启动

**官方桌面客户端（主入口）**

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-bili-dub.ps1
```

也可以双击 `start-bili-dub.cmd`。启动器会：

1. 清除 `ELECTRON_RUN_AS_NODE`（否则在 Electron/DSH 的终端里，B 站可能被当成普通 Node 启动而报 `bad option`）；
2. 在 `127.0.0.1:8766` 启动后端；
3. 启动 `desktop/bridge.mjs`，通过本地调试端口 `9229` 向客户端注入 UI；
4. 若客户端未带调试端口运行，则正常关闭并用 `--remote-debugging-port=9229 --remote-allow-origins=* --no-sandbox` 重启；登录数据与历史保留，`app.asar` 不会被修改。

启动后打开任意普通投稿视频：播放器右上角出现「EN 英语配音」，或直接在视频画面上右键（Shift+右键保留 B 站/系统原生菜单）。首次加载页面或更新代码后建议按 F5 重新加载当前视频页。

**仅用 Chrome 扩展**

1. 只启动后端：`powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-backend.ps1`（或双击 `start-backend.cmd`）。
2. 打开 `chrome://extensions` → 开启右上角「开发者模式」→「加载已解压的扩展程序」→ 选择仓库的 `extension/` 目录。Chrome/Edge 稳定版只能用这个界面侧载（命令行 `--load-extension` 只适用于 Playwright Chromium/Chrome for Testing）。
3. 打开或刷新 B 站视频页；点视频右上角「EN 英语配音」，或右键使用扩展菜单。
4. 点工具栏扩展图标，在弹窗确认后端地址（默认 `http://127.0.0.1:8766`）与健康状态。

**停止 / 还原**

```powershell
# 只停后端与注入桥，不关闭 B 站客户端
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\stop-bili-dub.ps1
# 若想连本次带调试端口的客户端也关掉，可加 -StopBilibili；此后用官方原快捷方式打开即恢复原生启动
```

日志位于 `runtime/logs/`：`launcher.log`、`backend.out.log`、`backend.err.log`、`bridge.out.log`、`bridge.err.log`、`bridge-status.json`。不要公开分享这些日志（可能含视频标题、请求信息和转写）。

## 使用方式

### 面板选项

| 选项 | 行为 |
|---|---|
| **从当前进度看到结尾（边看边生成 · 推荐）** | 从当前播放位置建滚动会话到片尾；点击生成时视频暂停，首块就绪后自动定位到起点并播放（若点击前视频在播放） |
| **从片头滚动到结尾（边看边生成）** | 从 0 秒建立滚动会话到片尾；会把播放位置定位到片头 |
| 前 45 秒（快速试听）/ 前 30 秒 / 前 60 秒 | 短片段预览；整段生成完自动切换英语配音 |
| 从当前进度起 45 秒 | 从当前位置取 45 秒预览 |

> 新用户默认选中「从当前进度看到结尾」；老用户若此前选过前 45 秒，仍保留该选择，可在下拉框里手动切换。

面板按钮：

- **生成英语配音** / **重新生成**：创建任务；`force` 会绕过相同参数已完成任务的缓存。
- **停止生成**：只在活动的流式任务中出现；后端在当前句/块边界停下并保留已生成块，已取消部分仍可试听。
- **还原原声 / 启用英语配音**：切换英语音轨。
- **静音英语 / 恢复英语音量**：独立于原播放器的英语音量控制；面板关闭后浮动按钮也显示状态。
- **SRT 字幕**：下载当前已生成的英语字幕；流式任务进行中也可用。

### 滚动生成时会发生什么

1. 点击生成后，状态从“准备 00:00–00:29 的英语配音（识别原声）…”开始；进度数字表示已生成到的全片覆盖比例，不是“任务完成时间比例”。
2. 首块就绪（冷启动通常约 10–30 秒；已加载引擎的热启动约十几秒）后自动开播；状态/工具栏显示「已预生成至 mm:ss」与句数。
3. 后续块在后台继续生成。生成快于播放时预生成持续领先；如果播放追平边界，视频自动暂停、工具栏变为「等待下一段…」并显示缓冲提示，等新块到达会自动继续。
4. 若当前视频原本处于用户暂停状态，首块就绪后不会擅自开始播放；按播放即可从当前块继续。手动拖动到未生成区域会按同样逻辑等待。
5. 切到另一个视频页会自动取消旧会话；也可以手动「停止生成」。后端在每句合成前、每块开始前检查取消标记，因此停止可能等当前句完成。

### 播放与字幕

- 英语音轨按块播放；到块末尾自动切到下一个已生成块（块边界选在低能量切点）。
- 原声关闭用 Web Audio GainNode，只压原音频通路；英文音量独立控制。不要把它改成 `video.muted=true`，官方客户端会联动把 `video.volume` 清零。
- 英语字幕是画面叠层；视频本身烧录的中文字幕无法去掉。
- 拖出所选范围（如预览 45 秒之后）会自动恢复原声。

## 配置项

可设置系统/进程环境变量，或写进启动终端环境；没有自动读取 `.env` 的机制。常用变量：

| 变量 | 默认 | 作用 |
|---|---|---|
| `BILI_DUB_DEVICE` | `auto` | `auto` / `cuda` / `cpu` |
| `BILI_DUB_TTS` | `auto` | `auto`（优先 Turbo，缺权重回退 Multilingual）/ `turbo` / `multilingual` |
| `BILI_DUB_TRANSLATOR` | `auto` | `auto` / `edge` / `llm` |
| `BILI_DUB_LLM_BASE_URL` | 空 | OpenAI 兼容 `/v1` 根地址（不含 `/chat/completions`） |
| `BILI_DUB_LLM_API_KEY` | 空 | LLM API 密钥（不要提交到仓库） |
| `BILI_DUB_LLM_MODEL` | 空 | 模型名；三个 LLM 变量齐全才启用 |
| `BILI_DUB_GLOSSARY_FILE` | `runtime/glossary.json` | `source_fixes` + `terms` 术语表；示例见 [config/glossary.kpl.example.json](config/glossary.kpl.example.json) |
| `BILI_DUB_MODELS_DIR` | `models` | 模型根目录 |
| `BILI_DUB_TURBO_DIR` / `BILI_DUB_CHATTERBOX_DIR` / `BILI_DUB_WHISPER_DIR` | 各自 `models/*` 子目录 | 模型目录覆盖 |
| `BILI_DUB_FFMPEG` | 自动查找 | ffmpeg 可执行文件路径 |
| `BILI_DUB_MAX_STRETCH` | `1.5` | 单句最大保音高加速倍数 |
| `BILI_DUB_MAX_CLIP_SECONDS` | `7200` | 单个任务最大范围（秒） |
| `BILI_DUB_BACKGROUND_GAIN` / `BILI_DUB_VOICE_GAIN` | `0.55` / `0.95` | 背景与人声增益 |
| `BILI_DUB_STREAM_FIRST_TARGET` / `_MIN` / `_MAX` | `22` / `14` / `32` | 首块目标与边界（秒） |
| `BILI_DUB_STREAM_TARGET` / `_MIN` / `_MAX` | `30` / `18` / `45` | 后续块目标与边界（秒） |
| `BILI_DUB_STREAM_CONTEXT_PAD` | `1.2` | 每块 ASR 上下文余量（秒） |
| `BILI_DUB_STREAM_CHUNK_BITRATE` | `96k` | 音频块 AAC 码率 |
| `BILI_DUB_RUNTIME_DIR` | `runtime` | 任务与日志目录（默认按仓库根目录） |
| `BILI_DUB_PORT` | `8766` | 后端端口；**当前脚本与扩展弹窗默认写死 8766**，改端口需同步调整 `scripts/start-backend.ps1`、`scripts/start-bridge.ps1`、扩展 popup 默认值与桌面 `adapter.js` |

示例：临时切回 Multilingual（更慢，音色略好）：

```powershell
$env:BILI_DUB_TTS = 'multilingual'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-bili-dub.ps1
```

使用 LLM 翻译：

```powershell
$env:BILI_DUB_TRANSLATOR = 'llm'
$env:BILI_DUB_LLM_BASE_URL = 'https://你的兼容服务/v1'
$env:BILI_DUB_LLM_API_KEY = '<你的密钥>'
$env:BILI_DUB_LLM_MODEL = '你的模型名'
```

术语表示例：

```json
{
  "source_fixes": { "识别错的词": "纠正后的词" },
  "terms": { "专有名词": "Proper Noun" }
}
```

`source_fixes` 在翻译前替换 ASR 文本；`terms` 会被替换为占位符，翻译后还原，避免专有名词被翻译坏。详见 `backend/translate.py` 与示例文件。

## HTTP API

后端监听 `127.0.0.1:8766`，提供 FastAPI 文档 `/docs`。

```http
GET  /health
POST /api/jobs
GET  /api/jobs?limit=20
GET  /api/jobs/{id}
POST /api/jobs/{id}/cancel
GET  /api/jobs/{id}/audio
GET  /api/jobs/{id}/blocks/{index}/audio
GET  /api/jobs/{id}/subtitles
GET  /api/jobs/{id}/wav
GET  /api/jobs/{id}/manifest
```

### 创建任务

```powershell
# 长视频滚动：从 0 秒到片尾；首块就绪后结果即可用
$body = @{ bvid = 'BV1wRC9z7Ebf'; page = 1; start = 0; stream = $true; force = $true } | ConvertTo-Json
$job = Invoke-RestMethod -Uri 'http://127.0.0.1:8766/api/jobs' -Method Post -ContentType 'application/json' -Body $body
$job.id

# 短片段预览：从 0 秒开始 45 秒
$body = @{ bvid = 'BV1PkC7zSE2z'; start = 0; duration = 45 } | ConvertTo-Json
```

请求体字段：`bvid` 或 `url`（含 BV 号）、`page`（默认 1）、`start`（秒，默认 0）、`duration`（预览用；滚动任务通常省略，表示到片尾）、`stream`（`true` 为滚动会话）、`force`（绕过已完成任务的缓存）、`title`、`source_lang`、`cookies`（可选；桌面端/扩展会自动附上；API 调用者可用 `{name,value,domain}` 数组，Cookie 不落盘到任务 JSON）。

轮询 `GET /api/jobs/{id}`：`status` 取值 `queued`、`resolving`、`preparing`、`streaming`、`done`、`cancelled`、`error`（预览任务还会出现 `transcribing` 等阶段）；`progress` 与 `step`/`message` 供界面显示。

### 结果结构

- **预览任务**：`result.audioUrl`（完整 m4a）、`result.cues`、`result.voice`、`result.segments`，并带一个单元素 `result.blocks`（`audioUrl: /api/jobs/{id}/audio`、`start`/`end`、`cues`）。
- **滚动任务**：`result` 在生成期间逐步增长：
  - `blocks[]`：`index`、`start`/`end`（**绝对视频时间**）、`duration`、`audioUrl`（`/api/jobs/{id}/blocks/{index}/audio`）、`cues`、`segments`；
  - `cues[]`：到目前为止所有英语字幕（`start`/`end` 绝对时间、`text`）；
  - `readyUntil`：当前可播放到的绝对视频时间（不是块内时间）；
  - `segments`、`failedSegments`、`timeStretchedSegments`、`truncatedSegments`、`voice.engine`、`voice.similarity`、`ttsDevice`、`asrDevice` 等；`streaming`、`complete`、`blocksCount`、`elapsedSeconds` 在结束时给出。
- 旧版本保存的预览结果没有 `blocks` 也兼容：前端按 `audioUrl` 合成一个块。

`/api/jobs/{id}/subtitles` 与 `/manifest` 只要有 result/cues 就可返回（可用于滚动中）；`/audio` 与 `/wav` 仍要求任务已完成。块音频使用不可变缓存，字幕用 `no-store`。

## 工作原理与代码结构

```text
官方 B 站客户端（Electron, CDP :9229）                Chrome B 站页面（MV3）
  预加载 core.js + desktop/adapter.js                    content.js → background.js → localhost
                       \                                  /
                        v                                v
                  FastAPI 后端 127.0.0.1:8766（单 GPU 安全 worker）
                    ├─ bili.py       公开 view/playurl → 只下载音频流
                    ├─ media.py      FFmpeg 提取 16k 分析轨 / 24k 背景轨；编码；时长
                    ├─ transcribe.py faster-whisper large-v3-turbo（CUDA float16）带词时间戳、合并/切分
                    ├─ translate.py  Edge 批量翻译 / MyMemory 回退 / OpenAI 兼容 LLM；术语保护
                    ├─ tts.py        Chatterbox Turbo（默认）或 Multilingual；模型跨任务复用
                    ├─ pipeline.py   短片段一次性生成 → dub.wav / dub.m4a / en.srt / result.json
                    ├─ streaming.py  滚动块：切点 → 逐块 ASR/翻译/TTS/对齐/混音/编码 → 发布 block
                    ├─ jobs.py       持久化 FIFO 队列、取消标记、状态；server.py REST/CORS/音频块接口
                    └─ models/       chatterbox-turbo（必需）、chatterbox（可选）、faster-whisper-turbo（必需）
                       ↓
                  播放器：按当前视频时间选块；Web Audio GainNode 关闭原声；HTMLAudio 播放英语块；
                  跟随播放/暂停/拖动/倍速；英文字幕叠层；追平 readyUntil 自动暂停并在新块到达后恢复
```

### 滚动块算法

1. 一次性下载并解码所选范围（默认到片尾）的 16k 单声道与 24k 立体声 WAV。
2. 用 50ms RMS 能量包络在目标时长附近选最低能量点切块：首块目标约 22 秒（14–32 秒），后续约 30 秒（18–45 秒），尽量落在停顿处。剩余时长小于块上限 +1.2 秒时直接用片尾。
3. 每块用带 1.2 秒上下文的 ASR，只保留时间中点落在本块的原始片段，再在块内做短句合并/长句拆分；翻译这些句组。
4. 第一个有语音的块固定会话参考音色（Turbo 参考需 >5 秒）；之后每块复用该参考。
5. 逐句合成：先整句重试；失败则拆成句号/分号/逗号小句重试；仍失败就跳过这一句并计入 `failedSegments`，继续生成。
6. 本块内对齐：句槽约束，最多 1.5× 保音高加速，允许用到下一句起点前 0.03 秒，仍超限才裁尾；淡入淡出后叠加到块时长的英语音轨。
7. 读取同时间段的 24k 立体声原片，混入侧声道背景 `(L-R)/2`（增益 0.55），写 `audio.wav`，编码 AAC `audio.m4a`（默认 96kbps）。
8. 发布块：追加 `result.blocks[]` 与本块字幕、更新 `readyUntil = 块绝对结束时间`、写 SRT、更新进度与 `job.json`；随后继续下一块。

块状态机（任务级）：`queued → preparing/streaming → done | cancelled | error`。取消在每句合成前和每块开始前检查；已经发布的块会保留。

### 短片段预览

与上面类似，但不分块：整段 ASR → 翻译 → 用选出的参考音频逐句克隆 → 对齐 → 混背景 → 输出 `dub.m4a` 和 SRT；结果里只有一个长度为 1 的 `blocks`。预览已完成任务按相同参数缓存，`force=true` 强制重生成。

### 播放器同步关键点

- 原声静音用 `AudioContext + MediaElementAudioSourceNode + GainNode`；`video.muted` 保持不动。
- `chunksForJob(job)` 优先取 `result.blocks`；老任务按 `audioUrl` 构造合成块。
- `syncPlayback()` 每 100ms 运行：按当前视频绝对时间 `chunkAt(t)` 选块；若在范围内但没有块，且任务仍在活动，则暂停视频、显示缓冲提示、等下一次轮询追加块后自动恢复；有关键帧时切换 `audio.src` 并把 `currentTime` 设成 `t - block.start`。
- `startJobFromControls()` 在 stream 模式下先定位起点并暂停；记住原本是否在播（`resumeAfterFirstChunk`），首块到达自动续播；用户手动暂停的任务不会被自动播放。
- 轮询 900ms；通过 `result.readyUntil`、`blocks.length` 决定是否应用/续播；`cancelled`/`error` 时清除等待状态并停止轮询。

### 模块索引

| 路径 | 作用 |
|---|---|
| `backend/server.py`、`backend/jobs.py` | REST 接口、任务队列、取消与状态持久化 |
| `backend/bili.py`、`backend/media.py` | B 站 API/音频下载、FFmpeg 工具 |
| `backend/transcribe.py`、`backend/translate.py` | ASR 与翻译/术语 |
| `backend/tts.py` | Chatterbox 引擎封装、参考音色、文本拆分、重试 |
| `backend/pipeline.py` | 短片段预览管线 |
| `backend/streaming.py` | 长视频滚动会话 |
| `extension/core.js`、`extension/core.css` | 共享 UI、字幕、音画同步、缓冲等待、取消 |
| `extension/content.js`、`extension/background.js`、`extension/popup.*` | Chrome MV3 适配、blob 音轨代理、设置/健康状态 |
| `desktop/adapter.js`、`desktop/bridge.mjs` | 桌面主世界接口、CDP 注入桥 |
| `scripts/start-*.ps1`、`stop-bili-dub.ps1`、`*.cmd` | 启停脚本 |
| `scripts/download_models.py` | 模型并行下载/校验 |
| `scripts/export_demo.py` | 把已完成任务的英语音轨与原视频流封装成演示 MP4（可选） |
| `skills/bili-english-dub/` | Agent Skill 包 |
| `docs/WORK_SUMMARY.md`、`docs/RESEARCH.md` | 工作总结、选型与调研 |
| `tests/test_units.py` | 离线单元测试 |
| `samples/`（公开版） | 聚合指标与 QA 数据，不含媒体 |
| `runtime*/`、`models/`、`.venv/`、`.tools/`、`.research/` | 本地运行/模型/环境/测试缓存，不提交 |

## Agent Skill

仓库附了一个可移植的 Agent Skill 包：[`skills/bili-english-dub/SKILL.md`](skills/bili-english-dub/SKILL.md)（说明见 [skills/README.md](skills/README.md)）。

它包含：

- `SKILL.md`：何时使用、操作流程、关键护栏、验证清单；
- `references/architecture.md`：模块、滚动块状态机、结果结构、播放器同步；
- `references/operations.md`：安装、模型下载、启动/停止、API、环境变量、排错；
- `scripts/check_env.py`：只读环境体检脚本。

使用方式：把 `skills/bili-english-dub/` 复制到你的 agent 的 skills 目录，或直接把该目录/仓库提供给支持 `SKILL.md` 的 agent。示例请求：

> 使用 bili-english-dub skill 检查我的环境，并用「从当前进度看到结尾」为这条 B 站视频开启英语配音。

也可以只运行体检：

```powershell
.\.venv\Scripts\python.exe .\skills\bili-english-dub\scripts\check_env.py
```

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

当前 **18 项离线单元测试**全部通过（无需 GPU/模型）：Cookie 头注入防护、术语占位符保护、TTS 文本拆分、滚动切点选择、长句/时间裁剪等。真实端到端测试需要模型与 GPU（或慢速 CPU）：

- 0.1.0 短片段预览与回听 QA；
- 0.2.0 Turbo 微基准、90 秒与 259 秒滚动、Chrome 扩展端到端；
- 官方桌面端接入与 45 秒滚动 UI 验证。

汇总结果见 [实测结果](#实测结果) 与 [samples/README.md](samples/README.md)。

## 已知限制

- **不是逐字同传**：滚动预生成按块工作，首块仍需等待（冷启动通常约 10–30 秒；热引擎约十几秒），并非零延迟。完整实测到 259 秒与 90 秒；30 分钟级到 2 小时上限（`MAX_CLIP_SECONDS=7200`）未压测。
- **翻译质量与时长约束**：默认使用免费 Edge 端点，会译错专名、代词和口语表达；259 秒测试 WER 7.97%，21/40 句变速、3/40 句在句槽约束下裁尾。可配置更强的 OpenAI 兼容 LLM 与术语表，但未做人工逐句校对。
- **音色是克隆近似**：平均 VoiceEncoder 余弦相似度 259 秒流式为 0.729，较早的 45 秒 Multilingual 预览约 0.87；Turbo 8 句基准约 0.83。一个会话只用一个参考音色，多人/重叠/强噪声会变差。更看重音色可设 `BILI_DUB_TTS=multilingual`，但可能慢于实时。
- **客户端与平台依赖**：官方客户端只在 1.10.0.2235 上验证；客户端升级后本地调试端口行为可能变化。桌面路径要求标准安装目录或已运行进程。官方客户端内自动续播未单独验证（测试时原视频处于暂停状态）；自动开播、跨块与缓冲/恢复在 Chrome 扩展端验证。
- **入口/内容范围**：基于 B 站公开 `view`/`playurl` 接口，主要面向普通 UGC 投稿；番剧、直播、课程、付费/登录限制内容、特殊客户端 API 未全部适配。
- **背景与字幕**：侧声道背景只是轻量近似，不等于人声/伴奏分离；不会去掉视频里烧录的原文字幕；英文字幕是额外叠层。
- **网络服务依赖**：默认翻译端点不是正式 API，可能限流或变化；生产使用请替换为正式翻译/LLM API。B 站接口也可能变化。
- **扩展与浏览器**：Chrome 扩展在 Playwright Chromium（无头）+ 未打包加载中验证，未上架商店；Chrome/Edge 稳定版需按「加载已解压」安装。
- **尚未覆盖的增强**：多人声分离/按说话人聚类、唇形同步、人工 MOS 听感评测、Qwen/Index-Echo 等更强模型、分钟级以上超长压测。

## 安全与隐私

- 后端仅绑定 `127.0.0.1:8766`，桌面调试端口仅 `127.0.0.1:9229`；它们都是本机敏感接口，**运行期间不要暴露到局域网或公网**。
- 本工具只下载 B 站公开音频轨并在本机处理；只把任务状态、字幕等写到本机 `runtime/`（已在 `.gitignore`）。但注意：任务 JSON/日志包含视频标题、转写与字幕，分享前请清理。
- B 站登录 Cookie 由桌面注入桥或扩展读取，只随创建任务请求发给本机后端，用于 B 站音频请求；不写入任务 JSON。不要在 issue、截图或日志里公开 Cookie/token。
- 本仓库不含任何密钥、Cookie、模型权重、视频/音频/截图/字幕原文；请继续遵守 `.gitignore`，不要把这些文件提交上去。
- 示例媒体（原视频画面、成片、英语音轨、截图、英文字幕原文、回听转写）属于第三方内容，仅在本机用于验证，**不随公开仓库分发**。想展示效果请用自己有权限的素材，或只放自己的界面截图。
- 模型、翻译服务与 B 站内容遵循各自许可证与服务条款；本项目不绕过会员、付费内容或版权限制，不提供版权授权。

## 许可与致谢

- 本项目代码采用 [MIT License](LICENSE)。
- 语音合成：[Chatterbox](https://github.com/resemble-ai/chatterbox)（Resemble AI，MIT；0.2.0 使用 ModelScope 上的 `ResembleAI/chatterbox-turbo` 权重，缺失时回退 Multilingual）。
- 语音识别：[faster-whisper](https://github.com/SYSTRAN/faster-whisper)（MIT）与 `mobiuslabsgmbh/faster-whisper-large-v3-turbo` 模型文件。
- 工具依赖：FFmpeg、FastAPI、uvicorn、soundfile、librosa、Node.js 等，感谢各项目作者。
- 特别鸣谢 Bilibili 公开音频接口与本机测试所用的公开视频作者；示例媒体不随仓库再分发。

模型权重各自的许可证/使用条款以来源仓库为准；软件 MIT 许可不自动覆盖第三方模型、视频内容、翻译服务或商标。

## 贡献与联系

- 作者：Pan C.A（GitHub [@Ziarant](https://github.com/Ziarant)）
- 仓库：[https://github.com/Ziarant/bili-english-dub](https://github.com/Ziarant/bili-english-dub)
- 问题与建议：欢迎在 [Issues](https://github.com/Ziarant/bili-english-dub/issues) 提交复现步骤、日志片段（先清理 Cookie/个人信息）与改进建议。
- 提交前请至少运行：`.\.venv\Scripts\python.exe -m unittest discover -s tests -v`，并确认没有把模型、运行数据、视频/音频/截图、Cookie 或任何 token 加入 Git。
