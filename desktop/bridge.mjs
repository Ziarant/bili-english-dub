#!/usr/bin/env node
/* Injects the shared UI into the official Bilibili Electron client over CDP.
 *
 * The official clipper is started by the launcher with Electron's standard
 * --remote-debugging-port flag. No app.asar bytes are modified.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const PORT = Number(process.env.BILI_EN_DUB_DEBUG_PORT || 9229);
const API_BASE = `http://127.0.0.1:${Number(process.env.BILI_DUB_PORT || 8766)}`;
const LOG_DIR = path.join(ROOT, "runtime", "logs");
const STATUS_FILE = path.join(LOG_DIR, "bridge-status.json");
fs.mkdirSync(LOG_DIR, { recursive: true });

const coreJs = fs.readFileSync(path.join(ROOT, "extension", "core.js"), "utf8");
const coreCss = fs.readFileSync(path.join(ROOT, "extension", "core.css"), "utf8");
const adapterJs = fs.readFileSync(path.join(HERE, "adapter.js"), "utf8");
const BASE_PRELOAD = [
  coreJs,
  adapterJs,
].join("\n;\n");

function stamp() {
  return new Date().toLocaleTimeString("zh-CN", { hour12: false });
}

function log(...args) {
  console.log(`[${stamp()}]`, ...args);
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function cookiesForConfig(cookies) {
  return (cookies || [])
    .filter((cookie) => /bilibili\.com$/i.test(String(cookie.domain || "").replace(/^\./, "")))
    .map((cookie) => ({ name: cookie.name, value: cookie.value, domain: cookie.domain }));
}

class CdpClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.nextId = 1;
    this.pending = new Map();
    this.listeners = new Map();
    this.closed = false;
    this.ws = null;
  }

  async open() {
    this.ws = new WebSocket(this.wsUrl);
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("CDP WebSocket handshake timeout")), 8000);
      this.ws.addEventListener("open", () => {
        clearTimeout(timer);
        resolve();
      });
      this.ws.addEventListener("error", (event) => {
        clearTimeout(timer);
        reject(new Error(event?.message || "CDP WebSocket error"));
      });
    });
    this.ws.addEventListener("message", (event) => {
      let message;
      try {
        message = JSON.parse(String(event.data));
      } catch {
        return;
      }
      if (message.id) {
        const pending = this.pending.get(message.id);
        if (!pending) return;
        this.pending.delete(message.id);
        if (message.error) pending.reject(new Error(message.error.message || JSON.stringify(message.error)));
        else pending.resolve(message.result || {});
        return;
      }
      if (message.method) {
        const handlers = this.listeners.get(message.method) || [];
        for (const handler of handlers) {
          try {
            handler(message.params || {});
          } catch (error) {
            log("listener error", message.method, String(error));
          }
        }
      }
    });
    this.ws.addEventListener("close", () => {
      this.closed = true;
      for (const pending of this.pending.values()) pending.reject(new Error("CDP connection closed"));
      this.pending.clear();
    });
  }

  send(method, params = {}) {
    if (this.closed) return Promise.reject(new Error("CDP connection closed"));
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`CDP timeout: ${method}`));
      }, 12000);
      this.pending.set(id, {
        resolve: (value) => { clearTimeout(timer); resolve(value); },
        reject: (error) => { clearTimeout(timer); reject(error); },
      });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  on(method, handler) {
    const list = this.listeners.get(method) || [];
    list.push(handler);
    this.listeners.set(method, list);
  }

  close() {
    this.closed = true;
    try { this.ws?.close(); } catch { /* ignore */ }
  }
}

async function listTargets() {
  const response = await fetch(`http://127.0.0.1:${PORT}/json/list`, {
    signal: AbortSignal.timeout(2500),
  });
  if (!response.ok) throw new Error(`CDP target list HTTP ${response.status}`);
  return response.json();
}

async function runtimeEval(cdp, expression) {
  const result = await cdp.send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: false,
  });
  if (result.exceptionDetails) {
    throw new Error(result.exceptionDetails.text || "Runtime.evaluate exception");
  }
  return result.result?.value;
}

function configScript(cookies, includeCss = false) {
  const config = { apiBase: API_BASE, cookies: cookiesForConfig(cookies) };
  if (includeCss) config.css = coreCss;
  return `(function(){var c=globalThis.__BILI_EN_DUB_CONFIG__||(globalThis.__BILI_EN_DUB_CONFIG__={});` +
    `c.apiBase=${JSON.stringify(config.apiBase)};c.cookies=${JSON.stringify(config.cookies)};` +
    (includeCss ? `c.css=${JSON.stringify(coreCss)};` : "") +
    `})();`;
}

function newDocumentSource() {
  const startConfig = `(function(){globalThis.__BILI_EN_DUB_CONFIG__={apiBase:${JSON.stringify(API_BASE)},cookies:[],css:${JSON.stringify(coreCss)}};})();`;
  return `${startConfig}\n;\n${BASE_PRELOAD}`;
}

class AttachedPage {
  constructor(target, cdp) {
    this.id = target.id;
    this.url = target.url || "";
    this.title = target.title || "";
    this.cdp = cdp;
    this.lastConfig = 0;
    this.lastCheck = 0;
    this.lastError = null;
    this.injections = 0;
    this.loaded = false;
    this.onLoad = async () => {
      this.loaded = true;
      this.lastConfig = 0;
      await this.syncConfig(true).catch((error) => log("sync after load failed", String(error)));
    };
  }

  async init() {
    await this.cdp.send("Runtime.enable");
    await this.cdp.send("Page.enable");
    await this.cdp.send("Network.enable");
    this.cdp.on("Page.loadEventFired", this.onLoad);
    await this.cdp.send("Page.addScriptToEvaluateOnNewDocument", {
      source: newDocumentSource(),
      runImmediately: false,
    });
    await this.syncConfig(true);
    await this.ensureInjected(true);
  }

  async fetchCookies() {
    try {
      const result = await this.cdp.send("Network.getAllCookies");
      return result.cookies || [];
    } catch (error) {
      this.lastError = String(error);
      return [];
    }
  }

  async syncConfig(includeCss) {
    const cookies = await this.fetchCookies();
    await runtimeEval(this.cdp, configScript(cookies, includeCss));
    this.lastConfig = Date.now();
  }

  async ensureInjected(force = false) {
    const now = Date.now();
    if (!force && now - this.lastCheck < 700) return;
    this.lastCheck = now;
    try {
      const hasCore = await runtimeEval(this.cdp, "Boolean(globalThis.__biliEnDubCore)");
      if (!hasCore) {
        const expression = [
          configScript(await this.fetchCookies(), true),
          coreJs,
          adapterJs,
          "void 0;",
        ].join("\n;\n");
        await runtimeEval(this.cdp, expression);
        this.injections += 1;
        log(`injected -> ${this.url} (${this.title || "untitled"})`);
      }
    } catch (error) {
      this.lastError = String(error);
    }
  }

  async tick() {
    const now = Date.now();
    if (now - this.lastConfig > 10000) {
      await this.syncConfig(false);
    }
    await this.ensureInjected(false);
  }
}

const attached = new Map();
let lastCdpDownLog = 0;
let lastStatusWrite = 0;
let stopping = false;

function writeStatus(extra = {}) {
  const targets = Array.from(attached.values()).map((page) => ({
    id: page.id,
    url: page.url,
    title: page.title,
    injections: page.injections,
    lastError: page.lastError,
  }));
  try {
    fs.writeFileSync(
      STATUS_FILE,
      JSON.stringify({
        pid: process.pid,
        updatedAt: new Date().toISOString(),
        debugPort: PORT,
        apiBase: API_BASE,
        cdpConnected: attached.size > 0,
        attached: targets,
        ...extra,
      }, null, 2),
      "utf8"
    );
  } catch {
    /* status file is diagnostic only */
  }
}

async function attachTarget(target) {
  if (!target.webSocketDebuggerUrl) return null;
  let cdp;
  try {
    cdp = new CdpClient(target.webSocketDebuggerUrl);
    await cdp.open();
    const page = new AttachedPage(target, cdp);
    await page.init();
    cdp.on("Inspector.detached", () => {
      log(`detached -> ${page.url}`);
      attached.delete(target.id);
      cdp.close();
    });
    attached.set(target.id, page);
    log(`attached -> ${target.url || target.title || target.id}`);
    return page;
  } catch (error) {
    log(`attach failed ${target.url || target.id}: ${error}`);
    cdp?.close();
    return null;
  }
}

async function scan() {
  let targets;
  try {
    targets = await listTargets();
  } catch (error) {
    if (Date.now() - lastCdpDownLog > 30000) {
      lastCdpDownLog = Date.now();
      log(`waiting for Bilibili CDP on 127.0.0.1:${PORT}: ${error.message}`);
      writeStatus({ error: error.message });
    }
    for (const page of attached.values()) page.cdp.close();
    attached.clear();
    return;
  }
  const pages = targets.filter((target) =>
    target.type === "page" &&
    target.webSocketDebuggerUrl &&
    !String(target.url || "").startsWith("devtools://")
  );
  const liveIds = new Set(pages.map((target) => target.id));
  for (const [id, page] of attached) {
    if (!liveIds.has(id) || page.cdp.closed) {
      log(`page closed -> ${page.url}`);
      attached.delete(id);
      page.cdp.close();
    }
  }
  for (const target of pages) {
    const page = attached.get(target.id);
    if (!page) {
      await attachTarget(target);
      continue;
    }
    page.url = target.url || page.url;
    page.title = target.title || page.title;
  }
  for (const [id, page] of attached) {
    try {
      await page.tick();
    } catch (error) {
      page.lastError = String(error);
      if (page.cdp.closed) {
        attached.delete(id);
        log(`connection lost -> ${page.url}`);
      }
    }
  }
  if (Date.now() - lastStatusWrite > 4000) {
    lastStatusWrite = Date.now();
    writeStatus();
  }
}

async function main() {
  log(`bridge starting (debug port ${PORT}, backend ${API_BASE})`);
  writeStatus({ cdpConnected: false, starting: true });
  while (!stopping) {
    const started = Date.now();
    try {
      await scan();
    } catch (error) {
      log("scan error", String(error));
    }
    const elapsed = Date.now() - started;
    if (!stopping) await sleep(Math.max(400, 1300 - elapsed));
  }
}

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    stopping = true;
    for (const page of attached.values()) page.cdp.close();
    attached.clear();
    process.exit(0);
  });
}

main().catch((error) => {
  log("fatal", error);
  writeStatus({ error: String(error) });
  process.exit(1);
});
