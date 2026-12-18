/* Service worker: local backend proxy, Bilibili cookies and native context menu. */
"use strict";

const DEFAULT_BACKEND = "http://127.0.0.1:8766";

async function getBackend() {
  const stored = await chrome.storage.local.get({ backend: DEFAULT_BACKEND });
  return String(stored.backend || DEFAULT_BACKEND).replace(/\/+$/, "");
}

async function fetchJson(url, options, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs || 15000);
  try {
    const response = await fetch(url, { ...(options || {}), signal: controller.signal });
    const text = await response.text();
    let body = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch (_err) {
      body = null;
    }
    if (!response.ok) {
      let detail = body && (body.detail || body.message || body.error);
      if (detail && typeof detail !== "string") detail = JSON.stringify(detail);
      throw new Error(detail || text.slice(0, 220) || "HTTP " + response.status);
    }
    return body;
  } catch (err) {
    if (err && err.name === "AbortError") {
      throw new Error("本地后端响应超时");
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

async function getBilibiliCookies() {
  try {
    const cookies = await chrome.cookies.getAll({ url: "https://www.bilibili.com" });
    return cookies.map((cookie) => ({
      name: cookie.name,
      value: cookie.value,
      domain: cookie.domain,
    }));
  } catch (_err) {
    return [];
  }
}

async function handleMessage(message) {
  const backend = await getBackend();
  if (message.type === "BED_HEALTH") {
    try {
      const health = await fetchJson(backend + "/health", {}, 4500);
      return { ok: true, backend, health };
    } catch (err) {
      return { ok: false, backend, error: (err && err.message) || "本地后端不可达" };
    }
  }
  if (message.type === "BED_GET_JOB") {
    try {
      const job = await fetchJson(
        backend + "/api/jobs/" + encodeURIComponent(message.id),
        {},
        15000
      );
      return { ok: true, backend, job };
    } catch (err) {
      return { ok: false, backend, error: (err && err.message) || "获取任务失败" };
    }
  }
  if (message.type === "BED_CREATE_JOB") {
    try {
      const payload = { ...(message.payload || {}) };
      payload.cookies = await getBilibiliCookies();
      const job = await fetchJson(
        backend + "/api/jobs",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        },
        30000
      );
      return { ok: true, backend, job };
    } catch (err) {
      return { ok: false, backend, error: (err && err.message) || "创建任务失败" };
    }
  }
  if (message.type === "BED_GET_AUDIO") {
    try {
      const allowedPath = typeof message.path === "string" &&
        /^\/api\/jobs\/[A-Za-z0-9_-]+\/(?:audio|blocks\/\d+\/audio)$/.test(message.path);
      const audioPath = allowedPath
        ? message.path
        : "/api/jobs/" + encodeURIComponent(message.id) + "/audio";
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 60000);
      let response;
      try {
        response = await fetch(
          backend + audioPath,
          { signal: controller.signal }
        );
      } finally {
        clearTimeout(timer);
      }
      if (!response.ok) {
        throw new Error("音频下载失败 HTTP " + response.status);
      }
      const buffer = await response.arrayBuffer();
      const bytes = new Uint8Array(buffer);
      let binary = "";
      const step = 0x8000;
      for (let offset = 0; offset < bytes.length; offset += step) {
        binary += String.fromCharCode.apply(null, bytes.subarray(offset, offset + step));
      }
      return {
        ok: true,
        backend,
        base64: btoa(binary),
        mime: response.headers.get("content-type") || "audio/mp4",
      };
    } catch (err) {
      return { ok: false, backend, error: (err && err.message) || "音频读取失败" };
    }
  }
  if (message.type === "BED_CANCEL_JOB") {
    try {
      const job = await fetchJson(
        backend + "/api/jobs/" + encodeURIComponent(message.id) + "/cancel",
        { method: "POST" },
        10000
      );
      return { ok: true, backend, job };
    } catch (err) {
      return { ok: false, backend, error: (err && err.message) || "停止任务失败" };
    }
  }
  if (message.type === "BED_GET_SETTINGS") {
    try {
      const settings = await fetchJson(backend + "/api/settings", {}, 15000);
      return { ok: true, backend, settings };
    } catch (err) {
      return { ok: false, backend, error: (err && err.message) || "读取设置失败" };
    }
  }
  if (message.type === "BED_SAVE_SETTINGS") {
    try {
      const settings = await fetchJson(
        backend + "/api/settings",
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(message.payload || {}),
        },
        30000
      );
      return { ok: true, backend, settings };
    } catch (err) {
      return { ok: false, backend, error: (err && err.message) || "保存设置失败" };
    }
  }
  if (message.type === "BED_TRANSLATE_DANMAKU") {
    try {
      const result = await fetchJson(
        backend + "/api/danmaku/translate",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ texts: message.texts || [] }),
        },
        30000
      );
      return { ok: true, backend, result };
    } catch (err) {
      return { ok: false, backend, error: (err && err.message) || "弹幕翻译失败" };
    }
  }
  return { ok: false, error: "未知消息类型" };
}

chrome.runtime.onMessage.addListener(function (message, _sender, sendResponse) {
  handleMessage(message)
    .then((response) => sendResponse(response))
    .catch((err) => sendResponse({ ok: false, error: (err && err.message) || String(err) }));
  return true;
});

function ensureContextMenu() {
  chrome.contextMenus.removeAll(function () {
    chrome.contextMenus.create(
      {
        id: "bed-context-dub",
        title: "英语配音：保留原声线 + 英文字幕",
        contexts: ["video"],
        documentUrlPatterns: ["https://www.bilibili.com/*"],
      },
      function () {
        // Reading lastError avoids noisy duplicate-item errors in the worker log.
        void chrome.runtime.lastError;
      }
    );
  });
}

chrome.runtime.onInstalled.addListener(ensureContextMenu);
chrome.runtime.onStartup.addListener(ensureContextMenu);

chrome.contextMenus.onClicked.addListener(function (info, tab) {
  if (info.menuItemId !== "bed-context-dub" || !tab || !tab.id) return;
  chrome.tabs.sendMessage(tab.id, { type: "BED_CONTEXT_DUB" }, function () {
    void chrome.runtime.lastError;
  });
});
