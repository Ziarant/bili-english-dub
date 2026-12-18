/* Main-world adapter for the injected Bilibili desktop client build. */
(function () {
  "use strict";

  if (globalThis.__biliEnDubDesktopAdapterLoaded) return;
  globalThis.__biliEnDubDesktopAdapterLoaded = true;

  function cfg() {
    return globalThis.__BILI_EN_DUB_CONFIG__ || { apiBase: "http://127.0.0.1:8766" };
  }

  function apiBase() {
    return String(cfg().apiBase || "http://127.0.0.1:8766").replace(/\/+$/, "");
  }

  function ensureStyle() {
    var c = cfg();
    if (!c.css) return;
    var existing = document.getElementById("bed-ui-style");
    if (!existing) {
      existing = document.createElement("style");
      existing.id = "bed-ui-style";
      (document.head || document.documentElement).appendChild(existing);
    }
    if (existing.textContent !== c.css) existing.textContent = c.css;
  }

  async function fetchJson(path, options, timeoutMs) {
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, timeoutMs || 12000);
    try {
      var opts = Object.assign({}, options || {}, { signal: controller.signal });
      var response = await fetch(apiBase() + path, opts);
      var text = await response.text();
      var body = null;
      try { body = text ? JSON.parse(text) : null; } catch (_err) { body = null; }
      if (!response.ok) {
        var detail = body && (body.detail || body.message || body.error);
        if (detail && typeof detail !== "string") detail = JSON.stringify(detail);
        throw new Error(detail || text.slice(0, 220) || ("HTTP " + response.status));
      }
      return body;
    } catch (err) {
      if (err && err.name === "AbortError") throw new Error("本地后端响应超时");
      if (err instanceof TypeError) throw new Error("无法连接本地后端（" + apiBase() + "）");
      throw err;
    } finally {
      clearTimeout(timer);
    }
  }

  function findBvidInState() {
    try {
      var state = window.__INITIAL_STATE__;
      if (state) {
        if (typeof state.bvid === "string" && /^BV[0-9A-Za-z]{10}$/.test(state.bvid)) return state.bvid;
        if (state.videoData && typeof state.videoData.bvid === "string") return state.videoData.bvid;
        var dump = JSON.stringify(state);
        var found = dump.match(/BV[0-9A-Za-z]{10}/);
        if (found) return found[0];
      }
    } catch (_err) {
      /* state may contain circular data */
    }
    try {
      var historyDump = JSON.stringify(window.history.state || {});
      var historyFound = historyDump.match(/BV[0-9A-Za-z]{10}/);
      if (historyFound) return historyFound[0];
    } catch (_err) {
      /* ignore */
    }
    return null;
  }

  function getPageInfo() {
    var href = location.href;
    var bvidMatch = String(href).match(/BV[0-9A-Za-z]{10}/);
    var bvid = bvidMatch ? bvidMatch[0] : null;
    if (!bvid) {
      var canonical = document.querySelector('link[rel="canonical"]');
      if (canonical && canonical.href) {
        var cMatch = String(canonical.href).match(/BV[0-9A-Za-z]{10}/);
        if (cMatch) bvid = cMatch[0];
      }
    }
    if (!bvid) bvid = findBvidInState();
    if (!bvid) {
      var links = document.querySelectorAll('a[href*="/video/BV"]');
      for (var i = 0; i < links.length && i < 20; i += 1) {
        var linkMatch = String(links[i].getAttribute("href") || "").match(/BV[0-9A-Za-z]{10}/);
        if (linkMatch) { bvid = linkMatch[0]; break; }
      }
    }
    var page = 1;
    var pageMatch = String(href).match(/[?&]p=(\d+)/);
    if (pageMatch) page = Math.max(1, parseInt(pageMatch[1], 10) || 1);
    var title = "";
    var og = document.querySelector('meta[property="og:title"]');
    if (og && og.content) title = og.content.trim();
    if (!title) {
      var heading = document.querySelector("h1.video-title, h1[class*='video-title'], .video-title, [class*='video-title']");
      if (heading && heading.textContent) title = heading.textContent.trim().slice(0, 160);
    }
    if (!title) title = String(document.title || "").replace(/[_\-]哔哩哔哩.*$/, "").trim();
    var url = bvid
      ? "https://www.bilibili.com/video/" + bvid + (page > 1 ? "?p=" + page : "")
      : href;
    return { url: url, bvid: bvid, page: page, title: title };
  }

  function getIdentity() {
    var info = getPageInfo();
    if (info.bvid) return "bili://video/" + info.bvid + "?p=" + info.page;
    return location.href;
  }

  var adapter = {
    kind: "bilibili-desktop",

    health: function () {
      return fetchJson("/health", {}, 4500);
    },

    getSettings: function () {
      return fetchJson("/api/settings", {}, 15000);
    },

    saveSettings: function (payload) {
      return fetchJson("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload || {}),
      }, 30000);
    },

    translateDanmaku: function (texts) {
      return fetchJson("/api/danmaku/translate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ texts: texts || [] }),
      }, 30000);
    },

    createJob: async function (payload) {
      var info = getPageInfo();
      var body = Object.assign({}, payload || {}, {
        url: info.url,
        bvid: info.bvid,
        page: info.page,
        cookies: (cfg().cookies || []),
      });
      return fetchJson("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }, 30000);
    },

    getJob: function (id) {
      return fetchJson("/api/jobs/" + encodeURIComponent(id), {}, 15000);
    },

    audioUrl: function (job, block) {
      if (block && block.audioUrl) return apiBase() + block.audioUrl;
      return apiBase() + "/api/jobs/" + encodeURIComponent(job.id) + "/audio";
    },

    cancelJob: function (id) {
      return fetchJson("/api/jobs/" + encodeURIComponent(id) + "/cancel", {
        method: "POST",
      }, 15000);
    },

    subtitleUrl: function (job) {
      return apiBase() + "/api/jobs/" + encodeURIComponent(job.id) + "/subtitles";
    },

    getPageInfo: getPageInfo,
    getIdentity: getIdentity,
  };

  function start() {
    ensureStyle();
    if (globalThis.__biliEnDubCore) {
      globalThis.__biliEnDubCore.init(adapter);
    }
  }

  globalThis.__biliEnDubDesktopAdapter = adapter;
  if (document.body) start();
  else document.addEventListener("DOMContentLoaded", start, { once: true });
})();
