"""Record the agent-serve /demo UI to docs/demo.gif.

Drives the local demo app: three multi-turn routing turns (prefix-cache
stickiness), a 100-turn hotspot burst (bounded-load spillover), and an MCP
2026-07-28 tool call with MRTR approval. The page's own result panels are
printed so the run is auditable, then the Playwright video is converted to a
palette GIF with ffmpeg.

Requirements (dev tools, not package dependencies):
    pip install playwright && playwright install chromium
    ffmpeg on PATH

Usage:
    python examples/demo_app.py            # in another shell
    python scripts/record_demo.py --url http://127.0.0.1:8080/demo --out docs/demo.gif
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

MAX_GIF_BYTES = 5 * 1024 * 1024


def record(url: str, seconds: float, video_dir: Path) -> Path:
    """Drive the demo page and return the recorded .webm path."""
    started = time.monotonic()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            record_video_dir=str(video_dir),
            record_video_size={"width": 1280, "height": 800},
        )
        page = context.new_page()
        page.goto(url, wait_until="networkidle")
        page.wait_for_timeout(1200)

        for turn in range(1, 4):
            page.click("#turn-btn")
            page.wait_for_timeout(1300)
            print(f"turn {turn}: {page.text_content('#turn-status')}")

        page.click("#hotspot-btn")
        page.wait_for_timeout(2500)
        hotspot = json.loads(page.text_content("#hotspot-out") or "{}")
        print("hotspot:", {k: hotspot[k] for k in list(hotspot)[:6]})

        page.click("#mcp-btn")
        page.wait_for_timeout(1500)
        page.click("#mcp-retry-btn")
        page.wait_for_timeout(1500)
        print("mcp:", (page.text_content("#mcp-out") or "")[:300].replace("\n", " "))

        remaining = seconds - (time.monotonic() - started)
        if remaining > 0:
            page.wait_for_timeout(int(remaining * 1000))

        video = page.video
        if video is None:
            raise RuntimeError("no video was recorded")
        context.close()
        browser.close()
        return Path(video.path())


def to_gif(webm: Path, out: Path, width: int, fps: int) -> int:
    """Convert *webm* to a palette GIF; return the output size in bytes."""
    out.parent.mkdir(parents=True, exist_ok=True)
    filters = (
        f"fps={fps},scale={width}:-1:flags=lanczos,split[s0][s1];"
        "[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(webm), "-vf", filters, "-loop", "0", str(out)],
        check=True,
        capture_output=True,
    )
    return out.stat().st_size


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080/demo")
    parser.add_argument("--out", type=Path, default=Path("docs/demo.gif"))
    parser.add_argument("--seconds", type=float, default=20.0)
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--fps", type=int, default=8)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        webm = record(args.url, args.seconds, Path(tmp))
        size = to_gif(webm, args.out, args.width, args.fps)

    print(f"wrote {args.out} ({size / 1024 / 1024:.2f} MiB)")
    if size >= MAX_GIF_BYTES:
        print("GIF exceeds 5 MiB; re-run with a smaller --width or --fps")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
