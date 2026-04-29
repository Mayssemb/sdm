#!/usr/bin/env python3
"""
sdm_cli.py — Command-line interface for SDM
Usage:
  python sdm_cli.py <url> [options]

Examples:
  python sdm_cli.py https://example.com/file.zip
  python sdm_cli.py https://example.com/file.zip -t 8 -r 5 -o ~/Downloads
"""

import argparse
import sys
import time
import threading
from downloader import DownloadTask, DownloadState

BAR_WIDTH = 40

def fmt_size(b):
    if not b:     return "? B"
    if b < 1024:  return f"{b} B"
    if b < 1<<20: return f"{b/1024:.1f} KB"
    if b < 1<<30: return f"{b/(1<<20):.1f} MB"
    return f"{b/(1<<30):.2f} GB"

def fmt_speed(bps):
    if bps < 1024:   return f"{bps:.0f} B/s"
    if bps < 1<<20:  return f"{bps/1024:.1f} KB/s"
    return f"{bps/(1<<20):.1f} MB/s"

def fmt_eta(sec):
    if not sec or sec <= 0: return "--"
    if sec < 60:   return f"{int(sec)}s"
    if sec < 3600: return f"{int(sec//60)}m{int(sec%60)}s"
    return f"{int(sec//3600)}h{int((sec%3600)//60)}m"

def render_bar(pct: float) -> str:
    filled = int(BAR_WIDTH * pct)
    bar    = "█" * filled + "░" * (BAR_WIDTH - filled)
    return f"[{bar}] {pct*100:5.1f}%"

def log(msg, level=""):
    prefix = {"err": "✗", "ok": "✓", "info": "→"}.get(level, " ")
    print(f"  {prefix} {msg}", flush=True)

def main():
    parser = argparse.ArgumentParser(
        description="SDM — Simple Download Manager (CLI)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("url",              help="File URL to download")
    parser.add_argument("-t", "--threads",  type=int, default=4,
                        help="Number of parallel threads (default: 4)")
    parser.add_argument("-r", "--retries",  type=int, default=3,
                        help="Max retries per segment (default: 3)")
    parser.add_argument("-o", "--output",   default=".",
                        help="Save directory (default: current dir)")
    args = parser.parse_args()

    done_event = threading.Event()

    def on_done(task):
        done_event.set()

    task = DownloadTask(
        url       = args.url,
        save_dir  = args.output,
        threads   = args.threads,
        max_retry = args.retries,
        log_cb    = log,
        done_cb   = on_done,
    )

    print(f"\n  SDM — Simple Download Manager")
    print(f"  {'─'*50}")
    print(f"  URL     : {args.url}")
    print(f"  Threads : {args.threads}")
    print(f"  Retries : {args.retries}")
    print(f"  Output  : {args.output}")
    print(f"  {'─'*50}\n")

    task.start()

    try:
        while not done_event.is_set():
            pct   = task.progress
            speed = task.speed
            eta   = task.eta
            bar   = render_bar(pct)
            line  = (f"\r  {bar}  "
                     f"{fmt_size(task.downloaded_bytes):>10} / {fmt_size(task.total_bytes):<10}  "
                     f"{fmt_speed(speed):>12}  ETA {fmt_eta(eta):<8}")
            print(line, end="", flush=True)
            time.sleep(0.25)
    except KeyboardInterrupt:
        print("\n\n  Interrupted — cancelling…")
        task.cancel()
        sys.exit(1)

    print()
    if task.state == DownloadState.DONE:
        print(f"\n  ✓ Download complete: {task.filepath}\n")
    else:
        print(f"\n  ✗ Download failed.\n")
        sys.exit(1)

if __name__ == "__main__":
    main()
