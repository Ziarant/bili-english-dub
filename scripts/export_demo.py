#!/usr/bin/env python3
"""Mux a completed job's English audio with the original Bilibili video stream.

This is an optional shareable preview. Live playback of the desktop client does
not need the video stream — it keeps playing the native picture and only swaps
the audio.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import bili, config  # noqa: E402


def run(cmd: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=0x08000000 if sys.platform == "win32" else 0,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd[:5])}\n{(proc.stderr or '')[-900:]}")
    return proc


def curl_download(urls: list[str], dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    curl = "curl.exe" if sys.platform == "win32" else "curl"
    last = ""
    for url in urls:
        cmd = [
            curl, "-sS", "-L", "--connect-timeout", "15", "--max-time", "600",
            "--speed-limit", "30000", "--speed-time", "60", "--retry", "5",
            "--retry-all-errors", "--retry-delay", "2", "-A", bili.USER_AGENT,
            "-e", bili.REFERER, "-C", "-", "-o", str(dest), url,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode == 0 and dest.exists() and dest.stat().st_size > 100000:
            return dest
        last = (proc.stderr or "")[-300:]
    raise RuntimeError(f"video download failed: {last}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("job_id")
    ap.add_argument("--out", default=str(ROOT / "samples" / "demo-45s-en.mp4"))
    ap.add_argument("--max-quality", type=int, default=64, help="cap: 16=360p, 32=480p, 64=720p")
    args = ap.parse_args()
    job_dir = config.JOBS_DIR / args.job_id
    job = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    result = job["result"]
    meta = job["meta"]
    bvid, cid = meta["bvid"], meta["cid"]
    clip_start = float(result["clipStart"])
    duration = float(result["duration"])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    work = config.RUNTIME_DIR / "exports" / args.job_id
    work.mkdir(parents=True, exist_ok=True)

    play = bili._curl_json(
        "https://api.bilibili.com/x/player/playurl?"
        f"bvid={bvid}&cid={cid}&qn=64&fnval=4048&fnver=0&fourk=1"
    )
    dash = (play.get("data") or {}).get("dash") or {}
    allowed = {16, 32, 64, 80, 112, 116, 120}
    candidates = [
        v for v in dash.get("video") or []
        if int(v.get("id") or 0) <= args.max_quality and int(v.get("id") or 0) in allowed
    ]
    if not candidates:
        candidates = [v for v in dash.get("video") or [] if int(v.get("id") or 0) <= args.max_quality]
    if not candidates:
        raise RuntimeError("no suitable DASH video stream returned")
    # Prefer H.264 for the widest player compatibility, then highest resolution.
    avc = [v for v in candidates if int(v.get("codecid") or 0) == 7]
    chosen = max(avc or candidates, key=lambda v: (int(v.get("height") or 0), int(v.get("bandwidth") or 0)))
    urls = [chosen.get("baseUrl") or chosen.get("base_url"), *(chosen.get("backupUrl") or chosen.get("backup_url") or [])]
    urls = [url for url in urls if url]
    print(
        f"video stream: quality={chosen.get('id')} codec={chosen.get('codecs')} "
        f"{chosen.get('width')}x{chosen.get('height')} bandwidth={chosen.get('bandwidth')}"
    )
    video_m4s = work / "video.m4s"
    curl_download(urls, video_m4s)
    print(f"downloaded video stream: {video_m4s.stat().st_size / 1024 / 1024:.1f} MB")

    audio = job_dir / "dub.m4a"
    ffmpeg = config.FFMPEG
    base = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{clip_start:.3f}", "-t", f"{duration:.3f}", "-i", str(video_m4s),
        "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
    ]
    try:
        run([*base, "-c:v", "copy", "-c:a", "copy", "-movflags", "+faststart", "-shortest", str(out)], timeout=300)
        mode = "video-copy"
    except Exception as exc:  # noqa: BLE001
        print("stream copy failed, re-encoding video:", str(exc)[:200])
        run(
            [
                *base, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
                "-movflags", "+faststart", "-shortest", str(out),
            ],
            timeout=600,
        )
        mode = "video-reencode"
    size_mb = out.stat().st_size / 1024 / 1024
    print(f"wrote {out} ({size_mb:.1f} MB, {mode})")


if __name__ == "__main__":
    main()
