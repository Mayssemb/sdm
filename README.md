# SDM — Simple Download Manager

> A multi-threaded, segmented download manager built in Python.  
> Equivalent to IDM / XDM — implemented as a Distributed Systems student project.

---

## Table of Contents

1. [Features](#features)
2. [Architecture](#architecture)
3. [Thread Model](#thread-model)
4. [Quick Start](#quick-start)
5. [Usage — GUI](#usage--gui)
6. [Usage — CLI](#usage--cli)
7. [Project Structure](#project-structure)
8. [Design Decisions](#design-decisions)
9. [Performance](#performance)
10. [Challenges](#challenges)

---

## Features

| Feature | Status |
|---|---|
| Multi-threaded segmented downloads | ✅ |
| HTTP Range requests | ✅ |
| Pause / Resume | ✅ |
| Cancel | ✅ |
| Auto-retry with exponential back-off | ✅ |
| Progress bar + speed + ETA | ✅ |
| Download history (JSON) | ✅ |
| GUI (Tkinter) | ✅ |
| CLI interface | ✅ |
| Configurable threads (1–16) | ✅ |
| Configurable retries | ✅ |
| Single-thread fallback | ✅ |

---

## Architecture

SDM follows a **layered architecture**:

```
┌─────────────────────────────────────────┐
│             UI Layer                    │
│   sdm.py (Tkinter GUI)                  │
│   sdm_cli.py (Terminal)                 │
└──────────────┬──────────────────────────┘
               │ creates / controls
┌──────────────▼──────────────────────────┐
│        Download Manager Core            │
│   DownloadTask — manages one download   │
│   • state machine (QUEUED→ACTIVE→DONE)  │
│   • pause/resume/cancel/retry API       │
└──────────────┬──────────────────────────┘
               │ spawns
┌──────────────▼──────────────────────────┐
│        Thread Controller                │
│   N × SegmentWorker threads             │
│   • each owns one byte range            │
│   • HTTP Range request per thread       │
│   • shared pause_event + cancel_event   │
└──────────────┬──────────────────────────┘
               │ writes
┌──────────────▼──────────────────────────┐
│        File Assembler                   │
│   Merges .part0 … .partN → final file  │
│   Sequential, ordered, verified         │
└──────────────┬──────────────────────────┘
               │ persists
┌──────────────▼──────────────────────────┐
│        Persistence Module               │
│   download_history.json                 │
│   (name, url, size, state, timestamp)  │
└─────────────────────────────────────────┘
```

### Component Descriptions

**UI Layer (`sdm.py`, `sdm_cli.py`)**  
Provides user interaction. The GUI polls task state every 300 ms and re-renders cards. The CLI renders a live progress bar to stdout.

**DownloadTask (`downloader.py`)**  
The central state machine. Responsibilities:
- HEAD request to discover file size and Range support
- Segment calculation (divide bytes evenly across N threads)
- Launching and joining worker threads
- Coordinating pause/resume via `threading.Event`
- Triggering file assembly after all segments complete

**SegmentWorker (inline in `downloader.py`)**  
Each worker is a plain `threading.Thread` running `_segment_worker()`:
- Sends `GET` with `Range: bytes=X-Y` header
- Streams response into a `.partN` temp file
- Checks `pause_event.wait()` before each chunk (blocks when paused)
- Checks `cancel_event` to abort cleanly
- Retries with exponential back-off on failure

**FileAssembler (`_assemble` method)**  
After all workers finish:
1. Sorts segments by ID (guarantees order)
2. Reads each `.partN` file in 1 MB blocks
3. Writes sequentially into the final output file
4. Deletes temp files

**Persistence**  
Completed downloads are appended to `download_history.json`. Loaded on startup so history survives restarts.

---

## Thread Model

```
Main Thread (UI / event loop)
│
├─ DownloadTask._run()  [daemon thread per download]
│    │
│    ├─ SegmentWorker-0 [daemon thread]
│    │    └─ HTTP Range GET bytes=0-X  →  .part0
│    │
│    ├─ SegmentWorker-1 [daemon thread]
│    │    └─ HTTP Range GET bytes=X+1-Y  →  .part1
│    │
│    ├─ SegmentWorker-2 [daemon thread]
│    │    └─ HTTP Range GET bytes=Y+1-Z  →  .part2
│    │
│    └─ SegmentWorker-N [daemon thread]
│         └─ HTTP Range GET bytes=...-EOF  →  .partN
│
│    [all workers joined]
│
└─ FileAssembler  [same _run thread]
     └─ .part0 + .part1 + ... + .partN  →  filename
```

**Synchronisation primitives used:**

| Primitive | Purpose |
|---|---|
| `threading.Event` (`_pause_event`) | Blocks all workers atomically on pause; `set()` to resume |
| `threading.Event` (`_cancel_event`) | Signals all workers to stop cleanly |
| `threading.Lock` (`_lock`) | Protects `downloaded_bytes` counter shared across workers |
| `threading.Thread.join()` | Main `_run` thread waits for all workers before assembling |

---

## Quick Start

### Requirements

```bash
pip install requests
# tkinter is included in standard Python (on Linux: sudo apt install python3-tk)
```

### Install

```bash
git clone https://github.com/Mayssemb/sdm.git
cd sdm
pip install -r requirements.txt
```

---

## Usage — GUI

```bash
python sdm.py
```

1. Paste a URL into the input field
2. Set number of threads (1–16) and max retries
3. Choose a save directory
4. Click **Add** or press Enter
5. Watch live per-segment progress, speed graph, and ETA
6. Use **Pause**, **Resume**, **Cancel**, **Retry** buttons per download

---

## Usage — CLI

```bash
python sdm_cli.py <url> [options]

Options:
  -t, --threads   Number of parallel threads (default: 4)
  -r, --retries   Max retries per segment   (default: 3)
  -o, --output    Save directory            (default: current dir)
```

**Examples:**

```bash
# Basic download with 4 threads
python sdm_cli.py https://releases.ubuntu.com/22.04/ubuntu-22.04.iso

# Fast download with 8 threads, 5 retries, saved to ~/Downloads
python sdm_cli.py https://example.com/bigfile.zip -t 8 -r 5 -o ~/Downloads
```

---

## Project Structure

```
SDM/
├── sdm.py              # GUI application (Tkinter)
├── sdm_cli.py          # CLI application
├── downloader.py       # Core engine: DownloadTask + SegmentWorker
├── requirements.txt    # Python dependencies
├── README.md           # This file
├── download_history.json   # Auto-created: completed download log
└── .sdm_*.partN        # Temp segment files (auto-deleted after assembly)
```

---

## Design Decisions

### Why Python?
- `requests` provides simple HTTP with streaming and Range support
- `threading` maps naturally to the segment-worker model
- `tkinter` ships with Python — no extra GUI dependency

### Why `threading` over `asyncio`?
The download bottleneck is I/O (network + disk), not CPU.  
`threading` is simpler to reason about for a segment model where each thread owns a file handle and a byte range.  
`asyncio` would require careful async file I/O and offers similar real-world performance for this use case.

### Segment size calculation
```python
seg_size = total_bytes // n_threads
# Last segment absorbs remainder:
end = total_bytes - 1  (for last segment)
```
Segments are equal-sized. The last segment takes any remainder bytes.

### Pause/Resume implementation
A single `threading.Event` (`_pause_event`) is shared across all worker threads.  
`pause_event.wait()` is called before writing each chunk — this blocks workers atomically without polling.  
`pause_event.set()` resumes all workers simultaneously.

### Retry strategy
- Per-segment retry with exponential back-off: `sleep(2 ** attempt)`
- If a segment exhausts retries, it marks itself `error` and the overall download fails
- User can manually retry the whole download from the last saved position

### Fallback mode
If the server returns no `Content-Length` or `Accept-Ranges: none`, SDM falls back to a single-thread streaming download automatically.

---

## Performance

| Mode | 100 MB file (typical) |
|---|---|
| Single thread (1 segment) | ~baseline |
| 4 threads | ~2–3× faster |
| 8 threads | ~3–5× faster |

Real speedup depends on: server-side per-connection throttling, RTT, and local disk speed.  
On servers without rate limiting, 8 threads typically saturates a home connection.

---

## Challenges

1. **Thread safety on `downloaded_bytes`** — multiple workers write concurrently; solved with `threading.Lock`.
2. **Pause atomicity** — needed all threads to pause together; `threading.Event.wait()` blocks cleanly without busy-waiting.
3. **Assembly correctness** — temp files must be sorted by segment ID before merging; sorting by `seg["id"]` ensures correct byte order.
4. **Server compatibility** — not all servers support `Range`; the HEAD-request probe + fallback handles this gracefully.
5. **Tkinter thread safety** — Tkinter is not thread-safe; all UI updates happen in the main thread via a 300 ms polling loop (`after(300, _tick)`), never directly from worker threads.

---

## Author

Student project for **Distributed Systems** course  
Instructor: ayoub.bousselmi@medtech.tn
