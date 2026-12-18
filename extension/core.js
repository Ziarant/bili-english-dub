/* Bili English Dub - shared in-page UI and playback synchronizer.
 *
 * This file is used by both the Chrome extension (isolated world) and the
 * desktop Electron bridge (main world). The adapter passed to init() hides
 * the few differences between the two transports.
 */
(function () {
  "use strict";

  if (globalThis.__biliEnDubCore) return;

  var ACTIVE = {
    queued: true,
    preparing: true,
    streaming: true,
    resolving: true,
    downloading: true,
    decoding: true,
    transcribing: true,
    translating: true,
    synthesizing: true,
    mixing: true,
  };

  var S = {
    adapter: null,
    started: false,
    video: null,
    boundVideos: new WeakSet(),
    root: null,
    toolbar: null,
    toolbarSub: null,
    panel: null,
    panelTitle: null,
    rangeSelect: null,
    statusText: null,
    progressWrap: null,
    progressBar: null,
    primary: null,
    toggle: null,
    srtLink: null,
    foot: null,
    subtitle: null,
    subtitleText: null,
    menu: null,
    menuOpen: false,
    panelOpen: false,
    job: null,
    jobId: null,
    busy: false,
    pollTimer: null,
    pollFailures: 0,
    lastTick: 0,
    lastHealth: 0,
    lastHeader: 0,
    healthOk: null,
    identity: "",
    identityAt: 0,
    range: "45",
    dubEnabled: false,
    cues: [],
    clipStart: 0,
    clipEnd: 0,
    clipDuration: 0,
    audio: null,
    audioSrc: "",
    audioJobId: "",
    audioChunkKey: "",
    chunks: [],
    readyUntil: 0,
    appliedJobId: null,
    autoPausedForBuffer: false,
    resumeAfterBuffer: false,
    resumeAfterFirstChunk: false,
    cancelButton: null,
    bufferNote: null,
    settings: null,
    settingsMeta: null,
    settingsLoaded: false,
    settingsLoading: null,
    settingsFields: null,
    subtitleButton: null,
    showSubtitles: true,
    subtitleStyle: {
      font_scale: 1.0,
      color: "#FFFFFF",
      background: true,
      x: 0.5,
      y: 0.68,
    },
    subtitleDrag: null,
    danmakuMode: "off",
    danmakuObserver: null,
    danmakuStates: new WeakMap(),
    danmakuApplied: new Set(),
    danmakuCache: new Map(),
    danmakuPending: new Map(),
    danmakuQueue: [],
    danmakuFlushTimer: null,
    danmakuRetryTimer: null,
    danmakuInFlight: false,
    danmakuFailedUntil: new Map(),
    origMuted: false,
    wasMutedByDub: false,
    gainCtx: null,
    gainNode: null,
    gainSource: null,
    gainVideo: null,
    dubVolume: 0.85,
    dubMutedByUser: false,
    lastVideoVolume: 0,
    lastVideoMuted: false,
    lastCueText: null,
    syncing: false,
    resuming: false,
  };

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
  }

  function shortTitle(text) {
    var value = String(text || "").trim();
    return value.length > 32 ? value.slice(0, 32) + "…" : value;
  }

  function formatClock(seconds) {
    var total = Math.max(0, Math.floor(Number(seconds) || 0));
    var minutes = Math.floor(total / 60);
    var secs = total % 60;
    return (minutes < 10 ? "0" : "") + minutes + ":" + (secs < 10 ? "0" : "") + secs;
  }

  function chunksForJob(job) {
    var result = job && job.result;
    if (!result) return [];
    if (Array.isArray(result.blocks)) return result.blocks;
    if (result.audioUrl) {
      return [{
        index: 0,
        start: Number(result.clipStart || 0),
        end: Number(result.clipEnd || result.duration || 0),
        duration: Number(result.duration || result.clipEnd || 0),
        audioUrl: result.audioUrl,
        cues: result.cues || [],
      }];
    }
    return [];
  }

  function refreshFromJob(job) {
    var result = (job && job.result) || null;
    if (!result) return;
    S.cues = Array.isArray(result.cues) ? result.cues : [];
    S.chunks = chunksForJob(job);
    S.clipStart = Number(result.clipStart || 0);
    S.clipEnd = Number(result.clipEnd || result.duration || 0);
    S.clipDuration = Number(result.duration || Math.max(0, S.clipEnd - S.clipStart));
    S.readyUntil = result.readyUntil !== undefined && result.readyUntil !== null
      ? Number(result.readyUntil)
      : S.clipEnd;
    if (S.autoPausedForBuffer && S.chunks.length) {
      // New blocks may have arrived while the player was buffering.
      syncPlayback();
    }
  }

  function chunkAt(time) {
    for (var i = 0; i < S.chunks.length; i += 1) {
      var chunk = S.chunks[i];
      var start = Number(chunk.start || 0);
      var end = Number(chunk.end || 0);
      if (time >= start - 0.03 && time < end - 0.02) return chunk;
    }
    return null;
  }

  function isPlayableJob(job) {
    return !!(job && job.result && chunksForJob(job).length > 0);
  }

  function applySettingsToUi(settings) {
    if (!settings) return;
    S.settings = settings;
    S.settingsMeta = settings.capabilities || S.settingsMeta || {};
    S.showSubtitles = !(settings.subtitles && settings.subtitles.show === false);
    S.subtitleStyle = normalizeSubtitleStyle(settings.subtitles);
    var danmakuMode = normalizeDanmakuMode(settings.danmaku && settings.danmaku.mode);
    if (S.settingsFields) {
      var f = S.settingsFields;
      var asr = settings.asr || {};
      f.asrProvider.value = asr.provider || "local";
      f.asrBaseUrl.value = asr.base_url || "";
      f.asrModel.value = asr.model || "whisper-1";
      f.asrFallback.checked = asr.fallback_to_local !== false;
      f.asrApiKey.value = "";
      f.asrClearKey.checked = false;
      f.asrApiKey.placeholder = asr.api_key_set ? "已保存（留空保持不变）" : "sk-...";
      f.asrClearKey.parentNode.style.display = asr.api_key_set ? "flex" : "none";
      var tr = settings.translate || {};
      var trProvider =
        ["auto", "llm"].indexOf(tr.provider) >= 0
          ? tr.provider
          : (tr.provider === "edge" ? "edge" : "auto");
      f.translatorSelect.value = trProvider;
      f.translateBaseUrl.value = tr.base_url || "";
      f.translateModel.value = tr.model || "";
      f.translateApiKey.value = "";
      f.translateClearKey.checked = false;
      f.translateApiKey.placeholder = tr.api_key_set
        ? "已保存（留空保持不变）"
        : "API Key（本地模型可留空）";
      f.translateClearKey.parentNode.style.display = tr.api_key_set ? "flex" : "none";
      f.translateFallback.checked = tr.fallback_to_edge !== false;
      f.bgSelect.value = settings.background_mode || "side_channel";
      f.diarSelect.value = settings.diarization_mode || "off";
      f.danmakuSelect.value = danmakuMode;
      var ttsCfg = settings.tts || {};
      var accentValue =
        ttsCfg.accent === "en-US" || ttsCfg.accent === "en-GB" ? ttsCfg.accent : "clone";
      f.accentSelect.value = accentValue;
      f.voiceGender.value = ttsCfg.gender === "male" ? "male" : "female";
      f.subtitleCheck.checked = S.showSubtitles;
      updateSubtitleStyleControls();
      var caps = S.settingsMeta || {};
      var demucsOption = f.bgSelect.querySelector('option[value="demucs"]');
      var diarOption = f.diarSelect.querySelector('option[value="auto"]');
      if (demucsOption) {
        demucsOption.disabled = !caps.demucs;
        demucsOption.textContent = caps.demucs
          ? "Demucs 人声/伴奏分离"
          : "Demucs 人声/伴奏分离（未安装或缺少权重）";
      }
      if (diarOption) {
        diarOption.disabled = !caps.polyvoice;
        diarOption.textContent = caps.polyvoice
          ? "自动区分说话人（实验）"
          : "自动区分说话人（需安装 polyvoice 与模型）";
      }
      var edgeAvailable = caps.edgeTts !== false;
      Array.prototype.forEach.call(f.accentSelect.options, function (option) {
        if (option.value === "en-US" || option.value === "en-GB") {
          option.disabled = !edgeAvailable;
        }
      });
      if (f.voiceGender) f.voiceGender.disabled = accentValue === "clone" || !edgeAvailable;
      var unavailable = [];
      if (!caps.demucs) unavailable.push("Demucs 不可用");
      if (!caps.polyvoice) unavailable.push("polyvoice 不可用");
      if (!edgeAvailable) unavailable.push("Edge TTS 不可用");
      f.featureHint.textContent = unavailable.length
        ? unavailable.join("；") + "。请安装 requirements 中的依赖并下载缺失模型（scripts/download_models.py）。"
        : "";
      syncSettingsUi();
    }
    if (!S.showSubtitles) hideSubtitle();
    if (S.subtitleButton) {
      S.subtitleButton.textContent = S.showSubtitles ? "隐藏英文字幕" : "显示英文字幕";
    }
    if (S.video && S.subtitle && S.subtitle.style.display === "block") {
      positionSubtitle(S.video.getBoundingClientRect());
    }
    setDanmakuMode(danmakuMode);
  }

  function syncSettingsUi() {
    if (!S.settingsFields) return;
    S.settingsFields.cloudBox.style.display =
      S.settingsFields.asrProvider.value === "cloud" ? "block" : "none";
    S.settingsFields.translateBox.style.display =
      S.settingsFields.translatorSelect.value === "edge" ? "none" : "block";
    var edgeAvailable = !S.settingsMeta || S.settingsMeta.edgeTts !== false;
    if (S.settingsFields.voiceGender) {
      S.settingsFields.voiceGender.disabled =
        S.settingsFields.accentSelect.value === "clone" || !edgeAvailable;
    }
  }

  function loadSettings(force) {
    var adapter = getAdapter();
    if (!adapter || typeof adapter.getSettings !== "function") return Promise.resolve(null);
    if (!force && S.settingsLoaded) return Promise.resolve(S.settings);
    if (S.settingsLoading && !force) return S.settingsLoading;
    var pending = adapter.getSettings().then(function (settings) {
      if (settings) {
        applySettingsToUi(settings);
        S.settingsLoaded = true;
      }
      return settings;
    }).catch(function () {
      return null;
    }).then(function (value) {
      S.settingsLoading = null;
      return value;
    });
    S.settingsLoading = pending;
    return pending;
  }

  function applySubtitleVisibility(show) {
    S.showSubtitles = !!show;
    if (!S.showSubtitles) hideSubtitle();
    if (S.subtitleButton) {
      S.subtitleButton.textContent = S.showSubtitles ? "隐藏英文字幕" : "显示英文字幕";
    }
    if (S.settingsFields) {
      S.settingsFields.subtitleCheck.checked = S.showSubtitles;
    }
  }

  function persistSubtitleSetting(show) {
    var adapter = getAdapter();
    if (!adapter || typeof adapter.saveSettings !== "function") return;
    adapter.saveSettings({ subtitles: { show: !!show } }).then(function (saved) {
      if (saved && saved.subtitles && S.settings) S.settings.subtitles = saved.subtitles;
      if (S.settingsFields) S.settingsFields.status.textContent = "字幕设置已保存";
    }).catch(function (err) {
      if (S.settingsFields) {
        S.settingsFields.status.textContent =
          "字幕已切换，但保存失败：" + (((err && err.message) || err) + "").slice(0, 120);
      }
    });
  }

  function toggleEnglishSubtitles() {
    applySubtitleVisibility(!S.showSubtitles);
    persistSubtitleSetting(S.showSubtitles);
  }

  function normalizeSubtitleStyle(raw) {
    var source = raw || {};
    var result = {
      font_scale: 1.0,
      color: "#FFFFFF",
      background: true,
      x: 0.5,
      y: 0.68,
    };
    var scale = Number(source.font_scale);
    if (isFinite(scale)) result.font_scale = clamp(scale, 0.6, 1.8);
    if (typeof source.color === "string" && /^#[0-9a-fA-F]{6}$/.test(source.color)) {
      result.color = source.color.toUpperCase();
    }
    if (typeof source.background === "boolean") result.background = source.background;
    if (source.x !== undefined && source.x !== null) {
      var x = Number(source.x);
      if (isFinite(x)) result.x = clamp(x, 0.08, 0.92);
    }
    if (source.y !== undefined && source.y !== null) {
      var y = Number(source.y);
      if (isFinite(y)) result.y = clamp(y, 0.06, 0.94);
    }
    return result;
  }

  function updateSubtitleStyleControls() {
    var f = S.settingsFields;
    if (!f) return;
    var style = S.subtitleStyle || normalizeSubtitleStyle(null);
    if (f.subtitleSize) f.subtitleSize.value = String(Math.round(style.font_scale * 100));
    if (f.subtitleSizeValue) {
      f.subtitleSizeValue.textContent = Math.round(style.font_scale * 100) + "%";
    }
    if (f.subtitleColor) f.subtitleColor.value = style.color;
    if (f.subtitleBackground) f.subtitleBackground.checked = !!style.background;
    if (f.subtitlePosition) {
      f.subtitlePosition.textContent =
        "水平 " + Math.round(style.x * 100) + "% · 垂直 " + Math.round(style.y * 100) + "%";
    }
  }

  function persistSubtitleStyle(patch) {
    S.subtitleStyle = normalizeSubtitleStyle(Object.assign({}, S.subtitleStyle, patch || {}));
    updateSubtitleStyleControls();
    if (S.video && S.subtitle && S.subtitle.style.display === "block") {
      positionSubtitle(S.video.getBoundingClientRect());
    }
    var adapter = getAdapter();
    if (!adapter || typeof adapter.saveSettings !== "function") return Promise.resolve(null);
    var fields = {
      font_scale: S.subtitleStyle.font_scale,
      color: S.subtitleStyle.color,
      background: S.subtitleStyle.background,
      x: S.subtitleStyle.x,
      y: S.subtitleStyle.y,
    };
    return adapter.saveSettings({ subtitles: fields }).then(function (saved) {
      if (saved && saved.subtitles && S.settings) {
        S.settings.subtitles = Object.assign({}, S.settings.subtitles || {}, saved.subtitles);
      }
      if (S.settingsFields) S.settingsFields.status.textContent = "字幕样式已保存";
      return saved;
    }).catch(function (err) {
      if (S.settingsFields) {
        S.settingsFields.status.textContent =
          "样式已应用，但保存失败：" + (((err && err.message) || err) + "").slice(0, 110);
      }
      return null;
    });
  }

  var DANMAKU_SELECTOR = ".bili-danmaku-x-dm";
  var DANMAKU_BATCH_SIZE = 12;
  var DANMAKU_RETRY_MS = 15000;
  var DANMAKU_CACHE_LIMIT = 600;
  var DANMAKU_TRANSLATABLE = /[\u3040-\u30ff\uac00-\ud7af\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/;

  function normalizeDanmakuMode(value) {
    return value === "bilingual" || value === "replace" ? value : "off";
  }

  function danmakuKey(text) {
    return String(text || "").replace(/\s+/g, " ").trim();
  }

  function restoreDanmakuNode(node) {
    var state = S.danmakuStates.get(node);
    if (!state || !state.applied) return;
    if (state.finalText !== null && (node.textContent || "") !== state.finalText) {
      S.danmakuStates.delete(node);
      return;
    }
    if (node.firstChild && node.firstChild.nodeType === 3) {
      node.firstChild.nodeValue = state.original;
    } else {
      node.textContent = state.original;
    }
    if (state.originalTx !== null) {
      if (state.originalTx) node.style.setProperty("--translateX", state.originalTx);
      else node.style.removeProperty("--translateX");
      state.originalTx = null;
    }
    state.applied = false;
    state.finalText = null;
    state.appliedTx = null;
  }

  function resetDanmakuStateIfExternal(node) {
    var state = S.danmakuStates.get(node);
    if (!state) return;
    var current = node.textContent || "";
    var expected = state.applied ? state.finalText : state.original;
    if (current === expected) return;
    // Bilibili reused this DOM node for a new danmaku. Never overwrite the
    // new text or a --translateX it already recalculated; just start fresh.
    if (state.applied) {
      S.danmakuApplied.delete(node);
      if (state.originalTx !== null) {
        var currentTx = node.style.getPropertyValue("--translateX");
        if (state.appliedTx && currentTx === state.appliedTx) {
          if (state.originalTx) node.style.setProperty("--translateX", state.originalTx);
          else node.style.removeProperty("--translateX");
        }
      }
    }
    S.danmakuStates.delete(node);
  }

  function pruneDanmakuApplied() {
    if (S.danmakuApplied.size <= 300) return;
    S.danmakuApplied.forEach(function (node) {
      if (!node.isConnected) S.danmakuApplied.delete(node);
    });
  }

  function applyDanmakuTranslation(node, state, translation) {
    if (S.danmakuMode === "off" || !node.isConnected) return;
    var english = typeof translation === "string" ? translation.trim() : "";
    var hasEnglish = /[A-Za-z]/.test(english);
    var result = state.original;
    if (S.danmakuMode === "replace") {
      if (english && hasEnglish) result = english;
    } else if (hasEnglish && english.toLowerCase() !== state.key.toLowerCase()) {
      result = state.original + " | " + english;
    }
    if (result === state.original) return;
    var oldWidth = node.getBoundingClientRect().width;
    if (node.firstChild && node.firstChild.nodeType === 3) {
      node.firstChild.nodeValue = result;
    } else {
      node.textContent = result;
    }
    if (node.classList && node.classList.contains("bili-danmaku-x-roll")) {
      var newWidth = node.getBoundingClientRect().width;
      if (state.originalTx === null) {
        state.originalTx = node.style.getPropertyValue("--translateX");
      }
      var originalTx = parseFloat(state.originalTx);
      var delta = newWidth - oldWidth;
      if (isFinite(originalTx) && delta > 0.5) {
        node.style.setProperty("--translateX", (originalTx - delta).toFixed(2) + "px");
      }
    }
    state.applied = true;
    state.finalText = result;
    state.appliedTx = node.style.getPropertyValue("--translateX");
    S.danmakuApplied.add(node);
    pruneDanmakuApplied();
  }

  function flushDanmakuQueue() {
    if (S.danmakuFlushTimer) {
      clearTimeout(S.danmakuFlushTimer);
      S.danmakuFlushTimer = null;
    }
    if (S.danmakuMode === "off" || !S.danmakuQueue.length) return;
    if (S.danmakuInFlight) {
      S.danmakuFlushTimer = setTimeout(flushDanmakuQueue, 80);
      return;
    }
    var adapter = getAdapter();
    if (!adapter || typeof adapter.translateDanmaku !== "function") {
      S.danmakuQueue = [];
      S.danmakuPending.clear();
      return;
    }
    var keys = S.danmakuQueue.splice(0, DANMAKU_BATCH_SIZE);
    if (!keys.length) return;
    var nodesByKey = {};
    keys.forEach(function (key) {
      nodesByKey[key] = Array.from(S.danmakuPending.get(key) || []);
      S.danmakuPending.delete(key);
    });
    S.danmakuInFlight = true;
    Promise.resolve(adapter.translateDanmaku(keys)).then(function (response) {
      var translations = response && response.translations;
      if (!Array.isArray(translations) || translations.length !== keys.length) {
        throw new Error("弹幕翻译返回格式异常");
      }
      keys.forEach(function (key, index) {
        var value = typeof translations[index] === "string" ? translations[index].trim() : "";
        S.danmakuCache.set(key, value || key);
      });
      while (S.danmakuCache.size > DANMAKU_CACHE_LIMIT) {
        S.danmakuCache.delete(S.danmakuCache.keys().next().value);
      }
      if (S.danmakuMode !== "off") {
        keys.forEach(function (key) {
          var translation = S.danmakuCache.get(key);
          (nodesByKey[key] || []).forEach(function (node) {
            var state = S.danmakuStates.get(node);
            if (state && state.key === key && !state.applied && node.isConnected) {
              applyDanmakuTranslation(node, state, translation);
            }
          });
        });
      }
    }).catch(function () {
      var until = Date.now() + DANMAKU_RETRY_MS;
      keys.forEach(function (key) {
        S.danmakuFailedUntil.set(key, until);
      });
      if (S.danmakuMode !== "off" && !S.danmakuRetryTimer) {
        S.danmakuRetryTimer = setTimeout(function () {
          S.danmakuRetryTimer = null;
          if (S.danmakuMode !== "off") scanExistingDanmaku();
        }, DANMAKU_RETRY_MS + 50);
      }
    }).then(function () {
      keys.forEach(function (key) {
        (nodesByKey[key] || []).forEach(function (node) {
          var state = S.danmakuStates.get(node);
          if (state && state.key === key) state.queued = false;
        });
      });
      S.danmakuInFlight = false;
      if (S.danmakuQueue.length && S.danmakuMode !== "off" && !S.danmakuFlushTimer) {
        S.danmakuFlushTimer = setTimeout(flushDanmakuQueue, 30);
      }
    });
  }

  function enqueueDanmaku(state, node) {
    if (state.queued) return;
    state.queued = true;
    var nodes = S.danmakuPending.get(state.key);
    if (!nodes) {
      nodes = new Set();
      S.danmakuPending.set(state.key, nodes);
      S.danmakuQueue.push(state.key);
    }
    nodes.add(node);
    if (S.danmakuQueue.length >= DANMAKU_BATCH_SIZE) {
      clearTimeout(S.danmakuFlushTimer);
      S.danmakuFlushTimer = null;
      flushDanmakuQueue();
    } else if (!S.danmakuFlushTimer) {
      S.danmakuFlushTimer = setTimeout(flushDanmakuQueue, 120);
    }
  }

  function processDanmakuNode(node) {
    if (!node || node.nodeType !== 1 || !node.matches || !node.matches(DANMAKU_SELECTOR)) return;
    if (S.danmakuMode === "off") return;
    if (node.children.length > 0) return;
    var state = S.danmakuStates.get(node);
    if (!state) {
      var original = node.textContent || "";
      var key = danmakuKey(original);
      if (!key || !DANMAKU_TRANSLATABLE.test(key)) return;
      state = {
        original: original,
        key: key,
        applied: false,
        queued: false,
        originalTx: null,
        appliedTx: null,
        finalText: null,
      };
      S.danmakuStates.set(node, state);
    }
    if (state.applied || state.queued) return;
    if (S.danmakuCache.has(state.key)) {
      applyDanmakuTranslation(node, state, S.danmakuCache.get(state.key));
      return;
    }
    var failedUntil = S.danmakuFailedUntil.get(state.key) || 0;
    if (Date.now() < failedUntil) return;
    enqueueDanmaku(state, node);
  }

  function scanExistingDanmaku() {
    if (S.danmakuMode === "off") return;
    var nodes = document.querySelectorAll(DANMAKU_SELECTOR);
    for (var i = 0; i < nodes.length; i += 1) processDanmakuNode(nodes[i]);
  }

  function handleDanmakuMutations(mutations) {
    if (S.danmakuMode === "off") return;
    for (var i = 0; i < mutations.length; i += 1) {
      if (mutations[i].type === "characterData") {
        var target = mutations[i].target;
        var targetParent = target && target.parentElement;
        if (targetParent && targetParent.matches && targetParent.matches(DANMAKU_SELECTOR)) {
          resetDanmakuStateIfExternal(targetParent);
          processDanmakuNode(targetParent);
        }
        continue;
      }
      var added = mutations[i].addedNodes;
      for (var j = 0; j < added.length; j += 1) {
        var node = added[j];
        if (!node) continue;
        if (node.nodeType === 3) {
          var parent = node.parentElement;
          if (parent && parent.matches && parent.matches(DANMAKU_SELECTOR)) {
            resetDanmakuStateIfExternal(parent);
            processDanmakuNode(parent);
          }
          continue;
        }
        if (node.nodeType !== 1) continue;
        if (node.matches && node.matches(DANMAKU_SELECTOR)) {
          resetDanmakuStateIfExternal(node);
          processDanmakuNode(node);
        } else if (node.closest && node.closest(DANMAKU_SELECTOR)) {
          var owner = node.closest(DANMAKU_SELECTOR);
          resetDanmakuStateIfExternal(owner);
          processDanmakuNode(owner);
        } else if (node.querySelectorAll) {
          var nested = node.querySelectorAll(DANMAKU_SELECTOR);
          for (var k = 0; k < nested.length; k += 1) processDanmakuNode(nested[k]);
        }
      }
    }
  }

  function setDanmakuMode(value) {
    var mode = normalizeDanmakuMode(value);
    var previous = S.danmakuMode || "off";
    if (mode === previous && (mode === "off" || S.danmakuObserver)) {
      S.danmakuMode = mode;
      return;
    }
    S.danmakuMode = mode;
    if (S.danmakuFlushTimer) {
      clearTimeout(S.danmakuFlushTimer);
      S.danmakuFlushTimer = null;
    }
    if (S.danmakuRetryTimer) {
      clearTimeout(S.danmakuRetryTimer);
      S.danmakuRetryTimer = null;
    }
    S.danmakuQueue = [];
    S.danmakuPending.forEach(function (nodes, key) {
      nodes.forEach(function (node) {
        var state = S.danmakuStates.get(node);
        if (state && state.key === key) state.queued = false;
      });
    });
    S.danmakuPending.clear();
    S.danmakuApplied.forEach(function (node) {
      restoreDanmakuNode(node);
      S.danmakuApplied.delete(node);
    });
    if (mode === "off") {
      if (S.danmakuObserver) {
        S.danmakuObserver.disconnect();
        S.danmakuObserver = null;
      }
      return;
    }
    if (!S.danmakuObserver && typeof MutationObserver !== "undefined") {
      S.danmakuObserver = new MutationObserver(handleDanmakuMutations);
      S.danmakuObserver.observe(document.documentElement || document.body, {
        childList: true,
        characterData: true,
        subtree: true,
      });
    }
    scanExistingDanmaku();
  }

  async function saveSettingsFromUi() {
    if (!S.settingsFields) return;
    var f = S.settingsFields;
    var adapter = getAdapter();
    if (!adapter || typeof adapter.saveSettings !== "function") {
      f.status.textContent = "当前入口不支持保存设置";
      return;
    }
    var payload = {
      asr: {
        provider: f.asrProvider.value,
        base_url: f.asrBaseUrl.value.trim(),
        model: f.asrModel.value.trim(),
        fallback_to_local: !!f.asrFallback.checked,
        timeout_seconds: (S.settings && S.settings.asr && S.settings.asr.timeout_seconds) || 120,
      },
      translate: {
        provider: f.translatorSelect.value,
        base_url: f.translateBaseUrl.value.trim(),
        model: f.translateModel.value.trim(),
        fallback_to_edge: !!f.translateFallback.checked,
        timeout_seconds:
          (S.settings && S.settings.translate && S.settings.translate.timeout_seconds) || 90,
      },
      background_mode: f.bgSelect.value,
      diarization_mode: f.diarSelect.value,
      tts: { accent: f.accentSelect.value, gender: f.voiceGender.value },
      danmaku: { mode: f.danmakuSelect.value },
      subtitles: Object.assign({}, S.subtitleStyle, {
        show: !!f.subtitleCheck.checked,
      }),
    };
    var apiKey = f.asrApiKey.value.trim();
    if (apiKey) payload.asr.api_key = apiKey;
    if (f.asrClearKey.checked) payload.asr.clear_api_key = true;
    var translateApiKey = f.translateApiKey.value.trim();
    if (translateApiKey) payload.translate.api_key = translateApiKey;
    if (f.translateClearKey.checked) payload.translate.clear_api_key = true;
    f.saveBtn.disabled = true;
    f.status.textContent = "正在保存…";
    try {
      var saved = await adapter.saveSettings(payload);
      if (saved) {
        applySettingsToUi(saved);
        S.settingsLoaded = true;
      }
      f.status.textContent = "已保存，新任务生效";
    } catch (err) {
      f.status.textContent =
        "保存失败：" + (((err && err.message) || String(err)) + "").slice(0, 180);
    } finally {
      f.saveBtn.disabled = false;
    }
  }

  function hideBufferNote() {
    if (S.bufferNote) S.bufferNote.style.display = "none";
  }

  function showBufferNote(text) {
    if (!S.bufferNote) return;
    S.bufferNote.textContent = text || "已播到预生成边界，正在续写下一段英语配音；完成后会自动继续播放。";
    S.bufferNote.style.display = "block";
  }

  function isActiveStatus(status) {
    return !!ACTIVE[status];
  }

  function hashString(text) {
    var hash = 2166136261;
    for (var i = 0; i < text.length; i += 1) {
      hash ^= text.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(36);
  }

  function storageGet(key) {
    try {
      return window.localStorage.getItem(key);
    } catch (_err) {
      return null;
    }
  }

  function storageSet(key, value) {
    try {
      if (value === null) window.localStorage.removeItem(key);
      else window.localStorage.setItem(key, value);
    } catch (_err) {
      /* private mode or blocked storage is not fatal */
    }
  }

  function jobStorageKey() {
    return "biliEnDub:job:" + hashString(S.identity || location.href);
  }

  function rememberJob(jobId) {
    storageSet(jobStorageKey(), jobId || null);
  }

  function getAdapter() {
    return S.adapter;
  }

  function pageInfoSafe() {
    try {
      return getAdapter().getPageInfo() || {};
    } catch (_err) {
      return { url: location.href, title: document.title };
    }
  }

  function currentIdentity() {
    try {
      return getAdapter().getIdentity() || location.href;
    } catch (_err) {
      return location.href;
    }
  }

  function moveRoot() {
    if (!S.root) return;
    var host = document.fullscreenElement || document.body || document.documentElement;
    if (host && S.root.parentNode !== host) host.appendChild(S.root);
  }

  function moveSubtitleIntoRoot() {
    if (S.root && S.subtitle && S.subtitle.parentNode !== S.root) {
      S.root.appendChild(S.subtitle);
    }
  }

  function injectUi() {
    if (S.root) return;
    var root = el("div", "bed-ui-root");
    root.id = "bed-ui-root";
    S.root = root;

    // Floating pill anchored inside the video's top-right corner.
    var toolbar = el("button", "bed-toolbar");
    toolbar.type = "button";
    toolbar.dataset.state = "idle";
    toolbar.title = "B站英语配音：保留画面与原声线，换成英语语音和英文字幕";
    toolbar.setAttribute("aria-label", "打开英语配音面板");
    var mark = el("span", "bed-pill-mark", "EN");
    var label = el("span", "bed-pill-label", "英语配音");
    var sub = el("span", "bed-pill-sub", "点击开始");
    toolbar.appendChild(mark);
    toolbar.appendChild(label);
    toolbar.appendChild(sub);
    toolbar.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      openPanel(!S.panelOpen);
    });
    S.toolbar = toolbar;
    S.toolbarSub = sub;
    root.appendChild(toolbar);

    // Main configuration / job panel.
    var panel = el("section", "bed-panel");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", "英语配音设置");
    panel.style.display = "none";
    S.panel = panel;

    var head = el("div", "bed-panel-head");
    var heading = el("div", "bed-panel-heading");
    heading.appendChild(el("div", "bed-eyebrow", "BILIBILI ENGLISH DUB"));
    heading.appendChild(el("div", "bed-panel-title", "英语配音"));
    head.appendChild(heading);
    var close = el("button", "bed-icon-btn", "×");
    close.type = "button";
    close.title = "收起";
    close.setAttribute("aria-label", "收起英语配音面板");
    close.addEventListener("click", function (event) {
      event.stopPropagation();
      openPanel(false);
    });
    head.appendChild(close);
    panel.appendChild(head);

    panel.appendChild(
      el(
        "p",
        "bed-description",
        "保留原视频画面与原说话人音色，把语音替换成英语，并叠加英文字幕。"
      )
    );
    panel.appendChild(el("div", "bed-video-title", ""));
    S.panelTitle = panel.querySelector(".bed-video-title");

    var field = el("label", "bed-field");
    var fieldLabel = el("span", "bed-field-label", "播放范围");
    var select = document.createElement("select");
    select.className = "bed-select";
    select.setAttribute("aria-label", "试译范围");
    [
      ["stream_current", "从当前进度看到结尾（边看边生成 · 推荐）"],
      ["stream_full", "从片头滚动到结尾（边看边生成）"],
      ["45", "前 45 秒（快速试听）"],
      ["30", "前 30 秒"],
      ["60", "前 60 秒"],
      ["current45", "从当前进度起 45 秒"],
    ].forEach(function (entry) {
      var option = document.createElement("option");
      option.value = entry[0];
      option.textContent = entry[1];
      select.appendChild(option);
    });
    select.value = S.range;
    select.addEventListener("change", function () {
      S.range = select.value;
      storageSet("biliEnDub:range", S.range);
    });
    field.appendChild(fieldLabel);
    field.appendChild(select);
    S.rangeSelect = select;
    panel.appendChild(field);

    var statusBox = el("div", "bed-status-box");
    var statusRow = el("div", "bed-status-row");
    var dot = el("span", "bed-status-dot");
    statusRow.appendChild(dot);
    var statusText = el("span", "bed-status-text", "正在连接本地引擎…");
    statusRow.appendChild(statusText);
    statusBox.appendChild(statusRow);
    S.statusText = statusText;
    var progressWrap = el("div", "bed-progress-wrap");
    var progressBar = el("div", "bed-progress-bar");
    progressWrap.appendChild(progressBar);
    progressWrap.style.display = "none";
    statusBox.appendChild(progressWrap);
    S.progressWrap = progressWrap;
    S.progressBar = progressBar;
    panel.appendChild(statusBox);

    var bufferNote = el(
      "div", "bed-buffer-note",
      "已播到预生成边界，正在续写下一段英语配音；完成后会自动继续播放。"
    );
    bufferNote.style.display = "none";
    S.bufferNote = bufferNote;
    panel.appendChild(bufferNote);

    var primary = el("button", "bed-primary", "生成英语配音");
    primary.type = "button";
    primary.addEventListener("click", function () {
      startJobFromControls();
    });
    S.primary = primary;
    panel.appendChild(primary);

    var actions = el("div", "bed-actions");
    var cancelButton = el("button", "bed-secondary bed-cancel", "停止生成");
    cancelButton.type = "button";
    cancelButton.hidden = true;
    cancelButton.addEventListener("click", function () {
      cancelActiveJob();
    });
    S.cancelButton = cancelButton;
    actions.appendChild(cancelButton);
    var toggle = el("button", "bed-secondary", "还原原声");
    toggle.type = "button";
    toggle.hidden = true;
    toggle.addEventListener("click", function () {
      toggleDubbing();
    });
    S.toggle = toggle;
    actions.appendChild(toggle);
    var muteButton = el("button", "bed-secondary", "静音英语");
    muteButton.type = "button";
    muteButton.hidden = true;
    muteButton.title = "独立控制英语配音音量，不受 B 站播放器静音联动影响";
    muteButton.addEventListener("click", function () {
      toggleAudioMute();
    });
    S.muteButton = muteButton;
    actions.appendChild(muteButton);
    var subtitleButton = el("button", "bed-secondary", "隐藏英文字幕");
    subtitleButton.type = "button";
    subtitleButton.hidden = true;
    subtitleButton.addEventListener("click", function () {
      toggleEnglishSubtitles();
    });
    S.subtitleButton = subtitleButton;
    actions.appendChild(subtitleButton);
    var srt = el("a", "bed-secondary bed-link", "SRT 字幕");
    srt.target = "_blank";
    srt.rel = "noreferrer";
    srt.hidden = true;
    S.srtLink = srt;
    actions.appendChild(srt);
    panel.appendChild(actions);

    var settingsDetails = el("details", "bed-settings");
    settingsDetails.appendChild(el("summary", "bed-settings-summary", "设置"));
    var settingsBody = el("div", "bed-settings-body");

    function selectOption(select, value, text) {
      var option = document.createElement("option");
      option.value = value;
      option.textContent = text;
      select.appendChild(option);
    }
    function settingRow(label, control) {
      var row = el("label", "bed-setting-row");
      row.appendChild(el("span", "bed-setting-label", label));
      row.appendChild(control);
      return row;
    }
    function stackedInput(label, input) {
      var row = el("label", "bed-setting-stack");
      row.appendChild(el("span", "bed-setting-label", label));
      row.appendChild(input);
      return row;
    }
    function makeInput(type, placeholder, value) {
      var input = document.createElement("input");
      input.type = type;
      input.className = "bed-input";
      if (placeholder) input.placeholder = placeholder;
      if (value !== undefined) input.value = value;
      return input;
    }

    var asrProvider = document.createElement("select");
    asrProvider.className = "bed-select bed-setting-select";
    selectOption(asrProvider, "local", "本地 Whisper（默认）");
    selectOption(asrProvider, "cloud", "云端 ASR（OpenAI 兼容）");
    settingsBody.appendChild(settingRow("语音识别", asrProvider));

    var cloudBox = el("div", "bed-settings-cloud");
    var asrBaseUrl = makeInput("url", "https://api.openai.com/v1");
    cloudBox.appendChild(stackedInput("Base URL（兼容 /audio/transcriptions）", asrBaseUrl));
    var asrModel = makeInput("text", "whisper-1", "whisper-1");
    cloudBox.appendChild(stackedInput("模型", asrModel));
    var asrApiKey = makeInput("password", "sk-...");
    asrApiKey.autocomplete = "off";
    cloudBox.appendChild(stackedInput("API Key（只保存在本机）", asrApiKey));
    var asrClearLabel = el("label", "bed-check-row");
    var asrClearKey = document.createElement("input");
    asrClearKey.type = "checkbox";
    asrClearLabel.appendChild(asrClearKey);
    asrClearLabel.appendChild(el("span", "", "清除已保存的 API Key"));
    asrClearLabel.style.display = "none";
    cloudBox.appendChild(asrClearLabel);
    var asrFallbackLabel = el("label", "bed-check-row");
    var asrFallback = document.createElement("input");
    asrFallback.type = "checkbox";
    asrFallback.checked = true;
    asrFallbackLabel.appendChild(asrFallback);
    asrFallbackLabel.appendChild(el("span", "", "云端失败时回退本地 Whisper"));
    cloudBox.appendChild(asrFallbackLabel);
    cloudBox.style.display = "none";
    settingsBody.appendChild(cloudBox);

    settingsBody.appendChild(el("div", "bed-settings-subhead", "字幕翻译"));
    var translatorSelect = document.createElement("select");
    translatorSelect.className = "bed-select bed-setting-select";
    selectOption(translatorSelect, "auto", "自动（配置 LLM 时优先）");
    selectOption(translatorSelect, "edge", "免费 Edge（快速）");
    selectOption(translatorSelect, "llm", "大模型（OpenAI 兼容，更自然）");
    settingsBody.appendChild(settingRow("翻译方式", translatorSelect));
    var translateBox = el("div", "bed-settings-cloud");
    var translateBaseUrl = makeInput("url", "https://api.openai.com/v1");
    translateBox.appendChild(stackedInput("LLM Base URL（兼容 /chat/completions）", translateBaseUrl));
    var translateModel = makeInput("text", "gpt-4o-mini");
    translateBox.appendChild(stackedInput("LLM 模型", translateModel));
    var translateApiKey = makeInput("password", "API Key（本地模型可留空）");
    translateApiKey.autocomplete = "off";
    translateBox.appendChild(stackedInput("LLM API Key（只保存在本机）", translateApiKey));
    var translateClearLabel = el("label", "bed-check-row");
    var translateClearKey = document.createElement("input");
    translateClearKey.type = "checkbox";
    translateClearLabel.appendChild(translateClearKey);
    translateClearLabel.appendChild(el("span", "", "清除已保存的翻译 API Key"));
    translateClearLabel.style.display = "none";
    translateBox.appendChild(translateClearLabel);
    var translateFallbackLabel = el("label", "bed-check-row");
    var translateFallback = document.createElement("input");
    translateFallback.type = "checkbox";
    translateFallback.checked = true;
    translateFallbackLabel.appendChild(translateFallback);
    translateFallbackLabel.appendChild(el("span", "", "大模型失败时回退免费 Edge"));
    translateBox.appendChild(translateFallbackLabel);
    translateBox.style.display = "block";
    settingsBody.appendChild(translateBox);
    settingsBody.appendChild(
      el(
        "div",
        "bed-settings-hint",
        "大模型能利用前文语境、翻译更自然；仅用于字幕，弹幕仍用免费翻译。Base URL 兼容 OpenAI /chat/completions。"
      )
    );

    var bgSelect = document.createElement("select");
    bgSelect.className = "bed-select bed-setting-select";
    selectOption(bgSelect, "side_channel", "侧声道（默认，快）");
    selectOption(bgSelect, "demucs", "Demucs 人声/伴奏分离");
    selectOption(bgSelect, "off", "关闭背景");
    settingsBody.appendChild(settingRow("背景音", bgSelect));

    var diarSelect = document.createElement("select");
    diarSelect.className = "bed-select bed-setting-select";
    selectOption(diarSelect, "off", "关闭（单音色）");
    selectOption(diarSelect, "auto", "自动区分说话人（实验）");
    settingsBody.appendChild(settingRow("说话人区分", diarSelect));

    var accentSelect = document.createElement("select");
    accentSelect.className = "bed-select bed-setting-select";
    selectOption(accentSelect, "clone", "原声克隆（默认）");
    selectOption(accentSelect, "en-US", "美音（US）");
    selectOption(accentSelect, "en-GB", "英音（UK）");
    settingsBody.appendChild(settingRow("英语口音", accentSelect));
    var voiceGender = document.createElement("select");
    voiceGender.className = "bed-select bed-setting-select";
    selectOption(voiceGender, "female", "女声");
    selectOption(voiceGender, "male", "男声");
    settingsBody.appendChild(settingRow("合成声音", voiceGender));
    settingsBody.appendChild(
      el(
        "div",
        "bed-settings-hint",
        "美音/英音使用 Edge 在线神经语音（需联网，不再克隆原说话人音色）；原声克隆保持原片音色。"
      )
    );

    var danmakuSelect = document.createElement("select");
    danmakuSelect.className = "bed-select bed-setting-select";
    selectOption(danmakuSelect, "off", "关闭（默认）");
    selectOption(danmakuSelect, "bilingual", "原文后追加英文（双语）");
    selectOption(danmakuSelect, "replace", "替换为英文");
    settingsBody.appendChild(settingRow("弹幕翻译", danmakuSelect));
    settingsBody.appendChild(
      el(
        "div",
        "bed-settings-hint",
        "弹幕文本会发往翻译服务；仅处理播放器 DOM 弹幕，画布或烧录字幕不受影响。"
      )
    );

    var subtitleSettingLabel = el("label", "bed-check-row");
    var subtitleCheck = document.createElement("input");
    subtitleCheck.type = "checkbox";
    subtitleCheck.checked = true;
    subtitleSettingLabel.appendChild(subtitleCheck);
    subtitleSettingLabel.appendChild(el("span", "", "显示英语字幕"));
    settingsBody.appendChild(subtitleSettingLabel);

    settingsBody.appendChild(el("div", "bed-settings-subhead", "字幕样式"));
    var subtitleSizeRow = el("label", "bed-setting-stack");
    var subtitleSizeHead = el("div", "bed-setting-inline");
    subtitleSizeHead.appendChild(el("span", "bed-setting-label", "字幕大小"));
    var subtitleSizeValue = el("span", "bed-setting-value", "100%");
    subtitleSizeHead.appendChild(subtitleSizeValue);
    subtitleSizeRow.appendChild(subtitleSizeHead);
    var subtitleSize = document.createElement("input");
    subtitleSize.type = "range";
    subtitleSize.min = "60";
    subtitleSize.max = "180";
    subtitleSize.step = "5";
    subtitleSize.value = "100";
    subtitleSize.className = "bed-range";
    subtitleSize.setAttribute("aria-label", "英文字幕大小");
    subtitleSizeRow.appendChild(subtitleSize);
    settingsBody.appendChild(subtitleSizeRow);

    var subtitleColorRow = el("label", "bed-setting-row");
    subtitleColorRow.appendChild(el("span", "bed-setting-label", "字幕颜色"));
    var subtitleColor = document.createElement("input");
    subtitleColor.type = "color";
    subtitleColor.value = "#ffffff";
    subtitleColor.className = "bed-color";
    subtitleColor.setAttribute("aria-label", "英文字幕颜色");
    subtitleColorRow.appendChild(subtitleColor);
    settingsBody.appendChild(subtitleColorRow);

    var subtitleBackgroundLabel = el("label", "bed-check-row");
    var subtitleBackground = document.createElement("input");
    subtitleBackground.type = "checkbox";
    subtitleBackground.checked = true;
    subtitleBackgroundLabel.appendChild(subtitleBackground);
    subtitleBackgroundLabel.appendChild(el("span", "", "显示半透明深色字幕底"));
    settingsBody.appendChild(subtitleBackgroundLabel);

    var subtitlePositionRow = el("div", "bed-setting-row");
    subtitlePositionRow.appendChild(el("span", "bed-setting-label", "字幕位置"));
    var subtitlePosition = el("span", "bed-setting-value", "水平 50% · 垂直 68%");
    subtitlePositionRow.appendChild(subtitlePosition);
    settingsBody.appendChild(subtitlePositionRow);
    settingsBody.appendChild(
      el(
        "div",
        "bed-settings-hint",
        "可直接在视频画面上拖动英文字幕调整位置；字号、颜色、底色和位置会自动保存。"
      )
    );
    var subtitleStyleActions = el("div", "bed-settings-actions");
    var resetSubtitleStyleButton = el("button", "bed-secondary bed-reset-style", "恢复默认样式");
    resetSubtitleStyleButton.type = "button";
    subtitleStyleActions.appendChild(resetSubtitleStyleButton);
    settingsBody.appendChild(subtitleStyleActions);

    var featureHint = el("div", "bed-settings-hint", "");
    settingsBody.appendChild(featureHint);
    var settingsActions = el("div", "bed-settings-actions");
    var saveSettingsButton = el("button", "bed-secondary bed-settings-save", "保存设置");
    saveSettingsButton.type = "button";
    saveSettingsButton.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      saveSettingsFromUi();
    });
    var settingsStatus = el("span", "bed-settings-status", "");
    settingsActions.appendChild(saveSettingsButton);
    settingsActions.appendChild(settingsStatus);
    settingsBody.appendChild(settingsActions);
    settingsDetails.appendChild(settingsBody);
    panel.appendChild(settingsDetails);

    S.settingsFields = {
      asrProvider: asrProvider,
      cloudBox: cloudBox,
      asrBaseUrl: asrBaseUrl,
      asrModel: asrModel,
      asrApiKey: asrApiKey,
      asrFallback: asrFallback,
      asrClearKey: asrClearKey,
      translatorSelect: translatorSelect,
      translateBox: translateBox,
      translateBaseUrl: translateBaseUrl,
      translateModel: translateModel,
      translateApiKey: translateApiKey,
      translateFallback: translateFallback,
      translateClearKey: translateClearKey,
      bgSelect: bgSelect,
      diarSelect: diarSelect,
      accentSelect: accentSelect,
      voiceGender: voiceGender,
      danmakuSelect: danmakuSelect,
      subtitleCheck: subtitleCheck,
      subtitleSize: subtitleSize,
      subtitleSizeValue: subtitleSizeValue,
      subtitleColor: subtitleColor,
      subtitleBackground: subtitleBackground,
      subtitlePosition: subtitlePosition,
      subtitleReset: resetSubtitleStyleButton,
      featureHint: featureHint,
      status: settingsStatus,
      saveBtn: saveSettingsButton,
    };
    asrProvider.addEventListener("change", syncSettingsUi);
    translatorSelect.addEventListener("change", syncSettingsUi);
    accentSelect.addEventListener("change", syncSettingsUi);
    subtitleCheck.addEventListener("change", function () {
      applySubtitleVisibility(subtitleCheck.checked);
      persistSubtitleSetting(S.showSubtitles);
    });
    subtitleSize.addEventListener("input", function () {
      S.subtitleStyle = normalizeSubtitleStyle(
        Object.assign({}, S.subtitleStyle, { font_scale: Number(subtitleSize.value) / 100 })
      );
      updateSubtitleStyleControls();
      if (S.video && S.subtitle && S.subtitle.style.display === "block") {
        positionSubtitle(S.video.getBoundingClientRect());
      }
    });
    subtitleSize.addEventListener("change", function () {
      persistSubtitleStyle({ font_scale: Number(subtitleSize.value) / 100 });
    });
    subtitleColor.addEventListener("input", function () {
      S.subtitleStyle = normalizeSubtitleStyle(
        Object.assign({}, S.subtitleStyle, { color: subtitleColor.value })
      );
      updateSubtitleStyleControls();
      if (S.video && S.subtitle && S.subtitle.style.display === "block") {
        positionSubtitle(S.video.getBoundingClientRect());
      }
    });
    subtitleColor.addEventListener("change", function () {
      persistSubtitleStyle({ color: subtitleColor.value });
    });
    subtitleBackground.addEventListener("change", function () {
      persistSubtitleStyle({ background: subtitleBackground.checked });
    });
    resetSubtitleStyleButton.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      persistSubtitleStyle({
        font_scale: 1.0,
        color: "#FFFFFF",
        background: true,
        x: 0.5,
        y: 0.68,
      });
    });

    var foot = el("div", "bed-foot", "正在连接本地后端…");
    S.foot = foot;
    panel.appendChild(foot);
    root.appendChild(panel);

    // Subtitle overlay (body-level, fixed; moved into the fullscreen subtree
    // automatically so it also works when the Bilibili player is fullscreen).
    var subtitle = el("div", "bed-subtitle");
    subtitle.setAttribute("aria-live", "off");
    var subtitleText = el("span", "bed-subtitle-text");
    subtitle.appendChild(subtitleText);
    subtitle.style.display = "none";
    subtitle.title = "拖动可调整英文字幕位置";
    S.subtitle = subtitle;
    S.subtitleText = subtitleText;
    subtitle.addEventListener("pointerdown", onSubtitlePointerDown);
    subtitle.addEventListener("pointermove", onSubtitlePointerMove);
    subtitle.addEventListener("pointerup", onSubtitlePointerEnd);
    subtitle.addEventListener("pointercancel", onSubtitlePointerEnd);
    subtitle.addEventListener("dragstart", function (event) {
      event.preventDefault();
    });
    subtitle.addEventListener("click", function (event) {
      event.stopPropagation();
    });

    document.addEventListener("pointerdown", function (event) {
      if (!S.menuOpen) return;
      if (event.target && event.target.closest && event.target.closest(".bed-menu")) return;
      hideMenu();
    }, true);
    document.addEventListener("click", function (event) {
      if (!S.menuOpen) return;
      if (event.target && event.target.closest && event.target.closest(".bed-menu")) return;
      hideMenu();
    }, true);
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") hideMenu();
    }, true);
    document.addEventListener("contextmenu", onContextMenu, true);
    document.addEventListener("fullscreenchange", function () {
      moveRoot();
      moveSubtitleIntoRoot();
      positionUi();
    }, true);
    window.addEventListener("resize", positionUi, { passive: true });

    moveRoot();
    root.appendChild(subtitle);
  }

  function openPanel(open) {
    S.panelOpen = !!open;
    if (!S.panel) return;
    S.panel.style.display = S.panelOpen ? "block" : "none";
    if (S.panelOpen) {
      refreshHealth();
      positionUi();
    }
  }

  function renderIdle() {
    if (!S.primary) return;
    var info = pageInfoSafe();
    if (info.title && S.panelTitle) S.panelTitle.textContent = shortTitle(info.title);
    S.statusText.textContent = "尚未生成。选择试译范围后点击下方按钮。";
    S.statusText.dataset.tone = "";
    S.progressWrap.style.display = "none";
    S.progressBar.style.width = "0%";
    S.primary.disabled = false;
    S.primary.textContent = "生成英语配音";
    S.toggle.hidden = true;
    if (S.muteButton) S.muteButton.hidden = true;
    if (S.cancelButton) S.cancelButton.hidden = true;
    if (S.subtitleButton) S.subtitleButton.hidden = true;
    S.srtLink.hidden = true;
    hideBufferNote();
    S.autoPausedForBuffer = false;
    S.resumeAfterBuffer = false;
    S.busy = false;
    updateToolbar();
  }

  function renderJob(job) {
    if (!job || !S.root) return;
    S.job = job;
    var status = job.status || "queued";
    var progress = clamp(Number(job.progress || 0), 0, 100);
    var active = isActiveStatus(status);
    var info = pageInfoSafe();
    var result = job.result || null;
    if (result) refreshFromJob(job);
    var playable = isPlayableJob(job);
    var isStream = job.kind === "stream" || !!(result && result.streaming);

    if (job.meta && job.meta.title) {
      S.panelTitle.textContent = shortTitle(job.meta.title);
    } else if (info.title) {
      S.panelTitle.textContent = shortTitle(info.title);
    }

    if (status === "error") {
      S.statusText.textContent = "失败：" + String(job.error || job.message || "未知错误").slice(0, 260);
      S.statusText.dataset.tone = "error";
    } else if (status === "done") {
      if (result && result.streaming) {
        S.statusText.textContent = "英语配音已全部生成：" + (result.segments || 0) + " 句 · " +
          (result.blocksCount || S.chunks.length || 0) + " 块 · 已覆盖到 " + formatClock(S.clipEnd);
      } else {
        S.statusText.textContent = "已就绪：" + (result && result.segments ? result.segments : 0) + " 句英语配音 + 英文字幕";
      }
      S.statusText.dataset.tone = "done";
    } else if (status === "cancelled") {
      S.statusText.textContent = playable
        ? "已停止生成：已预生成的部分仍可继续播放。"
        : "已停止生成。";
      S.statusText.dataset.tone = "";
    } else if (isStream && result && status === "streaming") {
      var readyUntil = Number(result.readyUntil || S.readyUntil || 0);
      if (readyUntil > S.clipStart + 0.15) {
        S.statusText.textContent = "已预生成至 " + formatClock(readyUntil) + " / " +
          formatClock(S.clipEnd) + " · " + (result.segments || S.cues.length || 0) +
          " 句英语配音，边播边续写中…";
      } else {
        S.statusText.textContent = job.step || job.message || "正在准备片头音频…";
      }
      S.statusText.dataset.tone = playable ? "done" : "";
    } else {
      S.statusText.textContent = job.step || job.message || "处理中…";
      S.statusText.dataset.tone = "";
    }

    S.progressWrap.style.display = active || status === "done" || status === "error" ||
      (status === "cancelled" && playable) ? "block" : "none";
    S.progressBar.style.width = progress + "%";
    S.progressBar.dataset.tone = status === "error" ? "error" : status === "done" ? "done" : "";
    S.busy = active || status === "queued";
    S.primary.disabled = S.busy;
    if (S.busy) {
      S.primary.textContent = status === "preparing"
        ? "正在准备全片…"
        : isStream ? "流式生成中…" : "生成中…";
    } else if (status === "done" || status === "cancelled") {
      S.primary.textContent = "重新生成";
    } else if (status === "error") {
      S.primary.textContent = "重试";
    } else {
      S.primary.textContent = "生成英语配音";
    }

    if (S.cancelButton) {
      S.cancelButton.hidden = !(S.busy && isStream);
      S.cancelButton.disabled = false;
    }

    if (playable) {
      S.toggle.hidden = false;
      S.toggle.textContent = S.dubEnabled ? "还原原声" : "启用英语配音";
      if (S.muteButton) {
        S.muteButton.hidden = !S.dubEnabled;
        S.muteButton.textContent = S.dubMutedByUser ? "恢复英语音量" : "静音英语";
      }
      if (S.subtitleButton) {
        S.subtitleButton.hidden = false;
        S.subtitleButton.textContent = S.showSubtitles ? "隐藏英文字幕" : "显示英文字幕";
      }
      S.srtLink.hidden = false;
      try {
        S.srtLink.href = getAdapter().subtitleUrl(job);
      } catch (_err) {
        S.srtLink.hidden = true;
      }
    } else {
      S.toggle.hidden = true;
      if (S.muteButton) S.muteButton.hidden = true;
      if (S.subtitleButton) S.subtitleButton.hidden = true;
      S.srtLink.hidden = true;
    }
    updateToolbar();
  }

  function updateToolbar() {
    if (!S.toolbar) return;
    var state = "idle";
    var label = "点击开始";
    var job = S.job;
    if (S.autoPausedForBuffer) {
      state = "buffering";
      label = "等待下一段…";
    } else if (job && job.status === "done") {
      state = S.dubEnabled ? "active" : "ready";
      label = S.dubEnabled ? "英语配音中" : "配音已就绪";
    } else if (job && isActiveStatus(job.status)) {
      if (job.result && chunksForJob(job).length && S.dubEnabled) {
        state = "active";
        label = "已预生成至 " + formatClock(job.result.readyUntil || S.readyUntil || 0);
      } else {
        state = "busy";
        label = job.status === "preparing"
          ? "准备全片…"
          : isActiveStatus(job.status) && job.result && chunksForJob(job).length
            ? "预生成中…"
            : String(job.progress !== undefined ? job.progress : 0) + "%";
      }
    } else if (S.busy || (job && isActiveStatus(job.status))) {
      state = "busy";
      label = String(job && job.progress !== undefined ? job.progress : 0) + "%";
    } else if (job && job.status === "cancelled") {
      state = S.dubEnabled ? "active" : "ready";
      label = "已停止";
    } else if (job && job.status === "error") {
      label = "生成失败";
    }
    S.toolbar.dataset.state = state;
    S.toolbarSub.textContent = label;
  }

  async function refreshHealth() {
    var adapter = getAdapter();
    if (!adapter) return;
    var now = Date.now();
    if (now - S.lastHealth < 5000 && S.healthOk !== null) return;
    S.lastHealth = now;
    try {
      var h = await adapter.health();
      S.healthOk = true;
      if (!S.settingsLoaded) loadSettings();
      var gpu = h && h.gpu;
      var deviceLabel = "CPU";
      if (gpu && gpu.cuda_available) deviceLabel = gpu.name || "CUDA GPU";
      if (isPlayableJob(S.job)) {
        S.foot.dataset.tone = "ok";
        renderCompletedFooter();
      } else {
        S.foot.textContent = "本地引擎在线 · " + deviceLabel + " · 音频只在本机处理";
        S.foot.dataset.tone = "ok";
      }
    } catch (_err) {
      S.healthOk = false;
      S.foot.textContent = "本地后端未启动或不可达（127.0.0.1:8766）";
      S.foot.dataset.tone = "error";
    }
  }

  function baseAudioUrl(job) {
    return getAdapter().audioUrl(job);
  }

  function toggleAudioMute() {
    if (!isPlayableJob(S.job) || !S.dubEnabled) return;
    S.dubMutedByUser = !S.dubMutedByUser;
    if (S.muteButton) {
      S.muteButton.textContent = S.dubMutedByUser ? "恢复英语音量" : "静音英语";
    }
    tickRuntime();
  }

  function ensureAudio(job) {
    if (!S.audio) {
      var audio = new Audio();
      audio.preload = "auto";
      audio.id = "bed-english-audio";
      audio.style.display = "none";
      audio.addEventListener("error", function () {
        if (S.healthOk) {
          S.statusText.textContent = "配音音轨加载失败，请检查本地后端。";
          S.statusText.dataset.tone = "error";
        }
      });
      S.root.appendChild(audio);
      S.audio = audio;
    }
    return S.audio;
  }

  function ensureGainGraph() {
    if (!S.video) return false;
    if (S.gainNode && S.gainVideo === S.video) return true;
    try {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return false;
      var ctx = new Ctx();
      var source = ctx.createMediaElementSource(S.video);
      var gain = ctx.createGain();
      gain.gain.value = 1;
      source.connect(gain);
      gain.connect(ctx.destination);
      S.gainCtx = ctx;
      S.gainSource = source;
      S.gainNode = gain;
      S.gainVideo = S.video;
      var resume = function () {
        if (S.gainCtx && S.gainCtx.state === "suspended") {
          var p = S.gainCtx.resume();
          if (p && p.catch) p.catch(function () {});
        }
      };
      document.addEventListener("pointerdown", resume, true);
      document.addEventListener("keydown", resume, true);
      resume();
      return true;
    } catch (_err) {
      S.gainCtx = null;
      S.gainNode = null;
      S.gainSource = null;
      S.gainVideo = null;
      return false;
    }
  }

  function setOriginalGain(value) {
    if (!S.gainNode || !S.gainCtx) return;
    try {
      if (S.gainCtx.state === "suspended") {
        var p = S.gainCtx.resume();
        if (p && p.catch) p.catch(function () {});
      }
      S.gainNode.gain.value = value;
    } catch (_err) {
      /* ignore */
    }
  }

  function applyDubbing(job, seekToClip) {
    if (!job || !job.result) return;
    S.job = job;
    S.appliedJobId = job.id;
    S.autoPausedForBuffer = false;
    S.resumeAfterBuffer = false;
    hideBufferNote();
    refreshFromJob(job);
    S.dubEnabled = true;
    ensureAudio();
    ensureGainGraph();
    if (S.video) {
      var initialVolume = Number(S.video.volume);
      if (!Number.isFinite(initialVolume)) initialVolume = 0;
      S.dubVolume = initialVolume > 0.01 ? initialVolume : 0.85;
      S.lastVideoVolume = initialVolume;
      S.dubMutedByUser = false;
    }
    if (S.muteButton) S.muteButton.textContent = "静音英语";
    if (S.video && S.clipEnd > 0 && seekToClip) {
      var t = Number(S.video.currentTime || 0);
      var isStream = job.kind === "stream" || !!(job.result && job.result.streaming);
      var target = null;
      if (isStream) {
        if (t < S.clipStart - 0.05) {
          target = S.clipStart + 0.02;
        } else if (S.resumeAfterFirstChunk && !chunkAt(t) && S.chunks.length) {
          target = S.clipStart + 0.02;
        }
      } else if (t < S.clipStart - 0.05 || t > S.clipEnd - 0.25) {
        target = S.clipStart + 0.02;
      }
      if (target !== null && Math.abs(t - target) > 0.05) {
        try {
          S.video.currentTime = target;
        } catch (_err) {
          /* player may not have metadata yet; sync will recover */
        }
      }
      if (S.resumeAfterFirstChunk) {
        S.resumeAfterFirstChunk = false;
        var vv = S.video;
        setTimeout(function () {
          var p = vv.play();
          if (p && p.catch) p.catch(function () {});
        }, 80);
      }
    }
    renderJob(job);
    S.toggle.textContent = "还原原声";
    updateToolbar();
    tickRuntime();
  }

  function restoreOriginalAudio() {
    if (S.video && S.wasMutedByDub) {
      try {
        S.video.muted = S.origMuted;
      } catch (_err) {
        /* ignore */
      }
      S.wasMutedByDub = false;
    }
  }

  function stopDubbing() {
    S.dubEnabled = false;
    S.autoPausedForBuffer = false;
    S.resumeAfterBuffer = false;
    S.resumeAfterFirstChunk = false;
    hideBufferNote();
    if (S.audio) {
      try {
        S.audio.pause();
      } catch (_err) {
        /* ignore */
      }
    }
    restoreOriginalAudio();
    setOriginalGain(1);
    hideSubtitle();
    if (S.muteButton) S.muteButton.hidden = true;
    if (isPlayableJob(S.job)) {
      S.toggle.hidden = false;
      S.toggle.textContent = "启用英语配音";
    }
    updateToolbar();
  }

  function toggleDubbing() {
    if (!isPlayableJob(S.job)) return;
    if (S.dubEnabled) {
      stopDubbing();
    } else {
      applyDubbing(S.job, true);
    }
  }

  async function cancelActiveJob() {
    if (!S.job || !S.job.id || !S.busy) return;
    if (S.cancelButton) S.cancelButton.disabled = true;
    try {
      if (typeof getAdapter().cancelJob !== "function") return;
      var latest = await getAdapter().cancelJob(S.job.id);
      if (latest && S.job && latest.id === S.job.id) {
        S.job = latest;
        renderJob(latest);
      }
    } catch (err) {
      if (S.statusText) {
        S.statusText.textContent = "停止失败：" + ((err && err.message) || String(err)).slice(0, 200);
        S.statusText.dataset.tone = "error";
      }
    } finally {
      if (S.cancelButton) S.cancelButton.disabled = false;
    }
  }

  function bindVideo(video) {
    if (S.video === video) return;
    if (S.video && S.wasMutedByDub) {
      try {
        S.video.muted = S.origMuted;
      } catch (_err) {
        /* ignore */
      }
      S.wasMutedByDub = false;
    }
    if (S.audio) {
      try {
        S.audio.pause();
      } catch (_err) {
        /* ignore */
      }
    }
    S.video = video;
    S.origMuted = Boolean(video.muted);
    if (S.dubEnabled) ensureGainGraph();
    if (!S.boundVideos.has(video)) {
      S.boundVideos.add(video);
      var events = [
        "play", "playing", "pause", "seeking", "seeked", "ratechange",
        "volumechange", "ended", "loadedmetadata", "emptied",
      ];
      events.forEach(function (name) {
        video.addEventListener(name, function () {
          if (S.video !== video || !S.dubEnabled) return;
          if (name === "volumechange" && S.gainNode && S.gainVideo === video) {
            var currentVolume = Number(video.volume);
            if (!Number.isFinite(currentVolume)) currentVolume = 0;
            // Ignore the client's own resets to zero; a real user volume
            // change is a positive value. Mute is controlled by our own button.
            if (currentVolume > 0.01 && currentVolume !== S.lastVideoVolume) {
              S.dubVolume = currentVolume;
              S.lastVideoVolume = currentVolume;
            }
          }
          if (name === "pause" || name === "ended") {
            if (S.audio && !S.audio.paused) S.audio.pause();
          }
          tickRuntime();
        }, { passive: true });
      });
    }
  }

  function pickVideo() {
    var videos = Array.prototype.slice.call(document.querySelectorAll("video"));
    var best = null;
    var bestArea = 0;
    for (var i = 0; i < videos.length; i += 1) {
      var rect = videos[i].getBoundingClientRect();
      if (rect.width < 160 || rect.height < 90) continue;
      var area = rect.width * rect.height;
      if (area > bestArea) {
        best = videos[i];
        bestArea = area;
      }
    }
    return best;
  }

  function hideSubtitle() {
    if (S.subtitleDrag) return;
    if (S.subtitle && S.subtitle.style.display !== "none") {
      S.subtitle.style.display = "none";
    }
    S.lastCueText = null;
  }

  function positionSubtitle(rect) {
    if (!S.subtitle) return;
    var style = S.subtitleStyle || normalizeSubtitleStyle(null);
    var x = clamp(Number(style.x) || 0.5, 0.08, 0.92);
    var y = clamp(Number(style.y) || 0.68, 0.06, 0.94);
    var width = Math.max(
      120,
      Math.min(rect.width * 0.84, 2 * Math.min(x, 1 - x) * rect.width - 14)
    );
    S.subtitle.style.left = (rect.left + rect.width * x) + "px";
    S.subtitle.style.top = (rect.top + rect.height * y) + "px";
    S.subtitle.style.width = width + "px";
    S.subtitle.style.fontSize = clamp(rect.width * 0.0285 * style.font_scale, 14, 96) + "px";
    S.subtitle.style.color = style.color || "#FFFFFF";
    S.subtitle.dataset.background = style.background === false ? "off" : "on";
  }

  function onSubtitlePointerDown(event) {
    if (event.button !== undefined && event.button !== 0) return;
    if (!S.subtitle || !S.video || S.subtitle.style.display === "none") return;
    var rect = S.video.getBoundingClientRect();
    if (rect.width < 120 || rect.height < 80) return;
    event.preventDefault();
    event.stopPropagation();
    if (S.subtitleDrag) {
      try {
        S.subtitle.releasePointerCapture(S.subtitleDrag.pointerId);
      } catch (_err) {
        /* ignore */
      }
    }
    S.subtitleDrag = {
      pointerId: event.pointerId,
      startClientX: event.clientX,
      startClientY: event.clientY,
      startX: S.subtitleStyle.x,
      startY: S.subtitleStyle.y,
      rect: rect,
      moved: false,
    };
    S.subtitle.classList.add("dragging");
    try {
      S.subtitle.setPointerCapture(event.pointerId);
    } catch (_err) {
      /* ignore */
    }
  }

  function onSubtitlePointerMove(event) {
    var drag = S.subtitleDrag;
    if (!drag || event.pointerId !== drag.pointerId) return;
    event.preventDefault();
    event.stopPropagation();
    var x = clamp(
      drag.startX + (event.clientX - drag.startClientX) / drag.rect.width, 0.08, 0.92
    );
    var y = clamp(
      drag.startY + (event.clientY - drag.startClientY) / drag.rect.height, 0.06, 0.94
    );
    if (Math.abs(x - S.subtitleStyle.x) > 0.0001 || Math.abs(y - S.subtitleStyle.y) > 0.0001) {
      drag.moved = true;
    }
    S.subtitleStyle = normalizeSubtitleStyle(
      Object.assign({}, S.subtitleStyle, { x: x, y: y })
    );
    updateSubtitleStyleControls();
    positionSubtitle(drag.rect);
  }

  function onSubtitlePointerEnd(event) {
    var drag = S.subtitleDrag;
    if (!drag || (event && event.pointerId !== drag.pointerId)) return;
    S.subtitleDrag = null;
    if (S.subtitle) S.subtitle.classList.remove("dragging");
    try {
      if (
        S.subtitle && S.subtitle.hasPointerCapture &&
        S.subtitle.hasPointerCapture(drag.pointerId)
      ) {
        S.subtitle.releasePointerCapture(drag.pointerId);
      }
    } catch (_err) {
      /* ignore */
    }
    if (event) {
      event.preventDefault();
      event.stopPropagation();
    }
    if (drag.moved) {
      persistSubtitleStyle({ x: S.subtitleStyle.x, y: S.subtitleStyle.y });
    } else if (S.video && S.subtitle && S.subtitle.style.display === "block") {
      positionSubtitle(S.video.getBoundingClientRect());
    }
  }

  function showCue(time) {
    if (!S.subtitle || !S.subtitleText || !S.video) return;
    if (!S.showSubtitles) {
      hideSubtitle();
      return;
    }
    var active = null;
    for (var i = 0; i < S.cues.length; i += 1) {
      var cue = S.cues[i];
      if (time >= cue.start - 0.03 && time <= cue.end + 0.05) {
        active = cue;
        break;
      }
    }
    if (!active) {
      hideSubtitle();
      return;
    }
    var rect = S.video.getBoundingClientRect();
    if (rect.width < 120 || rect.height < 80) {
      hideSubtitle();
      return;
    }
    if (S.lastCueText !== active.text) {
      S.subtitleText.textContent = active.text;
      S.lastCueText = active.text;
    }
    S.subtitle.style.display = "block";
    positionSubtitle(rect);
  }

  function syncPlayback() {
    if (S.syncing) return;
    S.syncing = true;
    try {
      var video = S.video;
      var audio = S.audio;
      if (!S.dubEnabled || !video || !audio) return;
      var t = Number(video.currentTime || 0);
      var inRange = t >= S.clipStart - 0.03 && t < S.clipEnd - 0.02;
      if (!inRange) {
        if (!audio.paused) audio.pause();
        restoreOriginalAudio();
        setOriginalGain(1);
        hideSubtitle();
        if (S.autoPausedForBuffer) {
          S.autoPausedForBuffer = false;
          hideBufferNote();
          updateToolbar();
        }
        return;
      }
      var chunk = chunkAt(t);
      if (!chunk) {
        // Inside the selected range, but this moment has not been generated yet.
        if (!audio.paused) audio.pause();
        hideSubtitle();
        if (!video.paused && !video.ended) {
          try {
            video.pause();
          } catch (_err) {
            /* ignore */
          }
          var streamActive = !!(S.job && isActiveStatus(S.job.status));
          S.autoPausedForBuffer = streamActive;
          S.resumeAfterBuffer = streamActive;
        }
        if (S.autoPausedForBuffer || (S.busy && t >= S.readyUntil - 0.1)) {
          showBufferNote("已播到预生成边界，正在续写下一段英语配音；完成后会自动继续播放。");
          S.audioChunkKey = "";
          updateToolbar();
        }
        return;
      }
      if (S.autoPausedForBuffer) {
        S.autoPausedForBuffer = false;
        hideBufferNote();
        if (S.resumeAfterBuffer && video.paused) {
          S.resumeAfterBuffer = false;
          var resumePromise = video.play();
          if (resumePromise && resumePromise.catch) resumePromise.catch(function () {});
        }
        updateToolbar();
      }
      var baseVol = Number(video.volume);
      if (!Number.isFinite(baseVol)) baseVol = 0;
      var vol;
      if (S.gainNode && S.gainVideo === video) {
        setOriginalGain(0);
        vol = S.dubMutedByUser ? 0 : (S.dubVolume > 0.01 ? S.dubVolume : 0.85);
      } else {
        if (!video.muted) {
          video.muted = true;
          S.wasMutedByDub = true;
        }
        vol = S.dubMutedByUser ? 0 : (baseVol > 0.01 ? baseVol : (S.dubVolume > 0.01 ? S.dubVolume : 0.85));
      }
      audio.volume = clamp(vol, 0, 1);
      var rate = clamp(Number(video.playbackRate) || 1, 0.25, 4);
      audio.playbackRate = rate;
      try {
        audio.preservesPitch = true;
        audio.mozPreservesPitch = true;
        audio.webkitPreservesPitch = true;
      } catch (_err) {
        /* ignore */
      }

      var job = S.job || {};
      var url;
      try {
        url = getAdapter().audioUrl(job, chunk);
      } catch (_err) {
        return;
      }
      var key = (job.id || "") + ":" + (chunk.index !== undefined ? chunk.index : 0);
      if (S.audioJobId !== job.id) {
        S.audioJobId = job.id || "";
        S.audioChunkKey = "";
      }
      if (S.audioChunkKey !== key || S.audioSrc !== url) {
        S.audioChunkKey = key;
        S.audioSrc = url;
        audio.src = url;
        audio.load();
      }
      var chunkStart = Number(chunk.start || S.clipStart);
      var chunkDuration = Number(
        chunk.duration || Math.max(0.05, Number(chunk.end || 0) - chunkStart)
      );
      var desired = clamp(t - chunkStart, 0, Math.max(0, chunkDuration - 0.01));
      if (video.paused || video.ended) {
        if (!audio.paused) audio.pause();
        if (audio.readyState >= 1 && Math.abs(audio.currentTime - desired) > 0.06) {
          try {
            audio.currentTime = desired;
          } catch (_err) {
            /* ignore */
          }
        }
      } else {
        if (
          audio.readyState >= 1 &&
          (audio.paused || Math.abs(audio.currentTime - desired) > 0.18)
        ) {
          try {
            audio.currentTime = desired;
          } catch (_err) {
            /* ignore */
          }
        }
        if (audio.paused || audio.readyState < 2) {
          var pending = audio.play();
          if (pending && pending.catch) pending.catch(function () {});
        }
      }
      showCue(t);
    } finally {
      S.syncing = false;
    }
  }

  function positionUi() {
    if (!S.root || !S.toolbar) return;
    var video = S.video;
    if (!video) {
      S.toolbar.style.display = "none";
      if (S.panel) S.panel.style.display = "none";
      hideSubtitle();
      return;
    }
    var rect = video.getBoundingClientRect();
    var visible = (
      rect.width > 160 && rect.height > 90 &&
      rect.bottom > 40 && rect.top < window.innerHeight - 40 &&
      rect.right > 40 && rect.left < window.innerWidth - 40
    );
    S.toolbar.style.display = visible ? "flex" : "none";
    if (!visible) {
      if (S.panel) S.panel.style.display = "none";
      hideSubtitle();
      return;
    }
    var tw = S.toolbar.offsetWidth || 164;
    var left = clamp(rect.right - tw - 14, 8, Math.max(8, window.innerWidth - tw - 8));
    var top = clamp(rect.top + 14, 8, Math.max(8, window.innerHeight - 50));
    S.toolbar.style.left = left + "px";
    S.toolbar.style.top = top + "px";
    if (S.panelOpen && S.panel) {
      S.panel.style.display = "block";
      var pw = S.panel.offsetWidth || 324;
      var ph = S.panel.offsetHeight || 340;
      S.panel.style.left = clamp(rect.right - pw - 14, 8, Math.max(8, window.innerWidth - pw - 8)) + "px";
      S.panel.style.top = clamp(rect.top + 58, 8, Math.max(8, window.innerHeight - ph - 8)) + "px";
    } else if (S.panel) {
      S.panel.style.display = "none";
    }
    if (S.subtitle && S.subtitle.style.display === "block") positionSubtitle(rect);
  }

  function tickRuntime() {
    if (!S.started || !S.root) return;
    if (!S.root.isConnected) moveRoot();
    var video = pickVideo();
    if (video && video !== S.video) bindVideo(video);
    var now = Date.now();
    if (S.identityAt === 0) {
      S.identity = currentIdentity();
      S.identityAt = now;
    } else if (now - S.identityAt > 450) {
      S.identityAt = now;
      var id = currentIdentity();
      if (id && S.identity && id !== S.identity) handleIdentityChange(id);
      else if (!S.identity && id) S.identity = id;
    }
    if (S.panelOpen && now - S.lastHealth > 15000) refreshHealth();
    if (now - S.lastHeader > 1200 && !S.job) {
      S.lastHeader = now;
      var info = pageInfoSafe();
      if (info.title && S.panelTitle) S.panelTitle.textContent = shortTitle(info.title);
    }
    positionUi();
    if (S.dubEnabled) syncPlayback();
    else {
      if (S.wasMutedByDub) restoreOriginalAudio();
      if (S.gainNode) setOriginalGain(1);
    }
  }

  function handleIdentityChange(newIdentity) {
    if (S.job && S.job.id && isActiveStatus(S.job.status) &&
        typeof getAdapter().cancelJob === "function") {
      try {
        var cancelPromise = getAdapter().cancelJob(S.job.id);
        if (cancelPromise && cancelPromise.catch) cancelPromise.catch(function () {});
      } catch (_err) {
        /* ignore */
      }
    }
    stopDubbing();
    stopPolling();
    S.job = null;
    S.jobId = null;
    S.cues = [];
    S.chunks = [];
    S.readyUntil = 0;
    S.appliedJobId = null;
    S.audioChunkKey = "";
    S.audioJobId = "";
    S.autoPausedForBuffer = false;
    S.resumeAfterBuffer = false;
    S.resumeAfterFirstChunk = false;
    hideBufferNote();
    S.clipStart = 0;
    S.clipEnd = 0;
    S.clipDuration = 0;
    S.busy = false;
    S.identity = newIdentity;
    S.identityAt = Date.now();
    hideMenu();
    hideSubtitle();
    renderIdle();
    lookupSavedJob();
  }

  function stopPolling() {
    if (S.pollTimer) {
      clearInterval(S.pollTimer);
      S.pollTimer = null;
    }
  }

  function startPolling(job) {
    if (!job || !job.id) return;
    stopPolling();
    S.jobId = job.id;
    S.busy = true;
    S.pollFailures = 0;
    var id = job.id;
    var poll = async function () {
      if (!S.job || S.job.id !== id || S.jobId !== id) return;
      try {
        var latest = await getAdapter().getJob(id);
        if (!S.job || S.job.id !== id || S.jobId !== id) return;
        S.pollFailures = 0;
        S.job = latest;
        renderJob(latest);
        var hasBlocks = isPlayableJob(latest);
        var isStream = latest.kind === "stream" || !!(latest.result && latest.result.streaming);
        if (isStream && hasBlocks && S.appliedJobId !== latest.id) {
          // First audio block is ready: start (or resume) playback immediately.
          applyDubbing(latest, true);
        }
        if (latest.status === "done") {
          stopPolling();
          S.busy = false;
          S.job = latest;
          if (S.appliedJobId !== latest.id && hasBlocks) {
            applyDubbing(latest, true);
          } else {
            renderJob(latest);
          }
        } else if (latest.status === "error" || latest.status === "cancelled") {
          stopPolling();
          S.busy = false;
          S.job = latest;
          S.autoPausedForBuffer = false;
          S.resumeAfterBuffer = false;
          hideBufferNote();
          if (latest.status === "cancelled" && S.resumeAfterFirstChunk) {
            S.resumeAfterFirstChunk = false;
          }
          renderJob(latest);
        }
      } catch (_err) {
        S.pollFailures += 1;
        if (S.pollFailures >= 5) {
          stopPolling();
          S.busy = false;
          renderJob({
            id: id,
            status: "error",
            progress: 0,
            error: "无法联系本地后端（127.0.0.1:8766），请确认服务已启动后重试。",
          });
        }
      }
    };
    S.pollTimer = setInterval(poll, 900);
    poll();
  }

  async function startJobFromControls(options) {
    if (!S.started || !getAdapter()) return;
    if (S.busy) return;
    var video = S.video || pickVideo();
    if (!video) {
      if (S.statusText) {
        S.statusText.textContent = "尚未找到正在播放的视频。";
        S.statusText.dataset.tone = "error";
      }
      return;
    }
    if (!S.video) bindVideo(video);
    var range = options && options.range ? options.range : (S.rangeSelect ? S.rangeSelect.value : S.range);
    var start = 0;
    var duration = null;
    var stream = false;
    if (options && options.start !== undefined) {
      start = Math.max(0, Number(options.start) || 0);
      duration = options.duration === undefined ? null : options.duration;
      stream = Boolean(options.stream);
    } else if (range === "stream_full") {
      start = 0;
      duration = null;
      stream = true;
    } else if (range === "stream_current") {
      start = Math.max(0, Number(video.currentTime) || 0);
      duration = null;
      stream = true;
    } else if (range === "full") {
      duration = null;
      stream = true;
    } else if (range === "current45") {
      start = Math.max(0, Number(video.currentTime) || 0);
      duration = 45;
    } else {
      duration = Number(range) || 45;
    }

    if (stream) {
      var videoRemaining = (Number(video.duration) || 0) - start;
      if (Number.isFinite(videoRemaining) && videoRemaining > 0 && videoRemaining < 6.0) {
        openPanel(true);
        S.statusText.textContent = "离视频结尾太近（不足 6 秒），请从更早的位置开始滚动配音。";
        S.statusText.dataset.tone = "error";
        return;
      }
    }

    if (S.dubEnabled) stopDubbing();
    var forceRegenerate = Boolean(S.job && (S.job.status === "done" || S.job.status === "cancelled"));
    S.appliedJobId = null;
    S.chunks = [];
    S.cues = [];
    S.readyUntil = 0;
    S.audioChunkKey = "";
    S.audioJobId = "";
    S.audioSrc = "";
    S.autoPausedForBuffer = false;
    S.resumeAfterBuffer = false;
    S.resumeAfterFirstChunk = false;
    hideBufferNote();
    if (S.audio) {
      try {
        S.audio.pause();
        S.audio.removeAttribute("src");
        S.audio.load();
      } catch (_err) {
        /* ignore */
      }
    }
    if (stream) {
      S.resumeAfterFirstChunk = !video.paused;
      try {
        var videoNow = Number(video.currentTime) || 0;
        if (Math.abs(videoNow - start) > 0.25) video.currentTime = start + 0.02;
        video.pause();
      } catch (_err) {
        /* ignore */
      }
    }
    openPanel(true);
    S.busy = true;
    S.primary.disabled = true;
    S.primary.textContent = stream ? "正在准备流式配音…" : "正在创建任务…";
    S.statusText.textContent = stream
      ? "正在建立滚动会话：准备第一段约 20–30 秒的英语配音…"
      : "正在联系本地引擎…";
    S.statusText.dataset.tone = "";
    S.progressWrap.style.display = "block";
    S.progressBar.style.width = "3%";
    S.toolbar.dataset.state = "busy";
    S.toolbarSub.textContent = "…";
    var info = pageInfoSafe();
    try {
      var job = await getAdapter().createJob({
        url: info.url || location.href,
        page: info.page,
        start: start,
        duration: duration,
        title: info.title || document.title,
        force: forceRegenerate,
        stream: stream,
      });
      S.job = job;
      S.jobId = job.id;
      rememberJob(job.id);
      renderJob(job);
      var hasBlocks = isPlayableJob(job);
      var isStream = job.kind === "stream" || !!(job.result && job.result.streaming);
      if (job.status === "done") {
        S.busy = false;
        applyDubbing(job, true);
      } else if (isStream && hasBlocks) {
        applyDubbing(job, true);
        startPolling(job);
      } else if (isActiveStatus(job.status) || job.status === "queued") {
        startPolling(job);
      }
    } catch (err) {
      S.busy = false;
      S.resumeAfterFirstChunk = false;
      S.job = { id: "", status: "error", error: (err && err.message) || String(err), progress: 0 };
      renderJob(S.job);
    }
  }

  async function lookupSavedJob() {
    var adapter = getAdapter();
    if (!adapter || !S.identity) {
      renderIdle();
      return;
    }
    var saved = storageGet(jobStorageKey());
    if (!saved) {
      renderIdle();
      return;
    }
    try {
      var job = await adapter.getJob(saved);
      if (!job || currentIdentity() !== S.identity) return;
      var info = pageInfoSafe();
      var req = job.request || {};
      if (info.bvid && req.bvid && info.bvid !== req.bvid) {
        renderIdle();
        return;
      }
      if (info.page && req.page && Number(info.page) !== Number(req.page)) {
        renderIdle();
        return;
      }
      S.job = job;
      S.jobId = job.id;
      if (job.status === "done") {
        renderJob(job);
        applyDubbing(job, false);
      } else if (isActiveStatus(job.status) || job.status === "queued") {
        renderJob(job);
        if (isPlayableJob(job)) applyDubbing(job, false);
        startPolling(job);
      } else {
        renderJob(job);
        if (isPlayableJob(job)) applyDubbing(job, false);
      }
    } catch (_err) {
      renderIdle();
    }
  }

  function providerLabel() {
    var voice = S.job && S.job.result && S.job.result.voice;
    if (!voice) return "";
    var similarity = typeof voice.similarity === "number" ? Math.round(voice.similarity * 100) : null;
    var suffix = similarity !== null ? " · 声纹余弦 " + similarity + "%" : "";
    return "语义与时间轴已对齐" + suffix;
  }

  function renderCompletedFooter() {
    if (!S.foot || !S.job || !isPlayableJob(S.job)) return;
    var result = S.job.result || {};
    var rangeText;
    if (result.streaming) {
      rangeText = result.complete
        ? "整片已生成 " + formatClock(result.clipStart || 0) + "–" + formatClock(result.clipEnd || S.clipEnd)
        : "已预生成至 " + formatClock(result.readyUntil || S.readyUntil) + " / " + formatClock(result.clipEnd || S.clipEnd);
    } else {
      rangeText = "片段 " + (result.clipStart || 0).toFixed(1) + "s–" + (result.clipEnd || 0).toFixed(1) + "s";
    }
    S.foot.textContent = rangeText + " · " + (S.healthOk === false ? "后端离线" : "仅在本机处理");
    S.foot.dataset.tone = S.healthOk === false ? "error" : "ok";
  }

  // Hook into renderJob without changing its public behavior too much.
  var originalRenderJob = renderJob;
  renderJob = function (job) {
    originalRenderJob(job);
    if (job && isPlayableJob(job)) renderCompletedFooter();
  };

  function hideMenu() {
    if (S.menu && S.menu.parentNode) S.menu.parentNode.removeChild(S.menu);
    S.menu = null;
    S.menuOpen = false;
  }

  function showMenu(clientX, clientY) {
    hideMenu();
    if (!S.root) return;
    var menu = el("div", "bed-menu");
    menu.setAttribute("role", "menu");
    var ready = isPlayableJob(S.job);
    var active = S.busy || (S.job && isActiveStatus(S.job.status));

    var startItem = el("button", "bed-menu-item bed-menu-primary");
    startItem.type = "button";
    startItem.disabled = active;
    startItem.appendChild(el("span", "bed-menu-title", active ? "英语配音生成中…" : "把这集换成英语配音"));
    startItem.appendChild(el("span", "bed-menu-desc", "保留画面与原声线 · 英文字幕"));
    startItem.addEventListener("click", function (event) {
      event.stopPropagation();
      hideMenu();
      startJobFromControls();
    });
    menu.appendChild(startItem);

    if (ready) {
      var toggleItem = el("button", "bed-menu-item");
      toggleItem.type = "button";
      toggleItem.appendChild(el("span", "bed-menu-title", S.dubEnabled ? "还原原声" : "启用英语配音"));
      toggleItem.addEventListener("click", function (event) {
        event.stopPropagation();
        hideMenu();
        toggleDubbing();
      });
      menu.appendChild(toggleItem);
    }

    var panelItem = el("button", "bed-menu-item");
    panelItem.type = "button";
    panelItem.appendChild(el("span", "bed-menu-title", "打开英语配音面板"));
    panelItem.addEventListener("click", function (event) {
      event.stopPropagation();
      hideMenu();
      openPanel(true);
    });
    menu.appendChild(panelItem);
    S.root.appendChild(menu);
    S.menu = menu;
    S.menuOpen = true;
    var rect = menu.getBoundingClientRect();
    var x = clamp(clientX, 8, Math.max(8, window.innerWidth - rect.width - 8));
    var y = clamp(clientY, 8, Math.max(8, window.innerHeight - rect.height - 8));
    menu.style.left = x + "px";
    menu.style.top = y + "px";
  }

  function onContextMenu(event) {
    if (!S.root || !S.video) return;
    var target = event.target;
    if (target && target.closest && target.closest("#bed-ui-root")) return;
    if (event.shiftKey) return; // Shift + 右键保留浏览器/网站原生菜单
    var rect = S.video.getBoundingClientRect();
    var insideVideo = (
      rect.width > 160 && rect.height > 90 &&
      event.clientX >= rect.left && event.clientX <= rect.right &&
      event.clientY >= rect.top && event.clientY <= rect.bottom
    );
    if (!insideVideo) return;
    event.preventDefault();
    event.stopPropagation();
    showMenu(event.clientX, event.clientY);
  }

  async function init(adapter) {
    if (!adapter) throw new Error("bili-en-dub core requires an adapter");
    S.adapter = adapter;
    if (!S.started) {
      S.started = true;
      S.range = storageGet("biliEnDub:range") || "stream_current";
      if (S.range === "full") S.range = "stream_full";
      if (!["stream_current", "stream_full", "30", "45", "60", "current45"].includes(S.range)) {
        S.range = "stream_current";
      }
      var boot = function () {
        injectUi();
        if (S.rangeSelect) S.rangeSelect.value = S.range;
        S.root.addEventListener("click", function (event) {
          event.stopPropagation();
        });
        S.identity = currentIdentity();
        S.identityAt = Date.now();
        renderIdle();
        refreshHealth();
        lookupSavedJob();
        loadSettings();
        S.lastTick = setInterval(tickRuntime, 100);
        tickRuntime();
      };
      if (document.body) boot();
      else document.addEventListener("DOMContentLoaded", boot, { once: true });
    } else {
      refreshHealth();
      loadSettings();
    }
  }

  function triggerFromContext() {
    openPanel(true);
    if (isPlayableJob(S.job) && !S.dubEnabled) {
      applyDubbing(S.job, true);
    } else if (!S.job || S.job.status === "error" || S.job.status === "cancelled") {
      startJobFromControls();
    }
  }

  function getState() {
    return {
      started: S.started,
      panelOpen: S.panelOpen,
      busy: S.busy,
      dubEnabled: S.dubEnabled,
      hasJob: !!S.job,
      jobId: S.job && S.job.id,
      jobKind: S.job && S.job.kind,
      jobStatus: S.job && S.job.status,
      progress: S.job && S.job.progress,
      cues: S.cues.length,
      chunks: S.chunks.length,
      readyUntil: S.readyUntil,
      streaming: !!(S.job && S.job.kind === "stream"),
      autoPausedForBuffer: S.autoPausedForBuffer,
      appliedJobId: S.appliedJobId,
      audioChunkKey: S.audioChunkKey,
      clipStart: S.clipStart,
      clipEnd: S.clipEnd,
      audioPaused: S.audio ? S.audio.paused : null,
      videoMuted: S.video ? S.video.muted : null,
      videoVolume: S.video ? S.video.volume : null,
      audioVolume: S.audio ? S.audio.volume : null,
      volumeMode: S.gainNode && S.gainVideo === S.video ? "gain" : (S.wasMutedByDub ? "mute" : "none"),
      audioCtxState: S.gainCtx ? S.gainCtx.state : null,
      dubVolume: S.dubVolume,
      dubMutedByUser: S.dubMutedByUser,
      currentTime: S.video ? S.video.currentTime : null,
      subtitleVisible: !!(S.subtitle && S.subtitle.style.display === "block"),
      showSubtitles: S.showSubtitles,
      subtitleStyle: S.subtitleStyle,
      subtitleDragging: !!S.subtitleDrag,
      settingsLoaded: S.settingsLoaded,
      asrProvider: S.settings && S.settings.asr ? S.settings.asr.provider : null,
      backgroundMode: S.settings ? S.settings.background_mode : null,
      diarizationMode: S.settings ? S.settings.diarization_mode : null,
      danmakuMode: S.danmakuMode,
      danmakuApplied: S.danmakuApplied.size,
      danmakuQueue: S.danmakuQueue.length,
      settingsCapabilities: S.settingsMeta || null,
      healthOk: S.healthOk,
      identity: S.identity,
      error: S.job && S.job.error,
    };
  }

  globalThis.__biliEnDubCore = {
    init: init,
    openPanel: openPanel,
    startJobFromControls: startJobFromControls,
    toggleDubbing: toggleDubbing,
    toggleAudioMute: toggleAudioMute,
    cancelActiveJob: cancelActiveJob,
    stopDubbing: stopDubbing,
    toggleEnglishSubtitles: toggleEnglishSubtitles,
    loadSettings: loadSettings,
    saveSettingsFromUi: saveSettingsFromUi,
    triggerFromContext: triggerFromContext,
    getState: getState,
    _startJobAt: function (start, duration) {
      return startJobFromControls({ start: start, duration: duration });
    },
  };
})();
