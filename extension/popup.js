"use strict";

const DEFAULT_BACKEND = "http://127.0.0.1:8766";
const statusEl = document.getElementById("status");
const dotEl = document.getElementById("dot");
const deviceEl = document.getElementById("device");
const hintEl = document.getElementById("hint");
const inputEl = document.getElementById("backend");
const saveButton = document.getElementById("save");
const resetButton = document.getElementById("reset");

function normalizeBackend(value) {
  let text = String(value || "").trim().replace(/\/+$/, "");
  if (text && !/^https?:\/\//i.test(text)) text = "http://" + text;
  try {
    const url = new URL(text);
    if (!["127.0.0.1", "localhost"].includes(url.hostname)) {
      throw new Error("为了安全，后端地址只能指向本机 127.0.0.1 或 localhost");
    }
    return url.origin;
  } catch (err) {
    throw new Error(err.message || "后端地址格式不正确");
  }
}

async function loadBackend() {
  const stored = await chrome.storage.local.get({ backend: DEFAULT_BACKEND });
  return stored.backend || DEFAULT_BACKEND;
}

async function checkHealth() {
  let backend;
  try {
    backend = normalizeBackend(inputEl.value || (await loadBackend()));
  } catch (err) {
    setStatus(false, err.message);
    return;
  }
  setStatus(null, "正在检查本地引擎…");
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);
    const response = await fetch(backend + "/health", { signal: controller.signal });
    clearTimeout(timer);
    if (!response.ok) throw new Error("HTTP " + response.status);
    const health = await response.json();
    const gpu = health.gpu || {};
    const device = gpu.cuda_available ? (gpu.name || "CUDA GPU") : "CPU";
    const models = health.models || {};
    const ready = (models.chatterbox || models.chatterbox_turbo) && models.faster_whisper && models.ffmpeg;
    setStatus(true, "本地引擎在线 · " + (ready ? "模型文件齐全" : "有模型文件缺失"));
    deviceEl.textContent = "设备：" + device + (health.activeJobId ? " · 正在处理 " + health.activeJobId : "");
    hintEl.className = "hint";
    hintEl.textContent = "本地后端只监听 127.0.0.1。登录 Cookie 仅发送给本机后端，用来下载当前视频的音频轨。";
  } catch (err) {
    setStatus(false, "本地后端不可达");
    deviceEl.textContent = "请先启动后端：scripts\\start-backend.cmd";
    hintEl.className = "hint err";
    hintEl.textContent = (err && err.name === "AbortError")
      ? "连接超时。确认本地后端已启动，端口为 8766。"
      : "连接失败：" + ((err && err.message) || "未知错误");
  }
}

function setStatus(ok, text) {
  dotEl.className = "status-dot" + (ok === true ? " ok" : ok === false ? " err" : "");
  statusEl.textContent = text;
}

saveButton.addEventListener("click", async () => {
  try {
    const backend = normalizeBackend(inputEl.value);
    await chrome.storage.local.set({ backend });
    inputEl.value = backend;
    saveButton.disabled = true;
    await checkHealth();
  } catch (err) {
    setStatus(false, err.message || "保存失败");
  } finally {
    saveButton.disabled = false;
  }
});

resetButton.addEventListener("click", async () => {
  await chrome.storage.local.set({ backend: DEFAULT_BACKEND });
  inputEl.value = DEFAULT_BACKEND;
  await checkHealth();
});

(async function init() {
  inputEl.value = await loadBackend();
  await checkHealth();
})();
