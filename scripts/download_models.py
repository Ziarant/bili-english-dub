#!/usr/bin/env python3
"""Fetch the model weights used by Bili English Dub into ./models.

Tested source: ModelScope (the same repos used for the local verification).
The Hugging Face source is offered as an alternative; availability depends on
your network. Each file is verified against the recorded size when known.

Usage:
    python scripts/download_models.py
    python scripts/download_models.py --set turbo --set whisper
    python scripts/download_models.py --check
"""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import sys
import threading
import time
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parent.parent
CHUNK = 4 * 1024 * 1024
MB = 1024 * 1024

# Sizes come from the verified local ModelScope download (December 2026).
# If the remote file changed, we print a warning and verify the remote size.
MODELS = {
    "turbo": {
        "dir": "chatterbox-turbo",
        "repo": "ResembleAI/chatterbox-turbo",
        "files": {
            "added_tokens.json": 418,
            "conds.pt": 169454,
            "merges.txt": 456318,
            "s3gen_meanflow.safetensors": 1064875036,
            "special_tokens_map.json": 470,
            "t3_turbo_v1.safetensors": 1915480052,
            "t3_turbo_v1.yaml": 8457,
            "tokenizer_config.json": 3878,
            "ve.safetensors": 5695784,
            "vocab.json": 999186,
        },
    },
    "multilingual": {
        "dir": "chatterbox",
        "repo": "ResembleAI/chatterbox",
        "files": {
            "Cangjie5_TC.json": 1920163,
            "conds.pt": 107374,
            "grapheme_mtl_merged_expanded_v1.json": 69989,
            "s3gen.pt": 1057165844,
            "t3_mtl23ls_v2.safetensors": 2143989752,
            "ve.pt": 5698626,
        },
    },
    "whisper": {
        "dir": "faster-whisper-turbo",
        "repo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        "files": {
            "config.json": 2263,
            "model.bin": 1617884929,
            "preprocessor_config.json": 340,
            "tokenizer.json": 2710337,
            "vocabulary.json": 1068114,
        },
    },
    "demucs": {
        "dir": "demucs",
        "repo": "",
        "files": {"955717e8-8726e21a.th": 84141911},
        "file_urls": {
            "955717e8-8726e21a.th": "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/955717e8-8726e21a.th"
        },
    },
    "diarization": {
        "dir": "polyvoice",
        "repo": "",
        "files": {
            "powerset_int8.onnx": 1649256,
            "resnet34_int8.onnx": 6765058,
        },
        "file_urls": {
            "powerset_int8.onnx": "https://github.com/ekhodzitsky/polyvoice/releases/download/models-int8-v2/powerset_int8.onnx",
            "resnet34_int8.onnx": "https://github.com/ekhodzitsky/polyvoice/releases/download/models-int8-v2/resnet34_int8.onnx",
        },
    },
}
SET_ALIASES = {
    "all": ["turbo", "multilingual", "whisper", "demucs", "diarization"],
    "turbo": ["turbo"],
    "multilingual": ["multilingual"],
    "chatterbox": ["multilingual"],
    "whisper": ["whisper"],
    "demucs": ["demucs"],
    "diarization": ["diarization"],
}
SOURCE_TEMPLATES = {
    "modelscope": "https://www.modelscope.cn/models/{repo}/resolve/master/{file}",
    "huggingface": "https://huggingface.co/{repo}/resolve/main/{file}",
}


def human(size: int) -> str:
    if size >= 1024**3:
        return f"{size / 1024**3:.2f} GB"
    return f"{size / MB:.1f} MB"


def download_file(
    url: str,
    dest: Path,
    expected: int,
    workers: int,
    force: bool = False,
) -> None:
    """Download one file, using parallel Range chunks for large files."""
    if dest.exists() and not force:
        size = dest.stat().st_size
        if not expected or size == expected:
            print(f"  skip  {dest.name} ({human(size)}, already present)", flush=True)
            return
        print(f"  retry {dest.name}: local {human(size)} != expected {human(expected)}", flush=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    if part.exists():
        part.unlink()

    session = requests.Session()
    try:
        probe = session.get(url, headers={"Range": "bytes=0-0"}, timeout=40, stream=True)
        probe.raise_for_status()
        content_range = probe.headers.get("Content-Range", "")
        total = 0
        # ModelScope answers a bytes=0-0 probe with 200 but still includes
        # Content-Range: bytes 0-0/<total>. Trust that header regardless of
        # status; larger ranges are verified as 206 inside fetch().
        if "/" in content_range:
            total = int(content_range.rsplit("/", 1)[1])
        elif probe.headers.get("Content-Length"):
            total = int(probe.headers["Content-Length"])
        probe.close()
        if total <= 0:
            raise RuntimeError("server did not report a file size")
        if expected and total != expected:
            print(
                f"  warning: remote size {human(total)} differs from manifest "
                f"{human(expected)}; verifying against the remote size",
                flush=True,
            )
        # Parallelize only large files with a Content-Range-capable server.
        supports_ranges = total > 8 * MB and "/" in content_range
    except Exception as exc:  # noqa: BLE001
        # Fall back to a single streaming GET below.
        print(f"  probe failed ({exc}); trying a single GET", flush=True)
        supports_ranges = False
        total = 0

    started = time.time()
    if not supports_ranges:
        get_url = url
        last_error: Exception | None = None
        for attempt in range(5):
            try:
                with session.get(
                    get_url, stream=True, timeout=(20, 120), allow_redirects=True
                ) as response:
                    response.raise_for_status()
                    expected_remote = int(response.headers.get("Content-Length", "0") or 0)
                    done = 0
                    last_pct = -1
                    with open(part, "wb") as handle:
                        for piece in response.iter_content(512 * 1024):
                            if piece:
                                handle.write(piece)
                                done += len(piece)
                                if expected_remote:
                                    pct = int(done * 100 / expected_remote)
                                    if pct >= last_pct + 10:
                                        last_pct = pct
                                        print(
                                            f"  {dest.name}: {pct}% "
                                            f"({human(done)}/{human(expected_remote)})",
                                            flush=True,
                                        )
                actual = part.stat().st_size
                if expected and actual != expected:
                    raise RuntimeError(
                        f"size mismatch: got {actual}, manifest expects {expected}"
                    )
                os.replace(part, dest)
                print(
                    f"  done  {dest.name} ({human(actual)}) in "
                    f"{time.time() - started:.1f}s",
                    flush=True,
                )
                return
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if part.exists():
                    part.unlink()
                if attempt < 4:
                    time.sleep(1 + attempt * 2)
        raise RuntimeError(f"failed to download {url}: {last_error}")

    ranges = [(start, min(start + CHUNK - 1, total - 1)) for start in range(0, total, CHUNK)]
    with open(part, "wb") as handle:
        handle.truncate(total)
    lock = threading.Lock()
    progress = {"bytes": 0, "chunks": 0, "last_pct": -1}
    print(
        f"  get   {dest.name} ({human(total)}, {len(ranges)} ranges, {workers} workers)",
        flush=True,
    )

    def fetch(start_end: tuple[int, int]) -> None:
        start, end = start_end
        last_error: Exception | None = None
        for attempt in range(7):
            try:
                response = session.get(
                    url,
                    headers={"Range": f"bytes={start}-{end}"},
                    stream=True,
                    timeout=(20, 120),
                )
                response.raise_for_status()
                if response.status_code != 206:
                    raise RuntimeError(f"HTTP {response.status_code}, expected 206")
                buffer = bytearray()
                for piece in response.iter_content(256 * 1024):
                    if piece:
                        buffer.extend(piece)
                if len(buffer) != end - start + 1:
                    raise RuntimeError(
                        f"short range: {len(buffer)} != {end - start + 1}"
                    )
                with lock:
                    with open(part, "r+b") as handle:
                        handle.seek(start)
                        handle.write(buffer)
                    progress["bytes"] += len(buffer)
                    progress["chunks"] += 1
                    pct = int(progress["bytes"] * 100 / total)
                    if pct >= progress["last_pct"] + 10:
                        progress["last_pct"] = pct
                        elapsed = max(0.01, time.time() - started)
                        speed = progress["bytes"] / elapsed / MB
                        print(
                            f"  {dest.name}: {pct}% "
                            f"({human(progress['bytes'])}/{human(total)}, {speed:.2f} MB/s)",
                            flush=True,
                        )
                return
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < 6:
                    time.sleep(1 + attempt)
        raise RuntimeError(f"range {start}-{end} failed: {last_error}")

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(fetch, pair) for pair in ranges]
            for future in concurrent.futures.as_completed(futures):
                future.result()
        actual = part.stat().st_size
        if actual != total:
            raise RuntimeError(f"final size mismatch: {actual} != {total}")
        os.replace(part, dest)
        print(
            f"  done  {dest.name} ({human(actual)}) in {time.time() - started:.1f}s",
            flush=True,
        )
    except Exception:
        if part.exists():
            part.unlink()
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--set",
        action="append",
        choices=sorted(SET_ALIASES),
        default=[],
        help="Which model set to download (repeatable; default: all). "
        "Aliases: turbo, multilingual/chatterbox, whisper, all.",
    )
    parser.add_argument(
        "--source",
        choices=sorted(SOURCE_TEMPLATES),
        default="modelscope",
        help="Download source (default: modelscope, which was used for verification).",
    )
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=ROOT / "models",
        help="Destination models directory (default: <repo>/models).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Parallel Range workers per large file (default: 4).",
    )
    parser.add_argument("--force", action="store_true", help="Re-download existing files.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Only check whether files exist with the expected sizes; do not download.",
    )
    args = parser.parse_args()
    selected: list[str] = []
    for name in args.set or ["all"]:
        for item in SET_ALIASES[name]:
            if item not in selected:
                selected.append(item)

    total_missing = 0
    for key in selected:
        spec = MODELS[key]
        target = args.models_dir / spec["dir"]
        print(f"[{key}] {spec['repo']} -> {target}", flush=True)
        for filename, expected in spec["files"].items():
            dest = target / filename
            if args.check:
                if not dest.exists():
                    print(f"  MISSING {dest}")
                    total_missing += 1
                else:
                    actual = dest.stat().st_size
                    if actual != expected:
                        print(
                            f"  SIZE_MISMATCH {dest} ({actual} != {expected})"
                        )
                        total_missing += 1
                    else:
                        print(f"  ok      {dest.name} ({human(actual)})")
                continue
            url = spec.get("file_urls", {}).get(filename) or SOURCE_TEMPLATES[args.source].format(
                repo=spec["repo"], file=filename
            )
            try:
                download_file(url, dest, expected, max(1, args.workers), args.force)
            except KeyboardInterrupt:
                print("Interrupted; completed files are kept, re-run to continue.")
                return 130
            except Exception as exc:  # noqa: BLE001
                print(f"  FAILED  {filename}: {exc}")
                print(
                    "  Hint: check your network/proxy, or download the entire repo "
                    f"from ModelScope/Hugging Face into {target}"
                )
                return 1
    if args.check:
        if total_missing:
            print(f"Model check failed: {total_missing} missing/size-mismatched file(s).")
            return 1
        print("All selected model files are present with the expected sizes.")
    else:
        print("Model download complete. Next: python skills/bili-english-dub/scripts/check_env.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
