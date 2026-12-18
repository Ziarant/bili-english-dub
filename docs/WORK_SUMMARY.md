# 工作总结：Bili English Dub（0.1.0 → 0.2.1）

更新时间：2026-12-18。本文总结从原型到长视频滚动配音的主要工作、实测数据与遗留问题。详细使用说明见仓库根目录 [README](../README.md)；选型调研见 [RESEARCH](RESEARCH.md)。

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
| 扩展端端到端 | Playwright Chromium + 未打包 MV3，后端隔离 8770 | 首块约 13 秒（引擎已热）自动开播；跨块音轨切换；跳到 80.2 秒未生成区自动暂停缓冲，后台 `readyUntil` 达 86.9 秒后自动恢复；取消后后台 `cancelled`、UI 回到可重试 |
| 官方桌面端接入 | 强刷后加载 0.2.0 core，BV1D7CRzhEwh 的 45 秒滚动任务 | 2 块 / 7 句，0 失败；桌面端按 8766 块 URL 加载音轨（readyState=4、29.57 秒）并同步字幕/状态；测试时视频原本暂停，故未在该客户端验证自动续播；自动缓冲/续播已由扩展端覆盖 |
| 单元测试 | 离线 | 20/20 通过（Cookie 注入防护、术语保护、TTS 文本拆分、切块/裁剪、模型复用等） |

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
- **音色与说话人**：长片只用一个参考；多人/重叠/噪声会降低相似度；259 秒平均 0.729。改进：按说话人 embedding 聚类选参考/分配音色，或换更强 TTS。
- **对齐截尾**：时间槽过紧时仍会变速（21 句）与裁尾（3 句）；可通过更细的 VAD 切句、允许微调下一句起点或更长延迟预算改进。
- **验证范围**：完整实测 90 秒与 259 秒滚动；755 秒视频只测前 120 秒（4 块 20 句）；30 分钟到 2 小时（上限 7200s）未压测；桌面端自动续播在官方客户端未单独验证（测试时用户原视频为暂停态）；Chrome 扩展在 Playwright Chromium 中验证，未上架商店。
- **平台与依赖**：Windows 主路径；客户端版本依赖 1.10.0.2235；B 站接口/免密钥翻译端点可能变化；其他 GPU/CPU 性能未系统评估。
- **背景音**：`(L-R)/2` 侧声道是轻量近似，不是人声分离；人声不居中或双声道差异大时效果下降。
- **原生字幕**：烧录在视频里的中文字幕无法被音轨替换去除；英语字幕是额外叠层。

## 6. 相关文件

- [README](../README.md)：精简版安装、使用、API、配置与限制。
- [Agent skill](../skills/bili-english-dub/SKILL.md)：给 agent 使用的操作/修改指南。
- [架构参考](../skills/bili-english-dub/references/architecture.md) 与 [运维参考](../skills/bili-english-dub/references/operations.md)。
- [实测摘要](../samples/stream-259-summary.json)、[回听 QA](../samples/stream-259-qa.json)、[Turbo 基准](../samples/turbo-benchmark.json)、[755 秒视频前 120 秒效率数据](../samples/efficiency-bv1r119.json)。
- 源码：`backend/streaming.py`、`backend/tts.py`、`backend/jobs.py`、`extension/core.js`、`desktop/adapter.js`、`extension/content.js`、`extension/background.js`、`scripts/download_models.py`。
