# 工作总结：Bili English Dub（0.1.0 → 0.3.5）

更新时间：2026-12-19。本文总结从原型到长视频滚动配音及增强功能的主要工作、实测数据与遗留问题。详细使用说明见仓库根目录 [README](../README.md)；选型调研见 [RESEARCH](RESEARCH.md)。

## 1. 起点与约束

- 目标：把正在播放的 B 站视频换成英语语音 + 英文字幕，同时保留原画面与说话人的音色特征。
- 环境：Windows 10/11、RTX 3060 12GB、Python 3.12、CUDA 版 PyTorch 2.6.0+cu126；本机已有官方 B 站 Windows 客户端。
- 主入口选择：官方客户端 1.10.0.2235 上通过本地调试端口注入 UI，不改 `app.asar`；同时提供 Chrome MV3 扩展作为备用入口，两者共用同一套 `extension/core.js` 与同一后端。
- 隐私边界：后端只监听 `127.0.0.1:8766`；只下载音频轨，不在服务端下载/重新编码整个视频；登录 Cookie 只用于请求 Bilibili 音频，不写入任务 JSON。

## 2. 已交付的能力

### 双入口与共享 UI

- 官方桌面客户端：`desktop/bridge.mjs` 通过 CDP 9229 预加载 `core.js + adapter.js`；浮动「EN 英语配音」按钮、右键菜单、面板。启动器处理 `ELECTRON_RUN_AS_NODE`、后端/桥的启停、客户端本地调试端口重启，不修改客户端安装包。
- Chrome MV3 扩展：`content.js` 注入同一 UI，`background.js` 代取本机后端音轨并返回 base64，由内容脚本转成 `blob:` URL；后台还负责 Cookie 读取、健康检查、建任务和取消。

### 后端流水线（短片段预览）

- 解析：B 站公开 `view/playurl`，由 `bili.py` 下载音频流，`media.py` 用 FFmpeg 输出 16k 单声道分析轨和 24k 立体声背景轨。
- ASR：`faster-whisper large-v3-turbo`，CUDA float16 + VAD；带词时间戳，短句合并（gap≤0.5s、≤9.5s）、长句按词切分。
- 翻译：默认微软 Edge 免密钥批量端点，MyMemory 单句回退；可用 `BILI_DUB_TRANSLATOR=llm` 配置 OpenAI 兼容接口；`runtime/glossary.json` 支持 ASR 纠错词（source_fixes）与译前占位符保护的术语（terms）。
- 声音克隆：`ChatterboxMultilingualTTS` → 0.2.0 默认优先 `ChatterboxTurboTTS`（英语，350M，1 步解码）。参考音色取自原片人声；逐句克隆、对齐、混入侧声道背景。
- 对齐：句槽约束，最多 1.5× 保音高加速（允许借用至下一句前的间隙），仍超限才裁尾；淡入淡出避免爆音。
- 输出：`dub.wav`、`dub.m4a`、`en.srt`、`result.json`，任务与日志持久化在 `runtime/jobs/`。

### 0.2.0 新增：主动修复与长视频滚动预生成

1. **解决长任务整单失败**：旧版整片 259 秒任务在约 163.6 秒时因单句 TTS 抛 `max(): Expected reduction dim 1 to have non-zero size` 而终止，前面的 20 多句全部白算。现在空/无字母文本会被拦截；单句失败先按句号/分号/逗号拆句重试，仍失败则跳过并累计 `failedSegments`，不终止任务。
2. **引入 Turbo 引擎**：从 ModelScope 下载 `ResembleAI/chatterbox-turbo`（约 2.9GB，T3 1.83GB + MeanFlow 解码器 1.02GB），接入 `VoiceCloneEngine`；`BILI_DUB_TTS=auto|turbo|multilingual`，默认自动优先 Turbo，缺权重时可回退 Multilingual。模型在进程内跨任务复用，避免每次重载约 15 秒；参考音频校验 Turbo >5 秒要求。
3. **滚动会话**：新增 `/api/jobs` 的 `stream: true` 任务类型，状态 `queued → preparing/streaming → done`（或 `cancelled/error`）。
   - 整段音频一次下载后，按 50ms RMS 能量在目标位置附近选低能量点切块：首块约 22 秒（14–32s），后续约 30 秒（18–45s）。
   - 每块带 1.2 秒上下文做 ASR → 只保留时间中点落在本块的句 → 块内合并/切句 → 翻译 → TTS → 对齐/混背景 → 96kbps AAC 编码，立即发布 `result.blocks[]`、`cues[]`、`readyUntil` 与累计 SRT。
   - 不在块之间重新切句/重复处理；整片只固定一次参考音色（避免音色在块间漂移）。
4. **播放器按块续播**：`core.js` 重写播放数据模型，从单音轨改为按 `result.blocks` 取音轨；跨块自动切换音频源；播放追平 `readyUntil` 时自动暂停视频并显示“等待下一段…”，轮询拿到新块后自动恢复；用户暂停状态与自动缓冲暂停区分；新增 `停止生成` 与切视频自动取消旧会话。
5. **界面**：新增两个滚动范围（从当前进度看到结尾 / 从片头滚动到结尾），保留前 30/45/60 秒与当前起 45 秒预览；新增缓冲提示条、工具栏「已预生成至 mm:ss」状态；SRT 链接在流式生成期间也可用。

### 0.2.1 新增：模型预热与共享识别器

- **问题**：755 秒视频（BV1R119zgEAs）在 0.2.0 后端上首次点击后，171 秒仍未出现第一块。原始日志里 Whisper 加载约 46 秒，Turbo 导入/加载约 102 秒，参考音色约 12 秒，最后在 23:14:01 被取消。另一次复测中 Whisper 每个新会话重新加载约 24 秒，Turbo 冷加载约 100 秒。慢的是首次加载和切换视频，不是分块合成本身。
- **改动**：`JobManager` 工作线程在后端启动时于后台调用 `_warmup_models()`，依次加载 Whisper 与 TTS（默认 `BILI_DUB_PREWARM=1`，可设 `0` 关闭）；`transcribe.get_shared_recognizer()` 让 Whisper 像 TTS 一样跨任务复用；`/health` 增加 `warmup` 状态（`starting/loading/ready/error/disabled`）。版本号升为 0.2.1。
- **预热后实测**（同一条 755 秒视频，前 120 秒，Turbo/CUDA）：首块 16.5 秒（从提交到可用 18.6 秒），4 块 / 20 句 / 0 句失败，整段 88.5 秒，块 RTF 0.69–0.76，平均相似度 0.9192，6 句变速、6 句裁尾。升级前同视频 120 秒区间冷启动首块 201 秒；第二块 29.6 秒原声用时 18.0 秒（RTF 0.61）。
- **能否跟上播放**：按 0.2.1 实测块 RTF 0.69–0.76，生成速度约为播放的 1.3–1.45 倍；755 秒整片估算约 9–10 分钟生成完，短于 12.6 分钟播放时长。但整片没有实际跑完，这是按前 120 秒实测外推。预热只把加载移到后端启动阶段，启动后第一次仍要等 `warmup=ready`。

### 0.3.0 新增：云端 ASR、设置、人声分离、说话人区分、字幕开关

- **设置持久化**：新增 `backend/settings.py` 与 `GET/PUT /api/settings`；设置写到 `runtime/settings.json`，可由桌面/扩展的设置面板修改。API Key 只保存在本机设置文件，GET 仅返回 `api_key_set`；支持保留、覆盖、清除，环境变量可作为默认值。面板含 ASR 提供方/端点/模型/Key/失败回退、背景分离、说话人区分、字幕显示与保存按钮。
- **云端 ASR**：新增 `backend/asr.py`，实现 OpenAI 兼容 `POST /audio/transcriptions`（multipart 文件、model、`verbose_json`，解析 segments/words）；云端失败默认回退本地 Whisper。用本地 mock 端点端到端验证：20 秒预览任务约 13 秒完成，3 条字幕来自 mock，`asrDevice=cloud`、`asrProvider=cloud`。未用真实云厂商账号验证延迟、配额或计费。
- **Demucs 人声/伴奏分离**：新增 `backend/separate.py`，依赖 `demucs-infer 4.4.0` 与 htdemucs（约 84MB）。开启后 ASR/参考音色改用分离出的 vocals，伴奏 stems 作为背景；流式模式每块在上下文窗口内分离。预览实测：20 秒音频 GPU 分离 2.2 秒、任务 15 秒完成，结果 `background=demucs-accompaniment`。流式同时开 Demucs 与 diarization 的 35 秒回归用 25.8 秒、2 块 7 句完成。
- **说话人区分与多音色**：新增 `backend/diarize.py`，依赖 `polyvoice 1.0.0`（约 8.4MB ONNX）。按时间重叠为字幕分配说话人；为每位说话人拼接参考（Turbo 要求 ≥5.3 秒）并用 `VoiceCloneEngine` 缓存/切换 `model.conds`；语音不足的说话人使用主音色，超过 20 分钟回退单音色，分析失败不终止任务。25 秒单说话人预览 0.72 秒、正确回退单音色；合成双人音频识别 2 人，两位各生成 9.5 秒参考，真实 Turbo 切换后合成 1.9 秒 / 2.38 秒语音，VoiceEncoder 相似度 0.869 / 0.859。尚未在真实双人 B 站节目上完整验证。
- **字幕开关**：`extension/core.js` 增加「隐藏英文字幕 / 显示英文字幕」按钮和设置项；关闭时立即隐藏叠层并保存到后端，不影响 SRT 下载。
- **UI 验证**：Playwright Chromium 未打包扩展内验证设置读取、保存 Demucs+auto、恢复 side_channel+off、云端字段切换；30 秒预览约 21 秒完成（5 句）；字幕隐藏/显示按钮与后端 `subtitles.show` 同步。

### 0.3.1 新增：弹幕翻译（关闭 / 双语 / 仅英文）

- **范围判断**：检查官方桌面客户端播放器确认现代 B 站 bpx 播放器的弹幕是 DOM 渲染：容器 `.bpx-player-row-dm-wrap`，每条 `.bili-danmaku-x-dm`，直接文本节点，滚动动画使用内联 `--offset`、`--translateX`、`--duration`。不是 canvas，因此可在 DOM 后处理；烧录字幕和特殊渲染弹幕仍不能处理。
- **后端**：新增 `backend/danmaku.py` 与 `POST /api/danmaku/translate`：规范化文本、按中文/日文/韩文分组调用现有翻译器（Edge → MyMemory/LLM 回退链）、跳过纯英文/数字/符号、去重、20 条/请求、300 字/条、内存 LRU 缓存 2000 条。设置新增 `danmaku.mode ∈ {off, bilingual, replace}`，默认 `off`，写入 `runtime/settings.json`。
- **前端**：`extension/core.js` 新增 MutationObserver 监听 `.bili-danmaku-x-dm` 新节点、文本节点后补与 `characterData` 更新；每 12 条批量请求，原文去重缓存；双语模式显示「原文 | English」，替换模式仅显示英文。滚动弹幕按译文宽度变化同步延展 `--translateX`（终点减 delta），文本与动画变量在关闭/切模式时恢复。实测发现 B 站会复用 DOM 节点，已处理：外部文本变化时丢弃旧状态与旧译文映射、不覆盖 B 站新算的 `--translateX`；在途批次回包也按 key 校验，避免旧译文套到新弹幕。
- **UI/适配器**：设置面板加「弹幕翻译」下拉框与“文本会发往翻译服务、仅处理 DOM 弹幕”提示；桌面适配器 `translateDanmaku`、扩展内容脚本与后台 `BED_TRANSLATE_DANMAKU` 转发；`danmaku.mode` 保存后即时生效，不需要重新生成配音。
- **实测**：模块直接翻译 9 条真实中文弹幕约 1.09 秒，二次调用全命中缓存；HTTP API 3 条约 0.5 秒、缓存 26ms。Chromium 扩展中定位到 65 秒并暂停后，当前 4/4 弹幕全部双语（如长句宽度约 1875px、`--translateX` 从原终点延展到 -2988.59px 级别）；切替换模式 5/5 为英文，切关闭后恢复原文与原 `--translateX`。模拟复用节点（文本改为自造测试句、`--translateX` 设 -1500px）后自动重译并再延展到 -2110.22px，关闭后恢复新原文与 -1500px。
- **验证边界**：官方桌面客户端重载后只读确认 0.3.1 界面含「弹幕翻译」选项且保持 off，并确认弹幕 DOM 类一致；由于测试期间客户端正在被使用/切换视频，没有在桌面端改动其播放来跑端到端翻译。弹幕端到端翻译在 Chromium 扩展（同一 bpx DOM 结构）验证。
- **限制**：只处理带直接文本的普通 DOM 弹幕；高级/SVG/画布弹幕与烧录字幕不处理；翻译需联网、原文会短暂显示，英文较长可能与邻条重叠；译文质量取决于翻译器；弹幕文本会发往当前翻译服务（仅在启用该模式时）。

### 0.3.2 新增：英文字幕可拖动与样式设置

- **位置模型**：英文字幕叠层原来固定为左侧 8%、顶部 68%、宽度 84%；改为以归一化中心点 `(x,y)` 定位（默认 0.5/0.68），CSS 改为 `translate(-50%,-50%)`。位置与样式存入 `subtitles`：`font_scale` 0.6–1.8、`color` `#RRGGBB`、`background` 布尔、`x` 0.08–0.92、`y` 0.06–0.94；后端做有限数与颜色校验、范围夹取，部分更新不会丢其他字段。
- **拖动**：只有实际文字块 `.bed-subtitle-text` 接收指针事件（外层透明容器 `pointer-events:none`，不会挡住视频点击）。字幕显示时可直接在视频画面上用鼠标/触摸拖动；`pointerdown` 记录起始归一化位置与视频 rect，`pointermove` 实时更新位置并调用 `positionSubtitle`（宽度随靠近边缘自动收窄换行，避免溢出），`pointerup` 自动保存 x/y。拖动期间即使 cue 切换也不会被 `hideSubtitle` 隐藏，结束后随 tick 恢复显隐逻辑。
- **样式**：面板“设置”里新增“字幕样式”区：字号滑块 60%–180%（实时改 `font-size`，基于 `clamp(videoWidth*0.0285*font_scale,14,96)`）、颜色选择器、半透明深色底开关、当前水平/垂直位置读数、“恢复默认样式”按钮。滑块/颜色 `input` 实时预览，`change` 自动保存；重置恢复 100%/#FFFFFF/有底色/0.5/0.68 并保存。旧样式默认保持一致（872px 视频宽度下实测 24.852px 默认字号、深色底）。
- **设置一致性**：`applySettingsToUi` 归一化并回填样式控件与 `S.subtitleStyle`；已有字幕显示时重新定位。`saveSettingsFromUi` 提交完整 subtitle 样式，`persistSubtitleSetting(show)` 只提交 show，后端保留其他样式。`getState` 增加 `subtitleStyle`/`subtitleDragging`。
- **实测**：Chromium 扩展中真实 30 秒预览（5 句）暂停后显示字幕；UI 调 150% 后字体 24.852→37.278px、颜色 #FFD400（rgb(255,212,0)）、底色从半透明深色变为透明；CDP 真实鼠标拖动从 (493.5,501.9) 到 (319.1,305.5)，即归一化 (0.30,0.28)，读数、实际中心、后端 x/y 一致；恢复默认后字体/颜色/底色/中心/后端均回到默认。新 profile 重载后，后端保存的 120%/绿色/无底色/25%,30% 正确回填，并在 UI 打开显示后渲染为 29.82px、rgb(0,255,170)、透明底、中心 (275.5,315.3)。
- **桌面端**：后端/桥重启后，已有播放器页 `location.reload()` 被缓存恢复，旧 0.3.1 core 仍在；改用带 `bed_refresh=032` 查询参数的真实导航后，只读诊断确认 0.3.2 `subtitleStyle` 与新 DOM 控件存在、控件回填 100%/#ffffff，保持用户快照（show=false、danmaku=replace）。测试期间用户端同时播视频，未在桌面端改动其播放；实际交互在 Chromium 扩展验证。共享后端设置曾被正在使用的旧桌面页覆盖，测试前后使用快照恢复，不保留测试样式。
- **限制**：仅调整英语叠层位置/样式，不能移动或去除烧录/原播放器字幕；拖动仅在该条字幕正在显示时可用（建议暂停再拖）；不支持每句独立样式、描边颜色、自定义边框或主题预设；颜色仅接受 #RRGGBB。

### 0.3.3 修复：流式切块跨句重复

- **用户反馈与初查**：用户反馈长视频“中间经常出现中文/连接不上”，怀疑是否按固定时间切分、切块中间断了。检查最新流式任务 `j-0650047e`（BV1BYh46WEtE，起点 98.33 秒到结尾，8 块 / 29 句 / `failedSegments=0`）：29 条 cue 的 `text` 全部不含 CJK，TTS 跳过 0 句；块 5 开头 15.6 秒原始音频无语音（仅音乐），块 7 原始音频是英文歌曲（Whisper 识别到 Lemon Tree 歌词），因此这些空档属于无语音/音乐，不是漏识别。对块 4/5/6 单独侧声道和块 5 最终混合音轨的 ASR 也未发现中文语音；所以“中文”没有证据指向切块漏译或侧声道漏音，画面若有中文更可能来自 B 站原生 CC/烧录字幕等（英语叠层本就不处理烧录字幕）。
- **确认的 Bug**：同一句话在块边界被重复。`j-0650047e` 中块 2 末尾 `158.243–160.608` 的 cue 与块 3 首句 `160.608–161.588` 的 cue 是同一句英文（块 3 重复了块 2 末尾的句尾）。原因不是固定时间切分（切点是在目标时长附近选低能量点），而是每块 ASR 使用前后 1.2 秒上下文窗口：跨过 160.608 的同一 ASR 句在块 2 被 `_shift_segment` 裁到块尾，在块 3 又被裁到块头；旧代码随后才用**裁剪后的**时间算中点，于是两块都认为该句属于自己。结果边界句被截断并重复配音/字幕，切换处听起来像接不上。修改前 `_shift_segment(seg, offset, block_len)` 先裁剪，`mid` 用 `shifted` 计算；这是根因。
- **修复**：`backend/streaming.py` 新增 `extend_block_end_for_segments(...)`：识别后，若有 ASR 句跨过计划块尾且句尾仍在本次带上下文的 ASR 窗口内（`analysis_end = old block_end + STREAM_CONTEXT_PAD`），就把 `block_end` 延到句尾（不超过 `min(clip_len, analysis_end)`），并更新 `block_len`/标签/日志（`句尾跨过切块点，块尾延后 ...`）；连续跨句循环处理，带 64 次保护。新增 `select_block_segments(...)`：用**未裁剪的绝对原始中点**判断归属 `[cursor, block_end)`，再平移/裁剪到新 `block_len`。这样边界句完整留在前一块，后一块 padded 窗口中的同一句尾因中点小于新 cursor 被排除。若句尾超出 1.2 秒上下文，延长到窗口上限后仍用原始中点归属（不重复，但可能截断极长句尾）。
- **测试**：新增 2 项离线测试（共 38 项）：模拟 A 在块内、B 跨 130.0 边界且块尾延到 130.8；当前块包含完整 A/B，下一块 padded 窗口只保留新句 C、不重复 B；验证延长不超过 `analysis_end`、连续跨句链式延长、恰好结束/开始在边界的句不触发延长。
- **真实回归（j-9d9fcd15）**：同视频同起点重跑，8 块 / 24 句 / 116.8 秒，7 个块边界的连续词重叠均为 0（旧任务 160.6 秒重复句消失；该句现在只作为块 2 末尾一次出现，块 3 从新句开始）。首次运行日志显示块 1 计划边界 136.333s 因断句延到 137.508s（+1.17s，标签 02:18），随后块边界移到 137.51/161.57/190.91/224.68/261.50/284.48。回归同时出现 1 次 TTS 单句失败被跳过，且音乐/歌声密集的块 5 ASR 分段波动（新窗口误把一段识别成“歌声”等，漏掉部分句），总 cue 24 少于旧任务 29；这是既有的识别稳定性问题，不是切块重复，需另行改进（本节不声称已修复）。详见 `samples/stream-seam-fix-0.3.3.json`。

### 0.3.4 新增：英语口音选项（原声克隆 / 美音 / 英音）

- **背景**：用户觉得当前英语有“咖喱味”。原因是 Chatterbox 为零样本音色克隆，口音跟随从中文原声提取的参考音色；Chatterbox 没有口音参数，本机 SAPI 只有美音 Zira/David、没有英音。Edge TTS 7.4.2 可安装且四个英文声音实测可合成（约 1.3–1.5 秒/句），因此用它提供明确的美音/英音。
- **设置**：新增 `tts.accent ∈ {clone, en-US, en-GB}`（默认 `clone`）与 `tts.gender ∈ {female, male}`（默认 `female`）；环境变量默认值 `BILI_DUB_TTS_ACCENT` / `BILI_DUB_TTS_GENDER`。面板“设置”新增「英语口音」与「合成声音」下拉框；原声克隆时声音选择禁用；缺 edge-tts 时禁美/英音并提示。明确提示：美音/英音使用 Edge 在线语音，需要联网且不再克隆原说话人音色；默认原声克隆不变。
- **引擎**：`backend/tts.py` 新增 `EdgeTTSEngine`（继承 `VoiceCloneEngine` 复用 `speak_robust` 拆句重试）。映射：en-US/female→en-US-AriaNeural（Aria）、en-US/male→en-US-GuyNeural（Guy）、en-GB/female→en-GB-SoniaNeural（Sonia）、en-GB/male→en-GB-RyanNeural（Ryan）。`edge-tts==7.4.2` 在线合成 mp3 → FFmpeg 解成 24k mono wav → 临时 mp3 清理；参考/切换接口 no-op，结果 `similarity=null`、`similarityApplicable=false`、任务日志显示所用口音。`get_tts_engine(tts_settings, …)` 统一选择；`requirements.txt` 加 `edge-tts==7.4.2`；`/api/settings.capabilities.edgeTts` 标志可用性。
- **管线**：`pipeline.py`/`streaming.py` 在 Edge 口音模式跳过 speaker diarization（`reason=accent_mode`）与原声参考/多说话人准备；结果 `voice.engine="Edge TTS"`、`accent`、`voiceLabel`、`referenceMode="accent"`、`referenceStart/End=null`、`similarity=null`。Preview 与 streaming 都可用；无需剩余音频 ≥6 秒（不选原声参考）。克隆路径完全沿用原逻辑。
- **缓存指纹修复**：UI 实测切到美音后点生成 3 秒“完成”但后端无新任务——因为 `jobs._dedupe_key` 只含 bvid/page/start/duration/source_lang/stream，复用了旧的原声克隆任务。新增 `jobs.settings_fingerprint()`（SHA256 截 16 位）纳入 ASR provider/base_url/model/fallback、background_mode、diarization_mode、tts.accent/gender，不含 API key 与字幕/弹幕等显示设置；加入去重键。改口音后即使不 force 也会新建任务。
- **验证**：42 项离线单测（新增口音持久化/非法值、引擎映射与选择、假 edge_tts+假解码验证 wav 输出/临时文件清理、任务缓存指纹对音频设置与显示设置的区分）。UI 初始 clone/female 且声音禁用 → UI 选 en-US/female 保存 → 后端持久化、声音选择启用。真实预览：`j-061a9fed` 美音女声 Aria（20s，2 句，0 失败，ttsDevice=edge，similarity null，diarization reason accent_mode）；切 en-GB/male 后同一请求 **force=false** 新建 `j-def362c1`（英音男声 Ryan，20s，2句，0失败，新 job id），证明缓存指纹生效。测试后已把 `tts` 恢复为 clone/female；未覆盖用户其他设置。
- **限制**：美音/英音需联网；使用标准在线英文声音，不保留原说话人音色（不能同时得到原音色+标准口音）；Edge 失败沿用单句重试/跳过行为；只有英文字幕文本发送给 Edge TTS，不发送源音频或 API key；默认原声克隆仍可离线。

### 0.3.5 新增：字幕翻译质量设置（免费 Edge / OpenAI 兼容大模型 + 上下文）

- **问题**：默认翻译是免费 Edge 逐句直译，无上下文、无风格要求；现有 LLM 分支只读环境变量且提示词简单，用户无法在设置里选择或填写自己的模型。Google 免费端点在本网络不可达，未加入。
- **设置**：`translate.provider ∈ {auto, edge, llm}`（默认 auto，可用 `BILI_DUB_TRANSLATOR` 作为默认）；LLM `base_url`（可填 `/v1` 根或完整 `/chat/completions`）、`model`、`api_key`（只本机保存、GET 只返回 `api_key_set`、支持清除）、`fallback_to_edge`、`timeout_seconds`。环境变量 `BILI_DUB_LLM_BASE_URL/MODEL/API_KEY` 仍可作为默认；`llm` 模式校验 http(s) URL 与模型名。设置面板新增“字幕翻译”区及 LLM 字段，edge 模式隐藏字段；选项与回填/保存适配共享 UI。
- **提示词与解析**：`translate.py` 的 LLM 调用改为 system+user 消息：要求自然、口语化、适合配音的英语，保持名称/数字/游戏术语/语气/事实一致，不增删/合并/重排，长句可用一到两句简洁英语表达，并保持 `ZXQTERM0QZX` 类占位符。user 内容为 JSON：`source_language`、`previous_context`（最近 8 对原文/英文）与带 id 的 `lines`。输出要求 `{"translations":[...]}`；解析接受裸数组/对象数组/代码围栏，验证条数与英文非空，失败触发回退。LLM 失败且 `fallback_to_edge=true` 时回退 Edge→MyMemory；关闭回退则抛 `TranslationError`；`provider=edge` 也可回退 MyMemory。
- **上下文**：`translate_texts(...)` 新增 `config`、`context`；pipeline 与 streaming 在任务开始快照 translate 设置并传入。流式在成功翻译后保存最近 8 对 source/english，传给下一块 LLM 请求。结果增加 `translationProvider`/`translationModel`。仅字幕翻译用设置；弹幕模块继续走免费路径（调用不传 config）。
- **缓存指纹**：`jobs.settings_fingerprint()` 纳入 translate 的 provider/base_url/model/fallback_to_edge（排除 api_key/超时与显示样式），切换翻译方式/模型不再复用旧译文任务。
- **验证**：46 项离线单测（新增 translate 设置脱敏/保留/清除/校验、LLM 提示词+上下文+结构化 JSON 解析、回退与无回退报错、auto 无 LLM 配置走 Edge、缓存指纹翻译项）；真实免费 Edge 3 条翻译成功。本地 mock OpenAI 兼容 LLM（127.0.0.1:8902）：Chromium 扩展 UI 初始 auto/字段可见，保存 `llm` + mock Base URL/模型/key 后后端脱敏（`api_key_set=true`、GET 无明文）、UI 显示“已保存（留空保持不变）”；30 秒预览 `j-7bbdff7e` 4 条 cue 全部来自 mock、0 失败、translationProvider=llm/translationModel=mock-llm，mock 请求带 Authorization/口语提示词/上下文说明/4 行；45 秒流式 `j-085d05c1` 2 块 9 句 0 失败，第二次请求 `previous_context_count=3`（首块 0），证明跨块上下文传递。测试后恢复 translate=auto/空字段/清 key，未覆盖其他用户设置。
- **限制**：LLM 只用本地 mock 验证集成与协议，未用真实厂商模型/key 测量译文质量、费用或延迟；用户需自备 OpenAI 兼容端点；免费 Edge 仍逐句直译；弹幕不走 LLM；LLM 上下文仅最近 8 对；失败默认回退免费翻译，关闭回退会报错；API key 仅保存在本机 `runtime/settings.json` 并发送到配置的 LLM 端点。

## 3. 实测数据

| 测试 | 配置 | 结果 |
|---|---|---|
| 0.1.0 短片段预览（45 秒，BV1PkC7zSE2z） | Multilingual，CUDA | 90.1 秒（含加载）；8 句；相似度 0.870；回听 119/119 词、WER 0.0；人工未逐句听感评测 |
| Turbo 微基准（同参考 9.07 秒、同 8 句译文） | Chatterbox Turbo，RTX 3060 | 生成 19.66 秒 / 音频 40.16 秒，RTF 0.49；平均 VoiceEncoder 余弦 0.831；冷加载 15.49 秒 |
| Multilingual 对照 | 同上 | 约 70 秒生成、相似度约 0.87；证明 Turbo 是速度与音色的折中 |
| 90 秒滚动回归（BV1wRC9z7Ebf） | Turbo，stream=true，start=0 | 3 块 / 15 句，0 失败；54.2 秒（含冷加载）；首块约 30 秒内就绪 |
| **259.1 秒整片滚动（BV1wRC9z7Ebf）** | Turbo，stream=true，start=0，片头到片尾 | **9 块 / 40 句，0 失败；102.4 秒（含首次加载）≈ 2.5×实时**；单块 RTF 0.21–0.44；平均音色相似度 0.729；回听 389 词 / 385 听到 / 31 次编辑，**WER 7.97%**；21/40 句变速、3/40 句裁尾 |
| 755 秒视频前 120 秒（BV1R119zgEAs），0.2.0 未预热 | Turbo，stream=true，start=0,duration=120 | 首块 201 秒（冷加载）；第二块 29.6 秒原声用时 18.0 秒（RTF 0.61）；该次基准因测试方式中止，未用于整段耗时 |
| 755 秒视频前 120 秒，0.2.1 预热后 | Turbo，`/health.warmup=ready` 后提交 | 首块 16.5 秒（提交到可用 18.6 秒）；4 块 / 20 句 / 0 失败；88.5 秒；块 RTF 0.69–0.76；平均音色相似度 0.9192；6 句变速、6 句裁尾 |
| 云端 ASR，20 秒预览，本地 mock 端点 | OpenAI 兼容，api_key 本地保存/脱敏 | 3 句、约 13 秒完成；`asrDevice=cloud`；请求含 Authorization/文件/model/verbose_json |
| Demucs，20 秒预览 | htdemucs，CUDA | 分离 2.2 秒；任务 15 秒；2 句；`background=demucs-accompaniment` |
| 流式 35 秒，Demucs + diarization | polyvoice 识别 1 人；单音色 | 2 块 / 7 句；25.8 秒；`backgroundMode=demucs`、`diarization.enabled=true` |
| polyvoice 单说话人预览，25 秒 | CPU | 0.72 秒、1 个说话人、回退单音色 |
| 合成双人 + Turbo 多参考切换 | 2 个本地单人片段拼接 | 识别 2 人；2 个 9.5 秒参考；真实 Turbo 生成 1.9 秒 / 2.38 秒；相似度 0.869 / 0.859 |
| 扩展 UI 设置/字幕 | Playwright Chromium + MV3 | 设置读写、Demucs/auto 保存与恢复、云端字段切换、30 秒预览（21 秒/5 句）、字幕隐藏/显示并持久化 |
| 0.3.1 弹幕翻译（后端模块） | 9 条真实中文弹幕（另含英文/日文/韩文样例） | 9 条中文译完约 1.09 秒；二次调用 9 条全缓存命中；纯英文/符号原样返回 |
| 0.3.1 弹幕翻译（HTTP + 浏览器扩展） | 本地 8766 + Playwright Chromium | 3 条 API 约 0.5 秒/缓存 26ms；暂停后当前 4/4 弹幕双语；替换 5/5 纯英文；关闭恢复原文与 `--translateX`；模拟节点复用后新句自动重译并干净恢复新状态 |
| 桌面客户端 0.3.1 | 重载 player 页后只读探测 | 设置面板含「弹幕翻译」（off/bilingual/replace）；保留 off；确认同一 `.bili-danmaku-x-dm` 弹幕结构 |
| 扩展端端到端 | Playwright Chromium + 未打包 MV3，后端隔离 8770 | 首块约 13 秒（引擎已热）自动开播；跨块音轨切换；跳到 80.2 秒未生成区自动暂停缓冲，后台 `readyUntil` 达 86.9 秒后自动恢复；取消后后台 `cancelled`、UI 回到可重试 |
| 官方桌面端接入 | 强刷后加载 0.2.0 core，BV1D7CRzhEwh 的 45 秒滚动任务 | 2 块 / 7 句，0 失败；桌面端按 8766 块 URL 加载音轨（readyState=4、29.57 秒）并同步字幕/状态；测试时视频原本暂停，故未在该客户端验证自动续播；自动缓冲/续播已由扩展端覆盖 |
| 0.3.2 字幕样式交互 | Chromium 扩展 + CDP 真实鼠标事件 | 字号 24.85→37.28px（150%）；颜色 #FFD400；关闭底色透明；拖动 (50%,68%)→(30%,28%) 中心/后端一致；恢复默认全部复位；新 profile 重载后 120%/绿色/无底色/25%,30% 在字幕显示时正确渲染 |
| 桌面客户端 0.3.2 | 带查询参数真实导航 + 只读诊断 | core 0.3.2 已加载、`.bed-range`/`.bed-color` 存在、样式值 100%/#ffffff；保持用户设置 show=false、danmaku=replace；未打断正在播放的视频 |
| 0.3.3 切块修复回归 | 同一视频 BV1BYh46WEtE、起点 98.33 秒、stream=true、force（j-9d9fcd15） | 8 块 / 24 句；116.8 秒；7 个块边界的 last-prev 与 first-next 连续词重叠均为 0（旧任务 160.6 秒重复句消失）；运行日志出现“块尾延后 1.17s 至 02:18”。同时观察到 1 次 TTS 失败被跳过、音乐性重的块 ASR 分段波动使总句数少于旧任务（24 vs 29）；不是切块重复，属于既有的识别/合成稳定性问题。 |
| 0.3.4 英语口音 E2E | 20 秒预览，BV1PkC7zSE2z | 美音女声 Aria（j-061a9fed）2 句/0 失败/Edge TTS；英音男声 Ryan（j-def362c1，force=false 新任务）2 句/0 失败；均为 ttsDevice=edge、similarity=null、referenceMode=accent；diarization 跳过（accent_mode） |
| 0.3.4 UI/缓存 | Chromium 扩展 + settings API + jobs 指纹 | UI 初始 clone/female 声音禁用 → 选 en-US/female 保存成功并启用；设置变化后相同请求不再复用旧任务 |
| 0.3.5 翻译质量 UI + 预览 E2E | Chromium 扩展 + 本地 mock OpenAI 兼容 LLM | UI auto 默认→保存 llm（mock URL/模型/key，GET 脱敏）；30s 预览 j-7bbdff7e：4 句全为 mock 译文、0 失败、translationProvider=llm/mock-llm；mock 收到带 Auth/自然口语提示词/上下文说明的请求 |
| 0.3.5 流式上下文 E2E | 45s 流式（BV1PkC7zSE2z），mock LLM | j-085d05c1：2 块 9 句 0 失败；mock 两次请求 previous_context 0 → 3，第二块携带第一块台词作为上下文 |
| 单元测试 | 离线 | 46/46 通过（新增 translate 设置脱敏/校验、LLM 提示词/上下文/解析/回退、auto 免费路径、缓存指纹翻译项；此前的口音、切块、字幕样式、弹幕、设置、ASR、分离、说话人、TTS 测试继续通过） |

口径提醒：音色相似度是 Chatterbox VoiceEncoder 余弦值，不是人工听感/MOS；“回听 WER”由 faster-whisper 对合成英语音轨再转写后与字幕比较，属于模型链自检，不是人工校对。

## 4. 关键设计决定

- **不做“先整片翻译完再整片 TTS”**：整片 TTS 等得太久，而且一句失败会拖垮全部。先让首块尽快可用，后续按块续写。
- **不做逐字同传**：逐字/低延迟语音模型（Index-Translate / Index-Echo 等）在 12GB 显存与当前交付条件下成本过高（调研见 `docs/RESEARCH.md`）；采用分块+播放器缓冲是更可控的工程折中。
- **默认 Turbo，保留 Multilingual**：Turbo 明显快，音色略逊；可配置回退以换取更高质量（但长片可能慢于实时）。结果里记录实际引擎名，避免混淆两种相似度。
- **保留短预览兼容性**：旧任务结果没有 `blocks` 时前端合成一个块；后端新增 `blocks` 数组让预览与滚动共用一种播放器数据模型。
- **不碰源播放器的静音逻辑**：官方客户端对 `video.muted=true` 会联动 `video.volume=0`，因此关闭原声用 Web Audio GainNode；英语音量独立。
- **扩展 blob 代理**：HTTPS 页面无法稳定直接取 `http://127.0.0.1` 音频，由 service worker 取回并转 `blob:`；这是已验证可行的方案。
- **公开仓库版权边界**：原视频成片、音轨、截屏、字幕原文、回听原文属于第三方/本地演示材料，不随公开仓库分发；只保留不含内容的聚合指标与代码、文档。

## 5. 已知问题与后续方向

- **翻译质量**：默认免费 Edge 端点会译错专名/代词/口语；本次 259 秒测试 WER 7.97%，说明仍有可感知差异。改进：更强的 OpenAI 兼容 LLM（可加术语表/上下文整句翻译）、人工校对、为每块保留上下文一致性。
- **音色与说话人**：默认仍是单参考；0.3.0 已把 polyvoice 聚类与多参考切换做成实验选项，但聚类可能过度切分/合并，且 Turbo 参考需 ≥5.3 秒，语音不足的说话人仍使用主音色；真实多人节目效果未验证。259 秒单音色平均相似度 0.729。
- **对齐截尾**：时间槽过紧时仍会变速（21 句）与裁尾（3 句）；可通过更细的 VAD 切句、允许微调下一句起点或更长延迟预算改进。
- **验证范围**：完整实测 90 秒与 259 秒滚动；755 秒视频只测前 120 秒（4 块 20 句）；35 秒流式增强回归；多说话人仅合成双人音频 + 单元测试，真实 B 站多人节目未验证；30 分钟到 2 小时（上限 7200s）未压测；桌面端自动续播在官方客户端未单独验证；Chrome 扩展在 Playwright Chromium 中验证，未上架商店。
- **平台与依赖**：Windows 主路径；客户端版本依赖 1.10.0.2235；B 站接口/免密钥翻译端点可能变化；其他 GPU/CPU 性能未系统评估。
- **背景音**：默认 `(L-R)/2` 侧声道是轻量近似；0.3.0 可选 Demucs 神经分离，但耗时/显存更高，尚未对其他音乐类型做听感评测。
- **弹幕翻译**：0.3.1 实验功能；只处理 DOM 弹幕的直接文本，SVG/高级/画布弹幕和烧录字幕不处理；原文会短暂显示，长译文可能重叠；B 站节点复用已处理但未在桌面端做实时翻译端到端验证；弹幕文本会发送到翻译服务。
- **字幕样式**：0.3.2 可拖动英文字幕并调字号/颜色/底色，但只在英语字幕显示时可拖，不支持每句单独样式/描边颜色/自定义边框；拖动/样式交互在 Chromium 扩展验证，桌面客户端只读确认新控件。旧注入页面可能需要真实刷新/重开视频才能加载新 core。
- **流式切块边界**：0.3.3 已修复跨块句重复/裁剪；句尾若超过 1.2 秒上下文窗口仍可能截断（不会重复）。纯音乐/无语音块没有 cue 属正常（不会给音乐配音）；B 站原生字幕/烧录字幕不由切块处理。
- **英语口音**：0.3.4 提供美音/英音（Edge 在线神经语音，4 个声音），但不再克隆原说话人音色且需联网；Edge 失败按单句重试/跳过。若要保留原音色或完全离线，选「原声克隆」。声纹余弦不适用于口音预设（`similarity=null`）。
- **字幕翻译质量**：0.3.5 默认仍是免费 Edge 逐句直译；LLM 模式需用户自备 OpenAI 兼容端点/key，质量取决于模型且可能有费用/延迟；仅本地 mock 验证了集成，未实测真实厂商模型译文质量。弹幕翻译不使用该设置；LLM 失败默认回退免费翻译。
- **原生字幕**：烧录在视频里的中文字幕无法被音轨替换去除；英语字幕是额外叠层。

## 6. 相关文件

- [README](../README.md)：精简版安装、使用、API、配置与限制。
- [Agent skill](../skills/bili-english-dub/SKILL.md)：给 agent 使用的操作/修改指南。
- [架构参考](../skills/bili-english-dub/references/architecture.md) 与 [运维参考](../skills/bili-english-dub/references/operations.md)。
- [实测摘要](../samples/stream-259-summary.json)、[回听 QA](../samples/stream-259-qa.json)、[Turbo 基准](../samples/turbo-benchmark.json)、[755 秒视频前 120 秒效率数据](../samples/efficiency-bv1r119.json)、[0.3.0 功能实测](../samples/features-0.3.json)、[0.3.1 弹幕实测](../samples/danmaku-0.3.1.json)、[0.3.2 字幕样式实测](../samples/subtitle-style-0.3.2.json)、[0.3.3 切块修复回归](../samples/stream-seam-fix-0.3.3.json)、[0.3.4 英语口音实测](../samples/accent-voices-0.3.4.json)、[0.3.5 翻译质量实测](../samples/translation-quality-0.3.5.json)。
- 源码：`backend/settings.py`、`backend/asr.py`、`backend/translate.py`、`backend/separate.py`、`backend/diarize.py`、`backend/danmaku.py`、`backend/streaming.py`、`backend/pipeline.py`、`backend/tts.py`、`backend/jobs.py`、`extension/core.js`、`desktop/adapter.js`、`extension/content.js`、`extension/background.js`、`scripts/download_models.py`。
