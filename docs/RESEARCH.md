# 开源调研与选型记录

调研日期：2026-12-17。目标：找到可复用的“视频换英语配音 + 保留原说话人音色 + 英语字幕”开源方案，并判断能否直接改造进 B 站客户端。

## 1. 候选项目

### Index-Translate / Index-Echo-S2ST（B 站 Index 团队，最贴近）

- 仓库：<https://github.com/bilibili/Index-Translate>（Apache-2.0）
- 模型：<https://huggingface.co/IndexTeam/Index-Echo-S2ST-2B>；镜像：<https://hf-mirror.com/IndexTeam/Index-Echo-S2ST-2B>
- 能力：Index-Echo-S2ST-2B 把中文、日文或英文语音翻成目标语言语音，并用源语音做音色条件；内部是 Speech Translator → Hidden2CV mapper → CosyVoice3。仓库带 VAD 切句、Demucs 背景分离、时间轴回贴的 `video-dub/` 流程。
- 许可：Apache-2.0（仓库 LICENSE 与模型卡一致）。
- 硬件与体积：ModelScope 上完整包 **23.02GB / 547 个文件**；官方 FP8 版 21.74GB（只量化文本 LLM 主干）。模型卡要求单张 ≥12GB 显存（单句 ≤30s）；仓库 `video-dub/README` 的本地服务说明写单卡约 22GB 显存。
- 为什么没有直接采用：本机 RTX 3060 只有 12GB，且桌面已有应用占用部分显存；完整模型 23GB 下载 + 锁定依赖（Transformers 5.6、torch 2.11+cu129 等）对本次“先做可用原型”的周期风险高。保留为后续高保真/低延迟引擎方向（若换 24GB 显存卡可再评估）。

### YouDub Desktop / YouDub-webui

- 仓库：<https://github.com/liuzhao1225/YouDub-Desktop>（Apache-2.0）；文档：<https://openbmb.cn/docs/showcase/youdub-webui>
- 能力：Electron 桌面壳 + FastAPI 后端；导入本地视频或 YouTube/B 站链接，Whisper 识别、句级 VoxCPM2 声音克隆、Demucs 分离、LLM 翻译、时间轴对齐、成片/字幕输出。输入支持 B 站链接。
- 配置要求：需要用户设置 LLM 供应商与 API Key，按工作流下载模型（默认 Whisper large-v3-turbo），是一个独立的大型工作台。
- 参考价值：验证了“VAD/逐句克隆/背景音保留”的本地化流水线可行性与产品形态。因其定位为独立成片工作台、且依赖较重，本次没有直接二次开发；我们的实时音频替换与客户端内注入是它没有提供的部分。

### Chatterbox TTS（Resemble AI）

- 仓库：<https://github.com/resemble-ai/chatterbox>（MIT）；PyPI：<https://pypi.org/project/chatterbox-tts/>
- 能力：500M 级 TTS；`ChatterboxMultilingualTTS` 支持 23 种语言（含中文/英文），零样本声音克隆，可通过参考音频条件化音色；我们只需要“英语文本 + 中文参考音频 → 英语语音”。
- 采用方式：`chatterbox-tts==0.1.7`；权重来自 ModelScope 镜像 `ResembleAI/chatterbox`（`t3_mtl23ls_v2.safetensors`、`s3gen.pt`、`ve.pt` 等）。
- 本机适配：
  - 英文输出仍会初始化中文 Cangjie 分词器（依赖 `spacy-pkuseg` 模型下载），在受限环境里报错；在本地以空实现替换 `ChineseCangjieConverter`，跳过无关的中文分词依赖。
  - Perth 隐式水印依赖 `pkg_resources`，而 `setuptools 84` 已移除它；回退到 Perth 自带 `DummyWatermarker`，因此本原型的配音不带官方隐水印。
- 许可提醒：Chatterbox 代码为 MIT；具体权重与第三方子模型（如 S3Tokenizer、voice encoder 等）的条款以其各自仓库为准，再分发前请逐项核对。

### faster-whisper + large-v3-turbo

- 仓库：<https://github.com/SYSTRAN/faster-whisper>；模型镜像：<https://www.modelscope.cn/models/mobiuslabsgmbh/faster-whisper-large-v3-turbo>
- 能力：CTranslate2 加速的 Whisper，支持词级时间戳、VAD、CUDA/CPU；本机 CUDA float16 转写 45 秒音频约 3 秒。
- 注意：当前版本与已装 PyAV 的 `metadata_errors` 参数不兼容；我们用 soundfile 读 16k PCM 后直接传 NumPy 数组绕开，稳定且省一个依赖耦合点。

### Bilibili-Evolved（仅作背景参考，未采用）

- 仓库：<https://github.com/the1812/Bilibili-Evolved>
- 定位：浏览器上增强 B 站网页的脚本/扩展，不是音频转换引擎；官方桌面客户端并不通过 Chrome 扩展机制加载功能。
- 结论：它说明网页端 UI 注入生态成熟，但无法直接解决语音克隆与客户端内触发；最终我们自己写了共用 UI 和 CDP 注入桥。

### 免费翻译端点

- Edge 网页翻译端点：`https://edge.microsoft.com/translate/translatetext?from=zh-Hans&to=en&isEnterpriseClient=false`，body 为 JSON 字符串数组。参考实现：<https://github.com/mengxi-ream/read-frog/commit/f4bcbf080663c4fc73fbac2f87529854475c3b4e>
- MyMemory：<https://api.mymemory.translated.net/get>，作为单句回退。
- 两者都不是带 SLA 的商业 API，可能限流或改变；因此 `backend/translate.py` 同时支持 OpenAI 兼容 LLM 作为可选后端，`backend/pipeline.py` 接受外部 glossary 纠错与专名保护。

## 2. 选型对比

| 方案 | 音色保持 | 系统开销 | 实时客户端替换 | 主要风险 | 本次结论 |
|---|---|---|---|---|---|
| Index-Echo-S2ST-2B + video-dub | 端到端条件化，潜力高 | 23GB 模型，≥12GB（视频管线约 22GB）显存 | 需自己接播放器 | 12GB 机器 OOM/周期长 | 不做硬依赖，后续可选 |
| YouDub Desktop | VoxCPM2 逐句克隆 | 独立桌面应用 + 模型 + LLM Key | 无现成客户端内入口 | 改造成本高 | 参考架构 |
| Whisper + 翻译 + Chatterbox（采用） | 参考音频零样本克隆，实测相似度 0.870 | 模型约 4GB 权重、GPU 6–7GB 显存 | 自研 UI + Web Audio 替换 | 机器翻译、极端语速 | **本次实现** |
| Chrome 扩展单独交付 | 同后端 | 同后端 | 网页 B 站可用 | 非桌面客户端；稳定版不能命令行侧载 | 作为备用入口 |

## 3. B 站客户端注入发现

- 客户端为 Electron 应用（`resources/app.asar`，主进程/渲染进程/预加载脚本与 Chromium 同源）。
- 其主窗口是 `https://bilipc.bilibili.com/index.html#/...`，播放是独立窗口 `https://bilipc.bilibili.com/player.html?...bvid=...&cid=...`。
- 官方启动壳不接受 `--remote-debugging-port` 的根因是当前自动化环境继承了 `ELECTRON_RUN_AS_NODE=1`；清除后标准 Electron 参数可用，因此无需修改 `app.asar`。
- 该版本不使用 Chrome 扩展加载机制；B 站客户端的页面主要域也不是 `www.bilibili.com`，所以 Chrome 内容脚本方案不能直接套在客户端上。最终用本机 CDP 注入一个轻量适配器和共用 `core.js`。
- 实测中，播放器对 `video.muted=true` 的联动会把 `video.volume` 置 0；因此替换音轨必须用 Web Audio GainNode 静音原通路，而不能依赖 `video.muted`。

## 4. 0.2.0 增补：Chatterbox Turbo 与长视频滚动预生成

### 4.1 为什么换 Turbo

0.1.0 用 Chatterbox Multilingual 时，实测生成约 40 秒英语音频需要约 70 秒（RTF≈1.2–1.5），只能做到“先生成完再播”，而且整片任务一句失败就全单失败。安装的 `chatterbox-tts==0.1.7` 自带 `tts_turbo.py`，对应 ModelScope 上的 `ResembleAI/chatterbox-turbo`：

- 350M 英语模型，把 speech-token→mel 解码从 10 步蒸馏到 1 步；权重约 2.9GB（`t3_turbo_v1.safetensors` 1.83GB + `s3gen_meanflow.safetensors` 1.02GB）。
- 仍支持从参考音频做零样本音色克隆，要求参考音频 >5 秒。
- 同一段 9.07 秒中文参考、同一组 8 句英语译文实测：Turbo 19.66 秒生成 40.16 秒音频（RTF 0.49），平均音色相似度 0.831；Multilingual 约 70 秒、相似度约 0.87。Turbo 是速度与音色的折中，因此默认自动优先 Turbo，并保留 `BILI_DUB_TTS=multilingual` 回退。
- 结果对象 `voice.engine`、`ttsDevice` 会标明实际使用的引擎与设备，避免再把不同引擎的相似度混在一起比较。

### 4.2 滚动预生成（不是真正的流式语音模型）

目标不是复刻会议同传，而是“像视频网站的分段缓冲一样，提前把下一段英语配音做好”：

1. 下载整条音频一次（普通 4 分钟视频约 5–10MB，耗时 1–3 秒），提取整段 16k 单声道与 24k 立体声 WAV。
2. 用 50ms RMS 能量包络在目标位置附近选最低能量点作为块边界：首块目标约 22 秒（14–32 秒范围），后续约 30 秒（18–45 秒范围），尽量落在停顿处，避免切在说话中间。
3. 逐块处理：带 1.2 秒上下文做 ASR → 只保留时间中点落在当前块的原始句 → 块内合并/拆分 → 翻译 → 用已经加载且固定参考音色的 Turbo 逐句克隆 → 保音高对齐（≤1.5×，允许借用句间空隙，仍不足才裁尾） → 混入侧声道背景 → 编码为 96kbps AAC 音频块 → 立即写入 `result.blocks`、`result.cues`、`result.readyUntil` 与 SRT。
4. 单句失败：拆成更小小句重试；仍失败就跳过这一句、计入 `failedSegments`，不因此终止整条长片。每句/每块间检查取消标记。
5. 客户端/扩展每秒轮询一次任务：第 1 块一出现就自动停到起点开播；此后按视频当前时间找对应音频块并自动切源；追平 `readyUntil` 时自动暂停视频并显示等待提示，轮询拿到覆盖当前位置的新块后自动恢复。离开视频/切换视频会自动取消旧会话；也可以点「停止生成」。

实测（RTX 3060 12GB，259 秒视频）：9 块 / 40 句 / 0 失败；总耗时 102.4 秒（含首次加载，约 0.40×片长），预热块 RTF 0.21–0.44；音频块 96kbps AAC，每块约 0.3–0.5MB，Chrome 扩展按块取回归档为 blob，桌面端直接读本机后端。

### 4.3 仍未解决的问题

- 翻译仍以免费 Edge 端点为主，专有名词、代词与口语自然度不够稳定；更强的 OpenAI 兼容 LLM 翻译是可选配置，但会引入网络/费用/延迟。
- 长片只用一个参考音色；多说话人、重叠语音、强背景噪声会降低克隆相似度。259 秒实测平均 VoiceEncoder 余弦 0.729；完整回听 WER 7.97%，3/40 句在时间槽约束下裁尾。后续可把参考音频改为按说话人 embedding 自动选择/聚类，或切换更强的本地 TTS。
- 本轮实测到 4 分 19 秒的完整片和 90 秒回归，并未压测 30 分钟以上超长片；基于块流式架构不依赖片长，但首次下载/解码整段音频与 2 小时上限仍需按实际视频评估。

## 5. 参考链接

- Index-Translate: <https://github.com/bilibili/Index-Translate>
- Index-Echo-S2ST-2B: <https://huggingface.co/IndexTeam/Index-Echo-S2ST-2B>
- Index-Echo-S2ST-2B-FP8: <https://huggingface.co/IndexTeam/Index-Echo-S2ST-2B-FP8>
- YouDub Desktop: <https://github.com/liuzhao1225/YouDub-Desktop>
- Chatterbox: <https://github.com/resemble-ai/chatterbox>
- Chatterbox Turbo 权重（ModelScope）: <https://www.modelscope.cn/models/ResembleAI/chatterbox-turbo>
- faster-whisper: <https://github.com/SYSTRAN/faster-whisper>
- Bilibili-Evolved: <https://github.com/the1812/Bilibili-Evolved>
- Edge 翻译端点参考提交: <https://github.com/mengxi-ream/read-frog/commit/f4bcbf080663c4fc73fbac2f87529854475c3b4e>
- 演示视频页: <https://www.bilibili.com/video/BV1PkC7zSE2z>
- 前期冒烟测试视频页: <https://www.bilibili.com/video/BV1uAmDzcEft>
