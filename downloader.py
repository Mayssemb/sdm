"""
downloader.py — Core download engine for SDM
Handles: HTTP Range requests, multi-threading, pause/resume, retry, progress
"""

import os
import time
import threading
import requests
from enum import Enum
from typing import Callable, Optional


class DownloadState(Enum):
    QUEUED  = "queued"
    ACTIVE  = "active"
    PAUSED  = "paused"
    DONE    = "done"
    ERROR   = "error"


class DownloadTask:
    """
    Represents a single download, split into N segments downloaded concurrently.

    Architecture:
      DownloadTask
        ├── SegmentWorker-0  (thread)  → downloads bytes 0 to chunk_size-1
        ├── SegmentWorker-1  (thread)  → downloads bytes chunk_size to 2*chunk_size-1
        ├── ...
        └── SegmentWorker-N  (thread)  → downloads bytes (N-1)*chunk_size to end
      After all segments finish → FileAssembler merges them into the final file
    """

    CHUNK = 65536  # 64 KB read chunks

    def __init__(
        self,
        url:       str,
        save_dir:  str,
        threads:   int            = 4,
        max_retry: int            = 3,
        log_cb:    Optional[Callable] = None,
        done_cb:   Optional[Callable] = None,
    ):
        self.url       = url
        self.save_dir  = save_dir
        self.threads   = threads
        self.max_retry = max_retry
        self._log_cb   = log_cb
        self._done_cb  = done_cb

        # Derive filename from URL
        raw = url.split("?")[0].split("/")[-1]
        self.filename  = raw if raw else "download.bin"
        self.filepath  = os.path.join(save_dir, self.filename)

        # State
        self.state           = DownloadState.QUEUED
        self.total_bytes     = 0
        self.downloaded_bytes= 0
        self.progress        = 0.0
        self.speed           = 0.0   # bytes/sec
        self.eta             = None
        self.retry_count     = 0
        self.segments: list[dict] = []   # [{id, start, end, downloaded, state}]

        # Threading
        self._pause_event   = threading.Event()
        self._pause_event.set()          # not paused initially
        self._cancel_event  = threading.Event()
        self._workers: list[threading.Thread] = []
        self._lock          = threading.Lock()
        self._speed_samples = []
        self._last_tick     = time.time()
        self._last_bytes    = 0

    # ── Public controls ───────────────────────────────────────────────────────
    def start(self):
        if self.state in (DownloadState.ACTIVE, DownloadState.DONE):
            return
        self._cancel_event.clear()
        self._pause_event.set()
        self.state = DownloadState.ACTIVE
        t = threading.Thread(target=self._run, daemon=True)
        t.start()

    def pause(self):
        if self.state != DownloadState.ACTIVE:
            return
        self.state = DownloadState.PAUSED
        self._pause_event.clear()
        for s in self.segments:
            if s["state"] == "active":
                s["state"] = "paused"
        self._log("Paused")

    def resume(self):
        if self.state != DownloadState.PAUSED:
            return
        self.state = DownloadState.ACTIVE
        for s in self.segments:
            if s["state"] == "paused":
                s["state"] = "active"
        self._pause_event.set()
        self._log("Resumed", "ok")

    def cancel(self):
        self._cancel_event.set()
        self._pause_event.set()   # unblock if paused
        self.state = DownloadState.ERROR
        for s in self.segments:
            s["state"] = "error"
        self._log("Cancelled", "err")
        self._cleanup_temp()

    def retry(self):
        if self.retry_count >= self.max_retry:
            self._log(f"Max retries ({self.max_retry}) reached", "err")
            return
        self.retry_count += 1
        self._cancel_event.clear()
        self._pause_event.set()
        self.downloaded_bytes = 0
        self.progress         = 0.0
        for s in self.segments:
            s["downloaded"] = 0
            s["state"]      = "active"
        self.state = DownloadState.ACTIVE
        self._log(f"Retrying ({self.retry_count}/{self.max_retry})", "info")
        t = threading.Thread(target=self._run, daemon=True)
        t.start()

    # ── Internal download logic ───────────────────────────────────────────────
    def _run(self):
        try:
            self._log(f"Connecting → {self.url}", "info")
            # HEAD request to get file size and check Range support
            head = requests.head(self.url, allow_redirects=True, timeout=10)
            head.raise_for_status()

            self.total_bytes = int(head.headers.get("Content-Length", 0))
            accepts_ranges   = head.headers.get("Accept-Ranges", "none") != "none"

            if self.total_bytes == 0 or not accepts_ranges:
                # Fallback: single-thread download
                self._log("Server doesn't support Range — single-thread fallback", "info")
                self._single_thread_download()
                return

            self._log(
                f"Size: {_fmt_size(self.total_bytes)} | "
                f"{self.threads} threads | Range: supported", "info"
            )
            self._setup_segments()
            self._launch_workers()
            self._wait_for_workers()

            if self._cancel_event.is_set():
                return

            # All segments done → assemble
            if all(s["state"] == "done" for s in self.segments):
                self._assemble()
                self.state            = DownloadState.DONE
                self.progress         = 1.0
                self.downloaded_bytes = self.total_bytes
                self.speed            = 0
                self.eta              = 0
                self._log(f"Done → {self.filepath}", "ok")
                if self._done_cb:
                    self._done_cb(self)
            else:
                self.state = DownloadState.ERROR
                self._log("Download incomplete — some segments failed", "err")
                if self._done_cb:
                    self._done_cb(self)

        except requests.exceptions.ConnectionError:
            self._fail("Connection error")
        except requests.exceptions.Timeout:
            self._fail("Request timed out")
        except requests.exceptions.HTTPError as e:
            self._fail(f"HTTP error: {e}")
        except Exception as e:
            self._fail(f"Unexpected error: {e}")

    def _setup_segments(self):
        """Divide the file into N equal byte ranges."""
        n          = self.threads
        seg_size   = self.total_bytes // n
        self.segments = []
        for i in range(n):
            start = i * seg_size
            end   = (start + seg_size - 1) if i < n-1 else self.total_bytes - 1
            self.segments.append({
                "id":         i,
                "start":      start,
                "end":        end,
                "downloaded": 0,
                "state":      "active",
            })

    def _launch_workers(self):
        """Start one thread per segment."""
        self._workers = []
        for seg in self.segments:
            t = threading.Thread(
                target=self._segment_worker,
                args=(seg,),
                daemon=True,
            )
            self._workers.append(t)
            t.start()

    def _wait_for_workers(self):
        for t in self._workers:
            t.join()

    def _segment_worker(self, seg: dict):
        """
        Downloads a single byte range using HTTP Range requests.
        Supports pause (threading.Event) and cancel.
        Retries on transient errors up to max_retry.
        """
        attempt  = 0
        tmp_path = self._tmp_path(seg["id"])

        while attempt <= self.max_retry:
            if self._cancel_event.is_set():
                return
            try:
                start = seg["start"] + seg["downloaded"]
                end   = seg["end"]
                headers = {"Range": f"bytes={start}-{end}"}

                resp = requests.get(
                    self.url, headers=headers,
                    stream=True, timeout=30
                )
                resp.raise_for_status()

                mode = "ab" if seg["downloaded"] > 0 else "wb"
                with open(tmp_path, mode) as f:
                    for chunk in resp.iter_content(chunk_size=self.CHUNK):
                        # Pause check
                        self._pause_event.wait()
                        if self._cancel_event.is_set():
                            return

                        if chunk:
                            f.write(chunk)
                            n = len(chunk)
                            seg["downloaded"] += n
                            with self._lock:
                                self.downloaded_bytes += n
                            self._update_progress_speed()

                seg["state"] = "done"
                return  # success

            except Exception as e:
                attempt += 1
                self._log(
                    f"Segment {seg['id']} error (attempt {attempt}): {e}", "err"
                )
                if attempt > self.max_retry:
                    seg["state"] = "error"
                    with self._lock:
                        self.retry_count += 1
                    return
                time.sleep(2 ** attempt)  # exponential back-off

    def _update_progress_speed(self):
        """Recalculate progress %, speed, and ETA."""
        now   = time.time()
        delta = now - self._last_tick
        if delta >= 0.5:
            byte_delta      = self.downloaded_bytes - self._last_bytes
            self.speed      = byte_delta / delta
            self._last_tick  = now
            self._last_bytes = self.downloaded_bytes
            if self.total_bytes > 0:
                self.progress = self.downloaded_bytes / self.total_bytes
            remaining = self.total_bytes - self.downloaded_bytes
            self.eta  = remaining / self.speed if self.speed > 0 else None

    def _single_thread_download(self):
        """Fallback for servers that don't support Range requests."""
        self.segments = [{"id": 0, "start": 0, "end": 0,
                          "downloaded": 0, "state": "active"}]
        try:
            resp = requests.get(self.url, stream=True, timeout=30)
            resp.raise_for_status()
            self.total_bytes = int(resp.headers.get("Content-Length", 0))
            tmp = self._tmp_path(0)
            with open(tmp, "wb") as f:
                for chunk in resp.iter_content(chunk_size=self.CHUNK):
                    self._pause_event.wait()
                    if self._cancel_event.is_set():
                        return
                    if chunk:
                        f.write(chunk)
                        n = len(chunk)
                        self.downloaded_bytes += n
                        self.segments[0]["downloaded"] += n
                        self._update_progress_speed()
            self.segments[0]["state"] = "done"
            self._assemble()
            self.state            = DownloadState.DONE
            self.progress         = 1.0
            self.speed            = 0
            self.eta              = 0
            self._log(f"Done → {self.filepath}", "ok")
            if self._done_cb:
                self._done_cb(self)
        except Exception as e:
            self._fail(str(e))

    # ── File assembly ─────────────────────────────────────────────────────────
    def _assemble(self):
        """
        Merge all temporary segment files into the final output file.
        Segments are written in order (0 → N-1).
        """
        self._log("Assembling segments…", "info")
        with open(self.filepath, "wb") as out:
            for seg in sorted(self.segments, key=lambda s: s["id"]):
                tmp = self._tmp_path(seg["id"])
                if not os.path.exists(tmp):
                    raise FileNotFoundError(f"Missing segment file: {tmp}")
                with open(tmp, "rb") as inp:
                    while True:
                        buf = inp.read(1 << 20)  # 1 MB at a time
                        if not buf:
                            break
                        out.write(buf)
                os.remove(tmp)
        self._log(f"Assembled: {self.filename} ({_fmt_size(self.total_bytes)})", "ok")

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _tmp_path(self, seg_id: int) -> str:
        return os.path.join(self.save_dir, f".sdm_{self.filename}.part{seg_id}")

    def _cleanup_temp(self):
        for seg in self.segments:
            tmp = self._tmp_path(seg["id"])
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass

    def _fail(self, reason: str):
        if not self._cancel_event.is_set():
            self.state = DownloadState.ERROR
            self._log(f"Failed: {reason}", "err")
            self._cleanup_temp()
            if self._done_cb:
                self._done_cb(self)

    def _log(self, msg: str, level: str = ""):
        if self._log_cb:
            self._log_cb(f"[{self.filename[:30]}] {msg}", level)


def _fmt_size(b):
    if not b:     return "? B"
    if b < 1024:  return f"{b} B"
    if b < 1<<20: return f"{b/1024:.1f} KB"
    if b < 1<<30: return f"{b/(1<<20):.1f} MB"
    return f"{b/(1<<30):.2f} GB"
