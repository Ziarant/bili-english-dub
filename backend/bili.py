"""Minimal Bilibili public-API client that uses curl for resilient networking."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .media import CREATE_NO_WINDOW


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
REFERER = "https://www.bilibili.com/"
BVID_RE = re.compile(r"BV[0-9A-Za-z]{10}")


class BiliError(RuntimeError):
    pass


def extract_bvid(text: str | None) -> str | None:
    if not text:
        return None
    match = BVID_RE.search(str(text))
    return match.group(0) if match else None


def page_from_url(url: str | None) -> int:
    if not url:
        return 1
    try:
        values = parse_qs(urlparse(url).query).get("p", ["1"])
        return max(1, int(values[0]))
    except Exception:
        return 1


def cookie_header(cookies) -> str:
    if not cookies:
        return ""
    if isinstance(cookies, str):
        value = cookies
    elif isinstance(cookies, list):
        parts = []
        for item in cookies:
            if isinstance(item, dict) and item.get("name") and item.get("value") is not None:
                parts.append(f"{item['name']}={item['value']}")
        value = "; ".join(parts)
    else:
        return ""
    # Never allow newline/header injection through a page-supplied cookie value.
    return value.replace("\r", "").replace("\n", "")[:16000]


def _curl_base() -> list[str]:
    return [
        "curl.exe" if __import__("os").name == "nt" else "curl",
        "-sS",
        "-L",
        "--connect-timeout",
        "10",
        "--max-time",
        "30",
        "--retry",
        "4",
        "--retry-all-errors",
        "--retry-delay",
        "2",
        "-A",
        USER_AGENT,
        "-e",
        REFERER,
    ]


def _curl_json(url: str, cookie: str = "") -> dict:
    cmd = _curl_base()
    if cookie:
        cmd += ["-H", f"Cookie: {cookie}"]
    cmd.append(url)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=110,
            creationflags=CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise BiliError("访问 B 站 API 超时") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or b"").decode("utf-8", "replace")[-400:]
        raise BiliError(f"访问 B 站 API 失败 (curl {proc.returncode}): {detail}")
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace"))
    except Exception as exc:
        raise BiliError("B 站 API 返回了非 JSON 响应") from exc
    if data.get("code") != 0:
        raise BiliError(f"B 站 API 错误 {data.get('code')}: {data.get('message')}")
    return data


def resolve_video(
    bvid: str,
    page: int = 1,
    cookies=None,
    source_url: str | None = None,
) -> dict:
    """Resolve a public normal video to its best DASH audio stream."""
    cookie = cookie_header(cookies)
    view = _curl_json(
        "https://api.bilibili.com/x/web-interface/view?bvid=" + bvid, cookie
    )
    data = view.get("data") or {}
    if data.get("redirect_url"):
        raise BiliError("该 BV 为跳转视频，请打开实际视频页面后重试")
    pages = data.get("pages") or []
    if not pages:
        raise BiliError("B 站 API 未返回分 P 信息")
    page = max(1, min(int(page or 1), len(pages)))
    page_info = pages[page - 1]
    cid = int(page_info.get("cid") or data.get("cid") or 0)
    if not cid:
        raise BiliError("B 站 API 未返回 cid")
    title = str(data.get("title") or "").strip()
    owner = str((data.get("owner") or {}).get("name") or "")
    duration = float(page_info.get("duration") or data.get("duration") or 0)
    if len(pages) > 1:
        part = str(page_info.get("part") or "").strip()
        if part:
            title = f"{title} · P{page} {part}"

    params = (
        f"bvid={bvid}&cid={cid}&qn=64&fnval=4048&fnver=0&fourk=1"
    )
    play = _curl_json(
        "https://api.bilibili.com/x/player/playurl?" + params, cookie
    )
    play_data = play.get("data") or {}
    dash = play_data.get("dash") or {}
    audio_streams = dash.get("audio") or []
    if not audio_streams:
        raise BiliError(
            "未找到可用的 DASH 音频流；暂不支持番剧、直播或特殊互动视频。"
        )
    best = max(audio_streams, key=lambda item: int(item.get("bandwidth") or 0))
    urls = []
    for key in ("baseUrl", "base_url"):
        if best.get(key):
            urls.append(best[key])
    for key in ("backupUrl", "backup_url"):
        for value in best.get(key) or []:
            if value not in urls:
                urls.append(value)
    if not urls:
        raise BiliError("B 站音频流没有可用下载地址")
    stream = {
        "id": best.get("id"),
        "bandwidth": best.get("bandwidth"),
        "codecs": best.get("codecs"),
        "mime_type": best.get("mimeType") or best.get("mime_type"),
        "urls": urls,
    }
    return {
        "bvid": bvid,
        "cid": cid,
        "page": page,
        "title": title,
        "owner": owner,
        "duration": duration,
        "cover": data.get("pic"),
        "source_url": source_url or f"https://www.bilibili.com/video/{bvid}",
        "stream": stream,
    }


def download_audio(stream: dict, dest: Path, cookies=None, log=None) -> Path:
    """Download the selected audio stream, trying its backup CDN hosts."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cookie = cookie_header(cookies)
    errors: list[str] = []
    for index, url in enumerate(stream.get("urls") or []):
        if dest.exists():
            # A previous attempt may have left partial bytes; resume from them.
            pass
        cmd = [
            *(("curl.exe",) if __import__("os").name == "nt" else ("curl",)),
            "-sS",
            "-L",
            "--connect-timeout",
            "15",
            "--max-time",
            "900",
            "--speed-limit",
            "12000",
            "--speed-time",
            "45",
            "--retry",
            "2",
            "--retry-all-errors",
            "--retry-delay",
            "2",
            "-A",
            USER_AGENT,
            "-e",
            REFERER,
            "-C",
            "-",
            "-o",
            str(dest),
        ]
        if cookie:
            cmd += ["-H", f"Cookie: {cookie}"]
        cmd.append(url)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=960,
                creationflags=CREATE_NO_WINDOW,
            )
            code = proc.returncode
            stderr = (proc.stderr or b"").decode("utf-8", "replace")[-500:]
        except subprocess.TimeoutExpired:
            code, stderr = -1, "curl timeout"
        size = dest.stat().st_size if dest.exists() else 0
        if log:
            log(f"音频 CDN {index + 1}/{len(stream.get('urls') or [])}: exit={code}, bytes={size}")
        if code == 0 and size > 20000:
            return dest
        errors.append(f"CDN{index + 1} exit={code} {stderr}")
        # Curl return code 33 means the server did not accept a range resume;
        # delete only this partial output before trying a backup URL.
        if dest.exists() and size <= 20000:
            dest.unlink(missing_ok=True)
    raise BiliError("音频下载失败: " + " | ".join(errors))
