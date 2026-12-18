# Bili English Dub

把 B 站视频的语音替换成英语配音，并叠加英文字幕。支持官方 Windows 客户端注入和 Chrome 扩展。识别、翻译和音色克隆在本机完成，只下载音频轨；ASR 可切换到 OpenAI 兼容的云端端点。

当前版本：0.3.5 · Windows 10/11 · RTX 3060 12GB 实测 · MIT License

## 功能

- 官方 Windows 客户端注入（CDP 9229）与 Chrome MV3 扩展，共用同一套 UI 和后端。
- 长视频滚动生成：在约 22/30 秒目标的低能量点切块；识别后若句尾跨切块点，会在上下文窗口内把块尾延到句尾，并按未裁剪中点归属句子，避免同一句在相邻块重复。首块就绪即可播放，后续块边播边生成。
- ASR 可选本地 faster-whisper 或 OpenAI 兼容云端端点，失败时可回退本地。
- 批量机器翻译与 Chatterbox Turbo 零样本音色克隆；可选 Demucs 人声/伴奏分离和 polyvoice 说话人区分（实验）。
- 弹幕翻译（实验）：可选关闭、原文后追加英文（双语）或仅显示英文；在 B 站播放器实时生效。
- 英文字幕样式（0.3.2）：可直接拖动视频上的英文字幕调整位置；可调字号、颜色、深色底、恢复默认样式，设置自动保存。
- 英语口音（0.3.4）：设置可选原声克隆（默认）、美音或英音，并可选女声/男声；美音/英音使用 Edge 在线神经语音，不再克隆原说话人音色。
- 字幕翻译质量（0.3.5）：设置可选自动 / 免费 Edge / 大模型（OpenAI 兼容）；可填 LLM Base URL、模型、API Key（本地脱敏保存）和失败回退 Edge；大模型提示词改为自然口语字幕并带前文上下文。
- 设置保存在后端 `runtime/settings.json`；英文字幕可显示或隐藏；后端启动时预加载模型并跨任务复用。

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

0.3.0 增强功能实测（RTX 3060）：Demucs 分离 20 秒音频用 2.2 秒；25 秒样例 polyvoice 用 0.72 秒；合成双人音频识别 2 人，生成两套 9.5 秒参考，真实 Turbo 完成参考切换与合成。开启 Demucs 与 diarization 的 35 秒流式回归用 25.8 秒完成 2 块 7 句。云 ASR 用本地 mock 端点验证，未用真实云厂商账号实测。详见 [samples/features-0.3.json](samples/features-0.3.json)。

0.3.1 弹幕翻译实测：9 条真实中文弹幕通过后端模块约 1.09 秒译完，二次调用命中缓存；HTTP API 翻译 3 条约 0.5 秒、缓存调用 26ms。Chromium 扩展中播放页的受测实时弹幕完整显示为「原文 | English」，切「仅英文」后为纯英文，切「关闭」后原文和 `--translateX` 动画变量都恢复；模拟 B 站复用弹幕 DOM 节点后能把新文本重新翻译。桌面客户端已确认新界面与同一弹幕 DOM 结构。详见 [samples/danmaku-0.3.1.json](samples/danmaku-0.3.1.json)。

0.3.2 字幕样式实测：Chromium 扩展中 30 秒预览字幕显示后，字号从 24.85px 实时调到 37.28px（150%）、颜色改为 `#FFD400`、关闭底色即时生效；用 CDP 真实鼠标事件把字幕从中心 (50%, 68%) 拖到 (30%, 28%)，位置读数、画面中心与后端 x/y 一致；点「恢复默认样式」后回到 24.85px、白色、有底色、中心 (50%, 68%)。全新 profile 重载后，保存的 120% 字号、绿色、无底色、位置 (25%, 30%) 在字幕显示时正确应用。桌面客户端已加载 0.3.2 新界面并只读确认样式控件存在。详见 [samples/subtitle-style-0.3.2.json](samples/subtitle-style-0.3.2.json)。

0.3.3 切块修复：最近任务 `j-0650047e`（8 块 / 29 句，英文字幕无中文、失败 0）暴露出跨块句重复——同一句在块 2 结尾和块 3 开头各出现一次。根因是带 1.2 秒上下文的 ASR 句被先裁剪后用裁剪时间判断中点，两块都留下了句尾；修复后会在上下文窗口内把块尾延到跨块句句尾，并用未裁剪原始中点归属句子。同视频同起点真实回归 `j-9d9fcd15`：8 块 / 24 句 / 116.8 秒，7 个块边界连续词重叠均为 0，运行日志观测到一次块尾延后 1.17 秒；该次回归有 1 句 TTS 失败被跳过，且音乐密集块的 ASR 分段波动使句数与旧任务不同（不是重复 Bug）。原任务排查未发现中文 cue、失败句或侧声道中文语音；块 5 开头为无语音音乐、块 7 为英文歌。详见 [samples/stream-seam-fix-0.3.3.json](samples/stream-seam-fix-0.3.3.json)。

0.3.4 英语口音：设置新增「英语口音」（原声克隆 / 美音 US / 英音 UK）和「合成声音」（女声 / 男声）。原声克隆沿用 Chatterbox 与原说话人参考；美音/英音改用 Edge TTS 7.4.2 的 Aria / Guy / Sonia / Ryan 神经语音，不再克隆原音色（需联网），可以明确选到美音或英音。真实预览 `j-061a9fed` 美音女声（Aria）2 句 / 0 失败，`ttsDevice=edge`、`similarity=null`；切到英音男声后**不传 force** 的同一请求新建 `j-def362c1`（Ryan）2 句 / 0 失败，验证了设置变化会让任务缓存失效（此前缓存键不含口音设置，会复用旧的原声克隆任务）。详见 [samples/accent-voices-0.3.4.json](samples/accent-voices-0.3.4.json)。

0.3.5 字幕翻译质量：设置新增「翻译方式」：自动（配置 LLM 时优先）/ 免费 Edge（快速）/ 大模型（OpenAI 兼容，更自然），并可填 LLM Base URL、模型、API Key（只存本机、GET 脱敏、可清除）、失败回退 Edge。大模型提示词要求自然口语字幕、保留名称/数字/语气/事实，输出 JSON 译文数组；流式第二块起会带上一块最近 8 条原文/英文台词作为上下文。用本地 mock OpenAI 兼容服务验证：UI 保存 `provider=llm` 后，30 秒预览 `j-7bbdff7e` 的 4 条 cue 全部来自 mock、0 失败；45 秒流式 `j-085d05c1` 两块 9 句、0 失败，第二块请求带 `previous_context_count=3`。LLM 路径未用真实厂商 key 实测质量；免费 Edge 仍是不带提示词的快速直译。详见 [samples/translation-quality-0.3.5.json](samples/translation-quality-0.3.5.json)。

## 环境

- Windows 10/11 x64，Python 3.12。
- NVIDIA GPU，12GB 显存（RTX 3060 实测）；可用 `BILI_DUB_DEVICE=cpu`，但速度很慢。
- Node.js 22+（仅桌面注入桥需要）、FFmpeg、Git。
- 磁盘约 12GB（模型约 7.8GB，另有 Python/CUDA 环境）。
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

# 下载模型（约 7.8GB，含 Demucs 与说话人模型）；最小集合用 --set turbo --set whisper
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

如果 `chatterbox-tts` 把 torch 换成了 CPU 版，请重新安装对应的 CUDA wheel。模型目录为 `models/chatterbox-turbo/`（默认引擎，约 2.9GB）、`models/chatterbox/`（Multilingual 回退，约 3.2GB）、`models/faster-whisper-turbo/`（ASR，约 1.55GB）、`models/demucs/`（htdemucs，约 84MB）和 `models/polyvoice/`（两个 ONNX 模型，约 8.4MB）。`requirements.txt` 已包含 `demucs-infer`、`polyvoice` 与 `edge-tts`（美音/英音），可选功能仅在设置中选中时加载。ASR 基座模型默认从 ModelScope 获取；用 `--set demucs --set diarization` 可单独下载后两项。`--source huggingface` 可选，但在当前网络未验证。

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

点击生成后视频会暂停，首块就绪时自动定位到起点并播放。工具栏显示「已预生成至 mm:ss」。播放到未生成区域时视频自动暂停并显示等待提示，新块到达后自动恢复。按钮包括「停止生成」「还原原声 / 启用英语配音」「静音英语 / 恢复英语音量」「隐藏英文字幕 / 显示英文字幕」和「SRT 字幕」。切换到其他视频会取消当前生成会话。

### 设置

展开面板底部的「设置」，修改后点击「保存设置」；保存后新任务生效。桌面端与 Chrome 扩展共用同一套后端设置。

| 设置 | 说明 |
|---|---|
| 语音识别 | 本地 Whisper（默认）或云端 ASR（OpenAI 兼容）。云端需填 Base URL、模型、API Key；可勾选云端失败时回退本地。Base URL 可填 `https://服务/v1`，也可填完整的 `/audio/transcriptions` 端点。 |
| 背景音 | 侧声道（默认，最快）；Demucs 人声/伴奏分离（需 GPU，较慢；用分离出的 vocals 识别、伴奏作背景）；关闭背景。 |
| 说话人区分 | 关闭（默认）或自动（polyvoice，实验）。检测到多个说话人且每人语音足够长时，为每人缓存参考音色并在句间切换；语音不足的说话人使用主音色；超过 20 分钟回退单音色。 |
| 显示英语字幕 | 控制字幕叠层。操作区的「隐藏英文字幕 / 显示英文字幕」即时切换并保存。隐藏不影响 SRT 下载；显示时可直接拖动字幕调整位置。 |
| 字幕翻译 | 翻译方式：自动（配置 LLM 时优先）/ 免费 Edge（快速）/ 大模型（OpenAI 兼容，更自然）。大模型可填 Base URL、模型、API Key（本地保存、GET 不回显、可清除），并勾选失败时回退 Edge。仅用于字幕翻译；弹幕仍用免费翻译。 |
| 英语口音 | 原声克隆（默认）/ 美音（US）/ 英音（UK）。美音/英音使用 Edge 在线神经语音，需联网且不再克隆原说话人音色。 |
| 合成声音 | 女声 / 男声；用于美音或英音（对应 Aria/Guy 与 Sonia/Ryan），原声克隆时不可选。 |
| 字幕样式 | 字号 60%–180%、文字颜色（#RRGGBB）、是否显示半透明深色底，以及「恢复默认样式」。可直接在视频画面上拖动英文字幕；位置和样式会自动保存，重载后恢复。 |
| 弹幕翻译 | 关闭（默认）/ 原文后追加英文（双语，显示为「原文 \| English」）/ 替换为英文。翻译请求发往已配置的翻译服务，后端内存缓存 2000 条。只处理 B 站播放器 DOM 弹幕；画布、高级/SVG 弹幕和烧录字幕不处理。 |

云端 ASR 走 `POST {base_url}/audio/transcriptions`，使用 multipart 文件、`model`、`response_format=verbose_json`，并读取返回的 `segments` 时间戳（可选词时间戳）。兼容服务可参考 OpenAI 或 Groq 的接口（本项目只用本地 mock 验证协议）。API Key 只写入本机 `runtime/settings.json`（明文），`GET /api/settings` 不会返回它，界面显示“已保存（留空保持不变）”。环境变量可作为默认值：`BILI_DUB_ASR_PROVIDER`、`BILI_DUB_ASR_BASE_URL`、`BILI_DUB_ASR_MODEL`、`BILI_DUB_ASR_API_KEY`、`BILI_DUB_BACKGROUND_MODE`、`BILI_DUB_DIARIZATION_MODE`。

弹幕翻译在每次页面加载设置或点击「保存设置」后即时生效，不需要重新生成配音。设置面板会提示弹幕文本会被发送到翻译服务；只翻译含中文/日文/韩文的纯文本弹幕，英文、数字和纯符号保持原样。B 站会复用弹幕 DOM 节点，前端会监听文本变化并重新翻译新弹幕。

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
| `BILI_DUB_TTS_ACCENT`、`BILI_DUB_TTS_GENDER` | `clone`、`female` | 英语口音默认值（`clone`/`en-US`/`en-GB`）与合成声音（`female`/`male`） |
| `BILI_DUB_TURBO_DIR`、`BILI_DUB_CHATTERBOX_DIR`、`BILI_DUB_WHISPER_DIR` | 各自 `models/*` 子目录 | 单独覆盖模型目录 |
| `BILI_DUB_DEMUCS_DIR`、`BILI_DUB_POLYVOICE_DIR` | `models/demucs`、`models/polyvoice` | 分离/说话人模型目录 |
| `BILI_DUB_SETTINGS_FILE` | `runtime/settings.json` | 界面设置保存位置 |
| `BILI_DUB_ASR_PROVIDER`、`BILI_DUB_ASR_BASE_URL`、`BILI_DUB_ASR_MODEL`、`BILI_DUB_ASR_API_KEY` | `local`、空、`whisper-1`、空 | 云端 ASR 默认值（设置文件中保存的值优先） |
| `BILI_DUB_BACKGROUND_MODE`、`BILI_DUB_DIARIZATION_MODE` | `side_channel`、`off` | 背景与说话人选项的默认值 |
| `BILI_DUB_DANMAKU_MODE` | `off` | 弹幕翻译默认值：`off` / `bilingual` / `replace` |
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
GET  /api/settings
PUT  /api/settings
POST /api/danmaku/translate          # {"texts":["..."]} → {"translations":[...], "translated":..., "cached":...}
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

`GET /api/settings` 返回 `asr`（不含 `api_key`，只有 `api_key_set`）、`background_mode`、`diarization_mode`、`subtitles`、`danmaku.mode` 与 `capabilities`（Demucs/polyvoice 模块和权重是否可用）。`PUT /api/settings` 接受同样结构的部分更新：`asr.api_key` 只有传新值才覆盖已保存的 key，`asr.clear_api_key=true` 清除；`asr.provider=cloud` 时校验 Base URL 与模型名。设置写入 `runtime/settings.json`。结果的 `backgroundMode`、`diarization`、`speakers` 记录所选增强；开启多说话人时 `cues[].speaker` 和 `speakers[].label` 标注说话人。

`subtitles` 包含 `show`、`font_scale`（0.6–1.8）、`color`（`#RRGGBB`）、`background`（布尔）、`x`（0.08–0.92）与 `y`（0.06–0.94）。`x/y` 是字幕叠层中心相对视频画面的归一化位置；越界数值会夹到范围，非法颜色、非有限数会忽略，只更新 `show` 不会重置样式。字幕宽度会随位置自动限制，避免贴边时超出播放器。`tts` 包含 `accent`（`clone` / `en-US` / `en-GB`）与 `gender`（`female` / `male`）；原声克隆时 `gender` 被忽略。`GET/PUT /api/settings` 返回/接受这两个字段；`translate` 包含 `provider`（`auto`/`edge`/`llm`）、`base_url`、`model`、`fallback_to_edge`、`timeout_seconds` 与脱敏的 `api_key_set`；`PUT` 传新 `api_key` 才覆盖已保存的 key，`clear_api_key=true` 清除。影响输出的设置（ASR、背景模式、说话人区分、口音/性别、翻译方式/LLM Base URL/模型/回退）会进入任务去重指纹，改变后相同视频/范围也会生成新任务；API key 和字幕/弹幕显示样式不进入指纹。

`POST /api/danmaku/translate` 接受 `{"texts":["..."]}`（最多 20 条、每条最多 300 字），返回与输入等长的 `translations`、`translated`、`cached` 和 `provider`。纯英文/数字/符号原样返回；中文、日文、韩文分组调用现有翻译器，按原文去重并使用内存 LRU 缓存（2000 条）。超限或类型错误返回 400，翻译服务失败返回 502；前端会缓存已翻译文本并冷却重试。弹幕文本会发往当前翻译服务，不写入任务记录。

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

主要模块：`backend/streaming.py` 负责滚动切块与发布，`backend/pipeline.py` 负责短片段，`backend/tts.py` 管引擎与多参考音色缓存，`backend/settings.py` 管设置，`backend/asr.py` 管本地/云端 ASR，`backend/separate.py` 与 `backend/diarize.py` 管可选的 Demucs/polyvoice，`backend/danmaku.py` 管弹幕翻译与缓存，`extension/core.js` 管播放器、字幕、弹幕 DOM 翻译、设置界面和缓冲等待。更详细的设计见 [docs/WORK_SUMMARY.md](docs/WORK_SUMMARY.md) 和 [skills/bili-english-dub/references/architecture.md](skills/bili-english-dub/references/architecture.md)。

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

46 项离线单元测试通过，不需要 GPU 或模型（新增字幕翻译设置脱敏/校验、LLM 自然口语提示词与上下文、结构化 JSON 解析、回退 Edge、缓存指纹翻译项等测试，以及此前的口音、流式切块边界延展/跨块去重、字幕样式、弹幕、云 ASR、分离、说话人、TTS 测试）。端到端结果与原始数据见 [samples/README.md](samples/README.md)、[259 秒滚动摘要](samples/stream-259-summary.json)、[回听 QA](samples/stream-259-qa.json)、[Turbo 基准](samples/turbo-benchmark.json)、[0.3.0 功能实测](samples/features-0.3.json)、[0.3.1 弹幕实测](samples/danmaku-0.3.1.json) 和 [0.3.2 字幕样式实测](samples/subtitle-style-0.3.2.json) 、[0.3.3 切块修复回归](samples/stream-seam-fix-0.3.3.json)、[0.3.4 英语口音实测](samples/accent-voices-0.3.4.json) 和 [0.3.5 翻译质量实测](samples/translation-quality-0.3.5.json)。

## 已知限制

- 不是逐字同传。滚动模式需要先准备首块，之后才能播放；生成落后于播放时播放器会暂停等待。
- 已完整验证 259 秒整片滚动和 90 秒回归；更长视频受 `MAX_CLIP_SECONDS=7200` 限制，30 分钟以上未压测。
- 默认翻译使用免费 Edge 端点，专名和口语可能译错；259 秒测试 WER 7.97%，40 句中有 21 句变速、3 句裁尾。可改用 LLM 和术语表。
- 音色为克隆近似。259 秒平均 VoiceEncoder 余弦相似度 0.729。默认单会话单参考；开启说话人区分后可缓存多组参考并在句间切换，但依赖 polyvoice 的聚类结果和每人 ≥5.3 秒有效语音；聚类可能把同一人拆成多簇或把不同人合并。该功能为实验性：双人合成音频和真实 Turbo 切换已验证，尚未在真实双人 B 站节目上完整验证。更看重音色可设 `BILI_DUB_TTS=multilingual`，但速度较慢。
- 官方客户端只在 1.10.0.2235 上验证；客户端升级可能改变调试端口行为。桌面端自动续播在客户端内未单独验证，自动开播、跨块和缓冲恢复已在 Chrome 扩展验证。
- 主要适配普通 UGC 投稿的公开 `view`/`playurl`；番剧、直播、课程和付费内容未完整适配。其他 GPU 和 CPU 速度未系统评估。
- 默认背景仍是 `(L-R)/2` 侧声道近似；选 Demucs 才做人声/伴奏神经分离，会增加耗时与显存占用。无法移除视频里烧录的字幕；隐藏英文字幕只影响叠层，SRT 仍可下载。
- 云端 ASR 仅用本地 mock 验证了请求/解析/回退，未用真实云厂商账号验证延迟、配额、计费与不同模型名；端点必须支持 `verbose_json` 的 segments 时间戳。云端 ASR 与 Demucs 都会增加单块耗时，长视频可能需要更多缓冲等待。
- 弹幕翻译只处理 `.bili-danmaku-x-dm` 且带直接文本的播放器 DOM 弹幕；高级/SVG 弹幕、画布渲染弹幕和烧录字幕不处理。翻译需联网，原文会先短暂显示；英文译文通常更宽，可能与相邻弹幕重叠，滚动动画会按宽度延展终点但速度略变。B 站复用 DOM 节点时已做重新检测与重译，仍属实验功能；译文质量取决于翻译服务。桌面端 0.3.1 的弹幕翻译实际联动在 Chromium 扩展验证，桌面端仅只读确认新界面和弹幕 DOM 结构。
- 英文字幕拖动和样式只作用于英语叠层，不能移动或去除视频里烧录的中文字幕/原播放器字幕；拖动需要在一条英文字幕正在显示时操作（可暂停在字幕上再拖动）。目前不支持每句单独样式、描边颜色或自定义边框；极靠边时长译文会自动换行。桌面客户端 0.3.2 已加载新界面并只读确认控件，拖动/字号/颜色/底色的实际交互在 Chromium 扩展验证（测试时桌面客户端正被使用）。
- 流式切块边界修复仍受 1.2 秒上下文限制：极长句尾超出窗口可能被截断但不会重复；音乐/歌声重的片段 ASR 分段和偶发单句 TTS 跳过会随窗口/运行略有波动（0.3.3 全量回归出现 1 次 TTS 跳过与句数变化，不是重复 Bug）。切块本身不会主动恢复原中文音频；本次排查未发现中文 cue、失败句或侧声道中文语音。若画面看到中文，更可能来自 B 站原生 CC/弹幕或烧录字幕，英语叠层与切块修复不负责替换这些。
- 美音/英音（0.3.4）使用 Edge 在线 TTS，需联网；它们用标准英文声音而不保留原说话人音色，不能与「原声克隆」同时得到。Edge 服务不可用时按现有单句重试/跳过逻辑处理；需要完全离线或原音色请选「原声克隆」。发送给 Edge TTS 的只有英文字幕文本，不发送源音频或 API key；声纹余弦不适用于口音预设（结果 `similarity` 为 `null`，任务日志显示所用口音）。
- 字幕翻译质量（0.3.5）：免费 Edge 仍是逐句直译，网络不可达时回退 MyMemory；大模型需要你自己的 OpenAI 兼容端点/key，质量取决于所选模型，可能产生费用与延迟，且仅用于字幕（弹幕仍走免费翻译）。LLM 路径只用本地 mock 服务验证了设置、上下文、解析与回退集成，未用真实厂商 key 测量译文质量；失败且关闭回退时会报错，开启时回退免费翻译。API key 只保存在本机 `runtime/settings.json` 并发往你配置的 LLM 端点，不写入日志/结果。
- Chrome 扩展在 Playwright Chromium 中验证，未上架商店。

## 隐私与版权

- 后端只监听 `127.0.0.1:8766`，桌面调试端口是 `127.0.0.1:9229`；不要把这两个端口暴露到外网。
- Cookie 只用于本机后端请求 B 站音频，不保存到任务 JSON。运行记录在 `runtime/`，已被 Git 忽略。
- 云端 ASR 的 API Key 以明文保存在本机 `runtime/settings.json`（被 Git 忽略）；`GET /api/settings` 不返回该 key。不要公开分享这个文件；可在设置里勾选“清除已保存的 API Key”。
- 开启弹幕翻译后，页面显示的中文/日文/韩文弹幕文本会发往当前翻译服务（默认 Edge，失败时回退 MyMemory/已配置的 LLM）；纯英文/数字/符号不发送。后端只在内存缓存译文（最多 2000 条），不写入任务记录。关闭弹幕翻译后不会再发送新翻译请求。
- 原视频、成片、音频、截图、字幕原文和回听原文不随仓库发布；`samples/` 只保留聚合指标。`.gitignore` 排除了模型、运行数据、`.env` 和这些媒体文件。
- 模型、翻译服务和 B 站内容遵循各自条款。本项目不绕过会员、付费或版权限制。

## 许可与第三方

代码使用 [MIT License](LICENSE)。

- [Chatterbox](https://github.com/resemble-ai/chatterbox)（Resemble AI，MIT）及 `ResembleAI/chatterbox-turbo` 权重
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper)（MIT）与 `mobiuslabsgmbh/faster-whisper-large-v3-turbo`
- [demucs-infer](https://github.com/openmirlab/demucs-infer) / [Demucs](https://github.com/facebookresearch/demucs)（MIT）与 htdemucs 权重；[polyvoice](https://github.com/ekhodzitsky/polyvoice)（MIT）与 ONNX 权重
- FFmpeg、FastAPI、uvicorn、soundfile、librosa、Node.js

## 文档与问题

- [工作总结](docs/WORK_SUMMARY.md)
- [开源方案调研](docs/RESEARCH.md)
- [Agent Skill](skills/bili-english-dub/SKILL.md)
- [Issues](https://github.com/Ziarant/bili-english-dub/issues)
