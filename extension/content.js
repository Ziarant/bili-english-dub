/* Chrome extension adapter for the shared Bili English Dub UI. */
(function () {
  "use strict";

  if (globalThis.__biliEnDubExtensionLoaded) return;
  globalThis.__biliEnDubExtensionLoaded = true;

  var backend = "http://127.0.0.1:8766";
  var audioBlobUrls = Object.create(null);

  function send(message) {
    return new Promise(function (resolve) {
      try {
        chrome.runtime.sendMessage(message, function (response) {
          if (chrome.runtime.lastError) {
            resolve({ ok: false, error: chrome.runtime.lastError.message });
          } else {
            resolve(response || { ok: false, error: "后台没有响应" });
          }
        });
      } catch (err) {
        resolve({ ok: false, error: (err && err.message) || String(err) });
      }
    });
  }

  function parsePage() {
    var url = location.href;
    var match = url.match(/BV[0-9A-Za-z]{10}/);
    var params = new URLSearchParams(location.search);
    var page = Number(params.get("p") || 1);
    if (!Number.isFinite(page) || page < 1) page = 1;
    var title = "";
    var og = document.querySelector('meta[property="og:title"]');
    if (og && og.content) title = og.content.trim();
    if (!title) {
      var heading = document.querySelector("h1.video-title, h1[class*='video-title'], .video-title");
      if (heading && heading.textContent) title = heading.textContent.trim();
    }
    if (!title) {
      title = String(document.title || "").replace(/_哔哩哔哩.*$/, "").trim();
    }
    return {
      url: url,
      bvid: match ? match[0] : null,
      page: Math.floor(page),
      title: title,
    };
  }

  async function ensureBlockAudioBlobs(job) {
    if (!job || !job.id) return;
    var result = job.result || {};
    var blocks = [];
    if (Array.isArray(result.blocks)) blocks = result.blocks;
    else if (result.audioUrl) blocks = [{ index: 0, audioUrl: result.audioUrl }];
    for (var i = 0; i < blocks.length; i += 1) {
      var block = blocks[i];
      var index = block.index !== undefined ? block.index : i;
      var key = job.id + ":" + index;
      if (audioBlobUrls[key]) continue;
      var path = block.audioUrl || ("/api/jobs/" + encodeURIComponent(job.id) + "/audio");
      var response = await send({ type: "BED_GET_AUDIO", id: job.id, path: path });
      if (!response.ok) throw new Error(response.error || "音轨读取失败");
      backend = response.backend || backend;
      var binary = atob(response.base64);
      var bytes = new Uint8Array(binary.length);
      for (var j = 0; j < binary.length; j += 1) bytes[j] = binary.charCodeAt(j);
      var blob = new Blob([bytes], { type: response.mime || "audio/mp4" });
      audioBlobUrls[key] = URL.createObjectURL(blob);
    }
  }

  var adapter = {
    kind: "chrome-extension",

    health: async function () {
      var response = await send({ type: "BED_HEALTH" });
      if (!response.ok) throw new Error(response.error || "本地后端不可达");
      backend = response.backend || backend;
      return response.health;
    },

    getSettings: async function () {
      var response = await send({ type: "BED_GET_SETTINGS" });
      if (!response.ok) throw new Error(response.error || "读取设置失败");
      backend = response.backend || backend;
      return response.settings;
    },

    saveSettings: async function (payload) {
      var response = await send({ type: "BED_SAVE_SETTINGS", payload: payload });
      if (!response.ok) throw new Error(response.error || "保存设置失败");
      backend = response.backend || backend;
      return response.settings;
    },

    translateDanmaku: async function (texts) {
      var response = await send({ type: "BED_TRANSLATE_DANMAKU", texts: texts || [] });
      if (!response.ok) throw new Error(response.error || "弹幕翻译失败");
      backend = response.backend || backend;
      return response.result;
    },

    createJob: async function (payload) {
      var response = await send({ type: "BED_CREATE_JOB", payload: payload });
      if (!response.ok) throw new Error(response.error || "创建任务失败");
      backend = response.backend || backend;
      if (response.job && response.job.result) await ensureBlockAudioBlobs(response.job);
      return response.job;
    },

    getJob: async function (id) {
      var response = await send({ type: "BED_GET_JOB", id: id });
      if (!response.ok) throw new Error(response.error || "获取任务失败");
      backend = response.backend || backend;
      if (response.job && response.job.result) await ensureBlockAudioBlobs(response.job);
      return response.job;
    },

    audioUrl: function (job, block) {
      var index = block && block.index !== undefined ? block.index : 0;
      var key = job.id + ":" + index;
      if (audioBlobUrls[key]) return audioBlobUrls[key];
      if (block && block.audioUrl) return backend.replace(/\/+$/, "") + block.audioUrl;
      return backend.replace(/\/+$/, "") + "/api/jobs/" + encodeURIComponent(job.id) + "/audio";
    },

    cancelJob: async function (id) {
      var response = await send({ type: "BED_CANCEL_JOB", id: id });
      if (!response.ok) throw new Error(response.error || "停止任务失败");
      backend = response.backend || backend;
      return response.job;
    },

    subtitleUrl: function (job) {
      return backend.replace(/\/+$/, "") + "/api/jobs/" + encodeURIComponent(job.id) + "/subtitles";
    },

    getPageInfo: parsePage,

    getIdentity: function () {
      var info = parsePage();
      if (info.bvid) return "bili://video/" + info.bvid + "?p=" + info.page;
      return location.origin + location.pathname + location.search;
    },
  };

  function start() {
    if (globalThis.__biliEnDubCore) globalThis.__biliEnDubCore.init(adapter);
  }

  if (document.body) start();
  else document.addEventListener("DOMContentLoaded", start, { once: true });

  chrome.runtime.onMessage.addListener(function (message) {
    if (message && message.type === "BED_CONTEXT_DUB" && globalThis.__biliEnDubCore) {
      globalThis.__biliEnDubCore.triggerFromContext();
    }
  });
})();
