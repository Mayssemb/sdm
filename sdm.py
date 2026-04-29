"""
Simple Download Manager (SDM)
Multi-threaded segmented download manager with GUI
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import threading
import requests
import os
import time
import json
import math
from datetime import datetime
from collections import deque
from downloader import DownloadTask, DownloadState

HISTORY_FILE = "download_history.json"
SAVE_FILE    = "active_downloads.json"

# ── Colour palette ────────────────────────────────────────────────────────────
BG        = "#0a0b0f"
BG2       = "#111318"
BG3       = "#181b22"
BG4       = "#1e2230"
ACCENT    = "#00d4ff"
ACCENT2   = "#7c3aed"
SUCCESS   = "#00e676"
WARN      = "#ffab00"
DANGER    = "#ff5252"
TXT       = "#e8eaf6"
TXT2      = "#8892b0"
TXT3      = "#4a5568"
BORDER    = "#232840"

class SDMApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("SDM – Simple Download Manager")
        self.geometry("1100x720")
        self.minsize(900, 600)
        self.configure(bg=BG)

        self.tasks: list[DownloadTask] = []
        self.history: list[dict]       = []
        self.speed_history             = deque([0]*60, maxlen=60)
        self._load_history()

        self._build_ui()
        self._tick()

    # ── History persistence ───────────────────────────────────────────────────
    def _load_history(self):
        if os.path.exists(HISTORY_FILE):
            try:
                with open(HISTORY_FILE) as f:
                    self.history = json.load(f)
            except Exception:
                self.history = []

    def _save_history(self):
        try:
            with open(HISTORY_FILE, "w") as f:
                json.dump(self.history[-100:], f, indent=2)
        except Exception:
            pass

    # ── UI construction ───────────────────────────────────────────────────────
    def _build_ui(self):
        # Top bar
        topbar = tk.Frame(self, bg=BG2, height=56)
        topbar.pack(fill="x", side="top")
        topbar.pack_propagate(False)

        tk.Label(topbar, text="⬇ SDM", font=("Courier", 16, "bold"),
                 bg=BG2, fg=ACCENT).pack(side="left", padx=16, pady=12)

        self.lbl_speed  = tk.Label(topbar, text="0 KB/s", font=("Courier", 11),
                                   bg=BG2, fg=TXT2)
        self.lbl_speed.pack(side="right", padx=16)
        self.lbl_active = tk.Label(topbar, text="0 active", font=("Courier", 11),
                                   bg=BG2, fg=TXT2)
        self.lbl_active.pack(side="right", padx=8)

        # URL input row
        inp_frame = tk.Frame(self, bg=BG3, pady=10)
        inp_frame.pack(fill="x", padx=0)

        tk.Label(inp_frame, text="URL:", bg=BG3, fg=TXT2,
                 font=("Courier", 11)).pack(side="left", padx=(16,6))
        self.url_var = tk.StringVar()
        url_entry = tk.Entry(inp_frame, textvariable=self.url_var, width=60,
                             bg=BG4, fg=TXT, insertbackground=TXT,
                             relief="flat", font=("Courier", 11))
        url_entry.pack(side="left", padx=4, ipady=6)
        url_entry.bind("<Return>", lambda e: self._add_download())

        tk.Label(inp_frame, text="Threads:", bg=BG3, fg=TXT2,
                 font=("Courier", 11)).pack(side="left", padx=(12,4))
        self.threads_var = tk.IntVar(value=4)
        tk.Spinbox(inp_frame, from_=1, to=16, textvariable=self.threads_var,
                   width=4, bg=BG4, fg=TXT, relief="flat",
                   font=("Courier", 11)).pack(side="left")

        tk.Label(inp_frame, text="Retries:", bg=BG3, fg=TXT2,
                 font=("Courier", 11)).pack(side="left", padx=(12,4))
        self.retries_var = tk.IntVar(value=3)
        tk.Spinbox(inp_frame, from_=0, to=10, textvariable=self.retries_var,
                   width=4, bg=BG4, fg=TXT, relief="flat",
                   font=("Courier", 11)).pack(side="left")

        tk.Label(inp_frame, text="Save to:", bg=BG3, fg=TXT2,
                 font=("Courier", 11)).pack(side="left", padx=(12,4))
        self.savedir_var = tk.StringVar(value=os.path.expanduser("~/Downloads"))
        tk.Entry(inp_frame, textvariable=self.savedir_var, width=18,
                 bg=BG4, fg=TXT, insertbackground=TXT, relief="flat",
                 font=("Courier", 11)).pack(side="left")
        tk.Button(inp_frame, text="…", bg=BG4, fg=TXT2, relief="flat",
                  command=self._browse_dir).pack(side="left", padx=2)

        tk.Button(inp_frame, text=" + Add ", bg=ACCENT, fg="#000",
                  font=("Courier", 11, "bold"), relief="flat",
                  command=self._add_download).pack(side="left", padx=12)

        # Main pane: left (downloads) | right (stats + history)
        pane = tk.PanedWindow(self, orient="horizontal", bg=BG,
                              sashwidth=4, sashpad=0)
        pane.pack(fill="both", expand=True)

        # Left panel
        left = tk.Frame(pane, bg=BG)
        pane.add(left, minsize=600)

        # Tabs
        tab_row = tk.Frame(left, bg=BG2)
        tab_row.pack(fill="x")
        self.tab_var = tk.StringVar(value="All")
        for label in ("All", "Active", "Completed", "Errors"):
            tk.Radiobutton(tab_row, text=label, variable=self.tab_var,
                           value=label, bg=BG2, fg=TXT2,
                           selectcolor=BG3, activebackground=BG2,
                           font=("Courier", 10),
                           command=self._refresh_list).pack(side="left", padx=8, pady=6)

        # Scrollable download list
        list_frame = tk.Frame(left, bg=BG)
        list_frame.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(list_frame, bg=BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(list_frame, orient="vertical",
                                  command=self.canvas.yview)
        self.dl_frame = tk.Frame(self.canvas, bg=BG)
        self.dl_frame.bind("<Configure>",
            lambda e: self.canvas.configure(
                scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0,0), window=self.dl_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # Log pane at bottom of left
        log_frame = tk.Frame(left, bg=BG2, height=100)
        log_frame.pack(fill="x", side="bottom")
        log_frame.pack_propagate(False)
        tk.Label(log_frame, text="LOG", bg=BG2, fg=TXT3,
                 font=("Courier", 9)).pack(anchor="w", padx=8, pady=(4,0))
        self.log_text = tk.Text(log_frame, bg=BG, fg=TXT2,
                                font=("Courier", 9), relief="flat",
                                state="disabled", wrap="word")
        self.log_text.pack(fill="both", expand=True, padx=4, pady=(0,4))

        # Right panel
        right = tk.Frame(pane, bg=BG2)
        pane.add(right, minsize=240)

        # Speed canvas
        tk.Label(right, text="SPEED  (KB/s)", bg=BG2, fg=TXT3,
                 font=("Courier", 9)).pack(anchor="w", padx=10, pady=(10,2))
        self.speed_canvas = tk.Canvas(right, bg=BG3, height=90,
                                      highlightthickness=0)
        self.speed_canvas.pack(fill="x", padx=8, pady=2)

        # Stats
        tk.Label(right, text="SESSION STATS", bg=BG2, fg=TXT3,
                 font=("Courier", 9)).pack(anchor="w", padx=10, pady=(12,2))
        stats_grid = tk.Frame(right, bg=BG2)
        stats_grid.pack(fill="x", padx=8)
        self.stat_vars = {}
        for i, (key, label, color) in enumerate([
            ("active",  "Active",  ACCENT),
            ("done",    "Done",    SUCCESS),
            ("errors",  "Errors",  DANGER),
            ("retries", "Retries", WARN),
        ]):
            f = tk.Frame(stats_grid, bg=BG3, padx=8, pady=6)
            f.grid(row=i//2, column=i%2, padx=4, pady=4, sticky="ew")
            stats_grid.columnconfigure(i%2, weight=1)
            tk.Label(f, text=label, bg=BG3, fg=TXT3,
                     font=("Courier", 9)).pack(anchor="w")
            v = tk.StringVar(value="0")
            self.stat_vars[key] = v
            tk.Label(f, textvariable=v, bg=BG3, fg=color,
                     font=("Courier", 18, "bold")).pack(anchor="w")

        # History
        tk.Label(right, text="HISTORY", bg=BG2, fg=TXT3,
                 font=("Courier", 9)).pack(anchor="w", padx=10, pady=(14,2))
        self.hist_frame = tk.Frame(right, bg=BG2)
        self.hist_frame.pack(fill="both", expand=True, padx=8)

    # ── Actions ───────────────────────────────────────────────────────────────
    def _browse_dir(self):
        d = filedialog.askdirectory()
        if d:
            self.savedir_var.set(d)

    def _add_download(self):
        url = self.url_var.get().strip()
        if not url:
            self._log("Please enter a URL", "err")
            return
        if not url.startswith("http"):
            self._log("URL must start with http:// or https://", "err")
            return

        save_dir = self.savedir_var.get().strip() or os.path.expanduser("~/Downloads")
        os.makedirs(save_dir, exist_ok=True)

        task = DownloadTask(
            url       = url,
            save_dir  = save_dir,
            threads   = self.threads_var.get(),
            max_retry = self.retries_var.get(),
            log_cb    = self._log,
            done_cb   = self._on_task_done,
        )
        self.tasks.append(task)
        self.url_var.set("")
        self._log(f"Added: {task.filename}", "info")
        self._refresh_list()
        task.start()

    def _on_task_done(self, task: "DownloadTask"):
        """Called from worker thread when download completes or fails."""
        entry = {
            "name":  task.filename,
            "url":   task.url,
            "size":  task.total_bytes,
            "state": task.state.value,
            "time":  datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self.history.insert(0, entry)
        self._save_history()

    # ── Logging ───────────────────────────────────────────────────────────────
    def _log(self, msg: str, level: str = ""):
        color = {"err": DANGER, "info": ACCENT, "ok": SUCCESS}.get(level, TXT2)
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{ts}] {msg}\n", level)
        self.log_text.tag_configure(level, foreground=color)
        self.log_text.see("end")
        # Keep last 200 lines
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > 200:
            self.log_text.delete("1.0", f"{lines-200}.0")
        self.log_text.configure(state="disabled")

    # ── Tick (refresh every 300 ms) ───────────────────────────────────────────
    def _tick(self):
        try:
            self._refresh_list()
            self._update_stats()
            self._draw_speed()
            self._update_history_panel()
        finally:
            self.after(300, self._tick)

    def _update_stats(self):
        active  = sum(1 for t in self.tasks if t.state == DownloadState.ACTIVE)
        done    = sum(1 for t in self.tasks if t.state == DownloadState.DONE)
        errors  = sum(1 for t in self.tasks if t.state == DownloadState.ERROR)
        retries = sum(t.retry_count for t in self.tasks)
        total_speed = sum(t.speed for t in self.tasks
                          if t.state == DownloadState.ACTIVE)
        self.stat_vars["active"].set(str(active))
        self.stat_vars["done"].set(str(done))
        self.stat_vars["errors"].set(str(errors))
        self.stat_vars["retries"].set(str(retries))
        self.lbl_active.configure(text=f"{active} active")
        self.lbl_speed.configure(text=_fmt_speed(total_speed))
        self.speed_history.append(total_speed / 1024)  # KB/s

    def _draw_speed(self):
        c = self.speed_canvas
        w = c.winfo_width() or 240
        h = 90
        c.delete("all")
        data = list(self.speed_history)
        peak = max(data) if max(data) > 0 else 1
        pts = []
        for i, v in enumerate(data):
            x = i * (w / (len(data)-1))
            y = h - (v / peak) * (h - 10)
            pts.append((x, y))
        if len(pts) >= 2:
            flat = [coord for p in pts for coord in p]
            c.create_line(*flat, fill=ACCENT, width=1, smooth=True)
            poly = flat + [w, h, 0, h]
            c.create_polygon(poly, fill=ACCENT, outline="", stipple="gray25")
        c.create_text(4, 4, text=f"{peak:.1f} KB/s peak",
                      fill=TXT3, anchor="nw", font=("Courier", 8))

    def _update_history_panel(self):
        for w in self.hist_frame.winfo_children():
            w.destroy()
        for entry in self.history[:8]:
            row = tk.Frame(self.hist_frame, bg=BG3, pady=4)
            row.pack(fill="x", pady=2)
            color = SUCCESS if entry["state"] == "done" else DANGER
            tk.Label(row, text="●", bg=BG3, fg=color,
                     font=("Courier", 10)).pack(side="left", padx=6)
            tk.Label(row, text=entry["name"][:28], bg=BG3, fg=TXT,
                     font=("Courier", 9), anchor="w").pack(side="left")
            tk.Label(row, text=_fmt_size(entry.get("size",0)), bg=BG3,
                     fg=TXT3, font=("Courier", 9)).pack(side="right", padx=6)

    # ── Download cards ────────────────────────────────────────────────────────
    def _refresh_list(self):
        tab = self.tab_var.get()
        filtered = [t for t in self.tasks if self._matches_tab(t, tab)]

        for w in self.dl_frame.winfo_children():
            w.destroy()

        if not filtered:
            tk.Label(self.dl_frame, text="No downloads yet — paste a URL above",
                     bg=BG, fg=TXT3, font=("Courier", 11)).pack(pady=40)
            return

        for task in reversed(filtered):
            self._render_card(task)

    def _matches_tab(self, task, tab):
        if tab == "All":       return True
        if tab == "Active":    return task.state in (DownloadState.ACTIVE, DownloadState.PAUSED, DownloadState.QUEUED)
        if tab == "Completed": return task.state == DownloadState.DONE
        if tab == "Errors":    return task.state == DownloadState.ERROR
        return True

    def _render_card(self, task: "DownloadTask"):
        state_color = {
            DownloadState.ACTIVE:  ACCENT,
            DownloadState.PAUSED:  WARN,
            DownloadState.DONE:    SUCCESS,
            DownloadState.ERROR:   DANGER,
            DownloadState.QUEUED:  TXT2,
        }.get(task.state, TXT2)

        card = tk.Frame(self.dl_frame, bg=BG3,
                        highlightbackground=state_color,
                        highlightthickness=1)
        card.pack(fill="x", padx=8, pady=4)

        # Header row
        hdr = tk.Frame(card, bg=BG3)
        hdr.pack(fill="x", padx=10, pady=(8,4))
        tk.Label(hdr, text=task.filename[:60], bg=BG3, fg=TXT,
                 font=("Courier", 11, "bold"), anchor="w").pack(side="left")
        tk.Label(hdr, text=task.state.value.upper(), bg=BG3,
                 fg=state_color, font=("Courier", 9)).pack(side="right")

        # URL
        tk.Label(card, text=task.url[:80], bg=BG3, fg=TXT3,
                 font=("Courier", 8), anchor="w").pack(fill="x", padx=10)

        # Segment strip
        seg_frame = tk.Frame(card, bg=BG3)
        seg_frame.pack(fill="x", padx=10, pady=4)
        if task.segments:
            seg_w = max(4, (self.dl_frame.winfo_width() - 20) // len(task.segments))
            for seg in task.segments:
                seg_color = {
                    "done":    SUCCESS,
                    "active":  ACCENT,
                    "error":   DANGER,
                    "paused":  WARN,
                }.get(seg["state"], BG4)
                tk.Frame(seg_frame, bg=seg_color,
                         width=max(4, seg_w-2), height=5).pack(side="left", padx=1)

        # Progress bar
        pct = task.progress * 100
        bar_outer = tk.Frame(card, bg=BG4, height=6)
        bar_outer.pack(fill="x", padx=10, pady=2)
        bar_outer.pack_propagate(False)
        bar_width = max(0, min(1, task.progress)) * (self.dl_frame.winfo_width() - 20)
        fill_color = SUCCESS if task.state == DownloadState.DONE else \
                     DANGER  if task.state == DownloadState.ERROR else \
                     WARN    if task.state == DownloadState.PAUSED else ACCENT
        if bar_width > 0:
            tk.Frame(bar_outer, bg=fill_color,
                     width=int(bar_width), height=6).place(x=0, y=0)

        # Meta row
        meta = tk.Frame(card, bg=BG3)
        meta.pack(fill="x", padx=10, pady=(2,4))
        tk.Label(meta, text=f"{pct:.1f}%", bg=BG3, fg=TXT,
                 font=("Courier", 10, "bold")).pack(side="left")
        tk.Label(meta, text=f"  {_fmt_size(task.downloaded_bytes)} / {_fmt_size(task.total_bytes)}",
                 bg=BG3, fg=TXT2, font=("Courier", 9)).pack(side="left")
        if task.state == DownloadState.ACTIVE:
            tk.Label(meta, text=f"  {_fmt_speed(task.speed)}",
                     bg=BG3, fg=ACCENT, font=("Courier", 9)).pack(side="left")
            if task.eta and task.eta > 0:
                tk.Label(meta, text=f"  ETA {_fmt_eta(task.eta)}",
                         bg=BG3, fg=TXT2, font=("Courier", 9)).pack(side="left")
        if task.retry_count:
            tk.Label(meta, text=f"  ↺{task.retry_count} retries",
                     bg=BG3, fg=WARN, font=("Courier", 9)).pack(side="left")

        # Action buttons
        btn_row = tk.Frame(card, bg=BG3)
        btn_row.pack(fill="x", padx=10, pady=(0,8))
        if task.state == DownloadState.ACTIVE:
            self._btn(btn_row, "Pause",  WARN,   lambda t=task: t.pause())
            self._btn(btn_row, "Cancel", DANGER,  lambda t=task: t.cancel())
        elif task.state == DownloadState.PAUSED:
            self._btn(btn_row, "Resume", SUCCESS, lambda t=task: t.resume())
            self._btn(btn_row, "Cancel", DANGER,  lambda t=task: t.cancel())
        elif task.state == DownloadState.ERROR:
            self._btn(btn_row, "Retry",  WARN,   lambda t=task: t.retry())
            self._btn(btn_row, "Remove", TXT3,   lambda t=task: self._remove(t))
        elif task.state == DownloadState.DONE:
            self._btn(btn_row, "Open Folder", ACCENT,
                      lambda t=task: self._open_folder(t))
            self._btn(btn_row, "Remove", TXT3,   lambda t=task: self._remove(t))
        elif task.state == DownloadState.QUEUED:
            self._btn(btn_row, "Start",  ACCENT, lambda t=task: t.start())
            self._btn(btn_row, "Remove", TXT3,   lambda t=task: self._remove(t))

    def _btn(self, parent, text, color, cmd):
        tk.Button(parent, text=text, bg=BG4, fg=color,
                  font=("Courier", 9), relief="flat",
                  command=cmd).pack(side="left", padx=(0,6))

    def _remove(self, task):
        task.cancel()
        self.tasks.remove(task)

    def _open_folder(self, task):
        import subprocess, sys
        folder = task.save_dir
        if sys.platform == "win32":
            os.startfile(folder)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])


# ── Helpers ───────────────────────────────────────────────────────────────────
def _fmt_size(b):
    if not b:     return "? B"
    if b < 1024:  return f"{b} B"
    if b < 1<<20: return f"{b/1024:.1f} KB"
    if b < 1<<30: return f"{b/(1<<20):.1f} MB"
    return f"{b/(1<<30):.2f} GB"

def _fmt_speed(bps):
    if bps < 1024:   return f"{bps:.0f} B/s"
    if bps < 1<<20:  return f"{bps/1024:.1f} KB/s"
    return f"{bps/(1<<20):.1f} MB/s"

def _fmt_eta(sec):
    if not sec or not math.isfinite(sec) or sec < 0: return "--"
    if sec < 60:   return f"{int(sec)}s"
    if sec < 3600: return f"{int(sec//60)}m {int(sec%60)}s"
    return f"{int(sec//3600)}h {int((sec%3600)//60)}m"


if __name__ == "__main__":
    app = SDMApp()
    app.mainloop()
