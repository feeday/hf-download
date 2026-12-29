"""HF 下载器 — Windows desktop client, built with Tk."""
from __future__ import annotations

import ctypes
import math
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
import tkinter as tk
from collections import Counter, deque
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import quote, urlsplit

from manifest import load_manifest
from hub import (AUTO, RequestLimits, listed_sources, site_choice, CATEGORIES, KINDS, LANGS, MIRROR, OFFICIAL, ZONOS, Filter, Hub,
                 Stopped, friendly, parse_targets, scan, search_many, tokens)
from transfer import export_files, load_queue, output_root, run_batch, save_queue, write_csv, write_json

VERSION = "1.1"
SIX_LIST = Path(__file__).parent / "presets" / "ZONOS3-six.csv"
PAGE = 400
NAVY, INK, SUB = "#122943", "#172f49", "#50667d"
BG, WHITE, LINE = "#eef3f8", "#ffffff", "#d7e1eb"
TEAL, DARK, SOFT = "#007a70", "#005e58", "#e0f3f0"
RED = "#b53a26"
FAMILY = "Microsoft YaHei UI" if os.name == "nt" else "Noto Sans CJK SC"
FONT = (FAMILY, -14)
SMALL = (FAMILY, -13)
BOLD = (FAMILY, -14, "bold")


def size_str(n):
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1000 or unit == "PB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.2f} {unit}"
        n /= 1000


def label(parent, caption="", color=INK, font=FONT, **kwargs):
    return tk.Label(parent, text=caption, bg=parent["bg"], fg=color, font=font,
                    anchor="w", bd=0, padx=0, pady=0, **kwargs)


def frame(parent, bg=WHITE, **options):
    return tk.Frame(parent, bg=bg, **options)


def button(parent, text, action, style="TButton", **options):
    return ttk.Button(parent, text=text, command=action, style=style, cursor="hand2", **options)


def combo(parent, var, choices, width=12, editable=False):
    return ttk.Combobox(parent, textvariable=var, values=choices, width=width, font=FONT,
                        state="normal" if editable else "readonly")


def entry(parent, var, width=12, **kwargs):
    return ttk.Entry(parent, textvariable=var, width=width, font=FONT, **kwargs)


def field(parent, title, widget, row, col, span=1):
    label(parent, title, SUB, SMALL).grid(row=row, column=col, sticky="w", padx=(0, 8), pady=4)
    widget.grid(row=row, column=col + 1, columnspan=span, sticky="ew", padx=(0, 12), pady=4)
    return widget


def show_text(parent, title, content):
    win = tk.Toplevel(parent)
    win.title(title)
    win.geometry("790x430")
    win.transient(parent)
    text = tk.Text(win, bg=WHITE, fg=INK, font=FONT, padx=14, pady=12, wrap="word", spacing3=4)
    scroll = ttk.Scrollbar(win, orient="vertical", command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    text.pack(fill="both", expand=True)
    text.insert("1.0", content)
    text.see("end")
    text.config(state="disabled")
    win.bind("<Escape>", lambda e: win.destroy())


def apply_style(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    root.option_add("*TCombobox*Listbox.font", FONT)
    style.configure(".", font=FONT, foreground=INK, background=WHITE)
    style.configure("TButton", padding=(11, 5), background="#edf3f8", borderwidth=1,
                    bordercolor=LINE, lightcolor="#edf3f8", darkcolor="#edf3f8", width=0)
    style.map("TButton", background=[("pressed", "#ccdce9"), ("active", "#dbe8f2")],
              foreground=[("disabled", "#8c9bad")])
    for name, base, hover, color in [("Main", TEAL, DARK, WHITE), ("Soft", SOFT, "#c7eae6", DARK),
                                      ("Top", "#244260", "#2e5379", WHITE)]:
        key = name + ".TButton"
        style.configure(key, background=base, foreground=color, font=BOLD, padding=(12, 6),
                        bordercolor=base, darkcolor=base, lightcolor=base)
        style.map(key, background=[("disabled", "#dfe7ef"), ("active", hover)],
                  foreground=[("disabled", "#8995a1")], bordercolor=[("disabled", "#dfe7ef"), ("active", hover)],
                  lightcolor=[("disabled", "#dfe7ef"), ("active", hover)],
                  darkcolor=[("disabled", "#dfe7ef"), ("active", hover)])
    for name in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(name, padding=5, fieldbackground=WHITE, bordercolor="#c6d3df",
                        lightcolor=WHITE, darkcolor=WHITE, arrowsize=13)
        style.map(name, fieldbackground=[("readonly", WHITE), ("disabled", BG)],
                  bordercolor=[("focus", TEAL)], selectbackground=[("readonly", SOFT)],
                  selectforeground=[("readonly", INK)])
    style.configure("TCheckbutton", font=SMALL, background=WHITE, padding=1)
    style.map("TCheckbutton", background=[("active", WHITE)])
    style.configure("Treeview", background=WHITE, fieldbackground=WHITE, rowheight=31, font=SMALL,
                    borderwidth=0, foreground=INK)
    style.configure("Treeview.Heading", font=(FAMILY, -13, "bold"), foreground=SUB, background="#eaf0f6",
                    relief="flat", padding=(5, 6), borderwidth=0)
    style.map("Treeview", background=[("selected", "#cceae7")], foreground=[("selected", DARK)])
    style.configure("Horizontal.TProgressbar", background=TEAL, troughcolor="#e1e9f1",
                    lightcolor=TEAL, darkcolor=TEAL, bordercolor="#e1e9f1", thickness=7)


class SearchDialog:
    def __init__(self, app):
        self.app = app
        self.win = w = tk.Toplevel(app.root, bg=WHITE)
        w.title("搜索公开仓库")
        w.geometry("830x510")
        w.minsize(700, 400)
        w.transient(app.root)
        w.grab_set()
        self.bus, self.stop = queue.Queue(), threading.Event()
        self.kind = tk.StringVar(value=app.kind.get())
        self.term, self.status = tk.StringVar(), tk.StringVar(value="多个搜索词用逗号分开，每词取前 50 条，自动去重。")
        self.public = tk.BooleanVar(value=True)
        top = frame(w)
        top.pack(fill="x", padx=16, pady=(16, 8))
        self.choose = combo(top, self.kind, tuple(KINDS.values()), 7)
        self.choose.pack(side="left")
        self.go = button(top, "搜索", self.search, "Main.TButton")
        self.go.pack(side="right")
        ttk.Checkbutton(top, variable=self.public, text="只看公开免授权").pack(side="right", padx=10)
        q = entry(top, self.term)
        q.pack(side="left", fill="x", expand=True, padx=(10, 0))
        q.bind("<Return>", lambda e: self.search())
        q.focus_set()
        label(w, textvariable=self.status, color=SUB, font=SMALL).pack(fill="x", padx=16, pady=(0, 8))
        bottom = frame(w)
        bottom.pack(fill="x", side="bottom", padx=16, pady=12)
        label(bottom, "Ctrl / Shift 多选，双击可直接添加。请核对许可及使用条件。", SUB, SMALL).pack(side="left")
        button(bottom, "添加所选仓库", self.add, "Main.TButton").pack(side="right")
        self.table = t = ttk.Treeview(w, columns=("repo", "license", "access", "dl"), show="headings")
        for c, title, width in zip(t["columns"], ("仓库 ID", "许可", "访问", "下载量"), (380, 160, 90, 100)):
            t.heading(c, text=title, anchor="w")
            t.column(c, width=width, anchor="w")
        scroll = ttk.Scrollbar(w, command=t.yview)
        scroll.pack(side="right", fill="y", padx=(0, 16))
        t.configure(yscrollcommand=scroll.set)
        t.pack(fill="both", expand=True, padx=(16, 0))
        t.bind("<Double-1>", lambda e: self.add())
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda e: self.close())

    def close(self):
        self.stop.set()
        self.win.destroy()

    def search(self):
        if self.go.instate(["disabled"]):
            return
        terms = tokens(self.term.get())
        if not terms:
            self.status.set("请先输入搜索词。")
            return
        try:
            hub = self.app.hub(self.stop)
        except ValueError as exc:
            self.status.set(str(exc))
            return
        self.search_type = "dataset" if self.kind.get() == "数据集" else "model"
        public = self.public.get()
        self.table.delete(*self.table.get_children())
        self.go.config(state="disabled")
        self.status.set("正在搜索…")

        def run():
            self.bus.put(search_many(hub, self.search_type, terms, public, self.bus.put))
        threading.Thread(target=run, daemon=True).start()
        self.win.after(100, self.poll)

    def poll(self):
        while not self.bus.empty():
            result = self.bus.get()
            if isinstance(result, str):
                self.status.set(result)
                continue
            rows, errors = result
            for n, values in enumerate(rows):
                self.table.insert("", "end", iid=str(n), values=values)
            self.go.config(state="normal")
            self.status.set(f"找到 {len(rows)} 个{KINDS[self.search_type]}仓库。 " + ("   ".join(errors)[:80] if errors else ""))
            return
        self.win.after(100, self.poll)

    def add(self):
        selected = self.table.selection()
        if selected:
            self.app.append([self.search_type + ":" + self.table.set(i, "repo") for i in selected])
            self.close()
        else:
            self.status.set("请先选中要添加的仓库。")


class App:
    def __init__(self, root, storage=None):
        self.root = root
        self.storage = storage or Path(os.getenv("LOCALAPPDATA", str(Path.home() / ".config"))) / "HFDownload"
        self.queuefile = self.storage / "last-task.json"
        self.log_lines = deque(maxlen=3000)
        self.events = queue.Queue()
        self.limits = RequestLimits(lambda msg: self.events.put(("status", msg)))
        self.imported, self.import_hits = None, {}
        self.actual_host = tk.StringVar()
        self.scan_hosts = ""
        self.stop = threading.Event()
        self.busy, self.closing = "", False
        self.pending_filter = None
        self.lockables = []
        self.files, self.hits, self.matched = [], {}, []
        self.chosen, self.stats, self.errors = set(), {}, []
        self.page, self.sorting, self.direction = 0, "", False
        self.scanned_source = None
        self.has_previous = self.queuefile.is_file()
        self.site, self.kind = tk.StringVar(value=AUTO), tk.StringVar(value="数据集")
        self.folder = tk.StringVar(value=str(Path.home() / "Downloads" / "HF"))
        self.token, self.inc, self.exc, self.suffix = [tk.StringVar() for _ in range(4)]
        self.category, self.mode = tk.StringVar(value=CATEGORIES[0]), tk.StringVar(value="任一命中")
        self.boundary = tk.BooleanVar()
        self.workers, self.limit, self.tries = tk.StringVar(value="3"), tk.StringVar(value="0"), tk.StringVar(value="6")
        self.status = tk.StringVar(value="粘贴链接后扫描，或点「导入清单」读取 CSV / XLSX，直接下载勾选项。")
        self.counts, self.pages, self.task_info = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.settings()
        icon = Path(__file__).parent / "build" / "hf.ico"
        if os.name == "nt" and icon.exists():
            root.iconbitmap(default=str(icon))
        root.title(f"HF 下载器  {VERSION}   ·   Hugging Face")
        root.configure(bg=BG)
        root.minsize(980, 630)
        root.geometry(f"{min(1190, root.winfo_screenwidth() - 34)}x{min(814, root.winfo_screenheight() - 92)}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        apply_style(root)
        self.header()
        self.editor = frame(root, BG)
        self.editor.pack(fill="x")
        self.sources()
        self.filters()
        self.footer()
        self.listing()
        self.site.trace_add("write", self.update_source)
        self.urls.bind("<<Modified>>", self.address_changed)
        self.update_source()
        for var in (self.inc, self.exc, self.suffix, self.category, self.mode, self.boundary):
            var.trace_add("write", self.filter_changed)
        self.refresh()
        self.controls()
        root.after(100, self.poll)
        root.bind("<Control-Return>", lambda e: self.start_scan() if not self.busy else None)
        if "--self-test" not in sys.argv and ("--six" in sys.argv or (
                getattr(sys, "frozen", False) and "zonos3" in Path(sys.executable).stem.lower())):
            subset = "supplement" if "zonos3-36" in Path(sys.executable).stem.lower() else "all"
            root.after(150, lambda: self.six_preset(subset))
        elif self.has_previous:
            root.after(350, self.offer_restore)

    def settings(self, save=False):
        import json
        path = self.storage / "preferences.json"
        fields = ("site", "folder", "kind", "limit", "workers", "tries")
        try:
            if save:
                data = {key: getattr(self, key).get() for key in fields}
                data["site"] = site_choice(data["site"])
                data["version"] = VERSION
                write_json(path, data)
            elif path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                if not data.get("version") and data.get("site") == OFFICIAL:
                    data["site"] = AUTO
                for key in fields:
                    if isinstance(data.get(key), str):
                        getattr(self, key).set(data[key])
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            self.log(f"设置文件：{exc}")

    def header(self):
        bar = frame(self.root, NAVY, padx=18, pady=9)
        bar.pack(fill="x")
        logo = tk.Canvas(bar, width=34, height=34, bg=NAVY, bd=0, highlightthickness=0)
        logo.pack(side="left")
        logo.create_oval(0, 0, 34, 34, fill="#29b4a1", outline="")
        logo.create_line(17, 6, 17, 20, fill=WHITE, width=3)
        logo.create_line(10, 14, 17, 21, 24, 14, fill=WHITE, width=3, joinstyle="round")
        logo.create_line(9, 25, 25, 25, fill=WHITE, width=2)
        label(bar, "HF 下载器", WHITE, (FAMILY, -21, "bold")).pack(side="left", padx=(10, 14))
        label(bar, "Hugging Face   /   模型与数据集", "#bcd1e4", SMALL).pack(side="left")
        button(bar, "操作记录", self.logs, "Top.TButton").pack(side="right")
        self.last = button(bar, "上次任务", self.restore, "Top.TButton")
        self.last.pack(side="right", padx=9)
        self.collapse = button(bar, "收起设置", self.toggle_editor, "Top.TButton")
        self.collapse.pack(side="right")

        source_url = "https://github.com/feeday/hf-download"
        source_link = label(bar, "开源：" + source_url, "#bcd1e4", (*SMALL, "underline"),
                            cursor="hand2", takefocus=True)
        source_link.pack(side="left", padx=(14, 0))
        source_link.bind("<Button-1>", lambda _e: webbrowser.open(source_url))
        source_link.bind("<Return>", lambda _e: webbrowser.open(source_url))

    def toggle_editor(self):
        if self.editor.winfo_manager():
            self.editor.pack_forget()
            self.collapse.config(text="展开设置")
        else:
            self.editor.pack(fill="x", before=self.list_panel)
            self.collapse.config(text="收起设置")

    def sources(self):
        panel = frame(self.editor, padx=14, pady=6)
        panel.pack(fill="x", padx=14, pady=(11, 0))
        panel.grid_columnconfigure(0, weight=5, uniform="address")
        panel.grid_columnconfigure(1, weight=5, uniform="address")
        left, right = frame(panel), frame(panel)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 18))
        right.grid(row=0, column=1, sticky="nsew")
        bar = frame(left)
        bar.pack(fill="x", pady=(0, 6))
        label(bar, "仓库地址", INK, BOLD).pack(side="left")
        self.hint = label(bar, "每行一个", SUB, SMALL)
        for name, action in (("清空", self.clear), ("导入清单", self.import_list),
                             ("ZONOS3 ▾", self.presets_menu), ("在线搜索", lambda: SearchDialog(self))):
            b = button(bar, name, action, "Soft.TButton" if name == "在线搜索" else "TButton")
            b.pack(side="right", padx=(5, 0))
            if name.startswith("ZONOS3"):
                self.preset_button = b
            self.lockables.append(b)
        self.hint.pack(side="left", fill="x", expand=True, padx=5)
        bar.bind("<Configure>", lambda ev: self.hint.configure(text="每行一个" if ev.width > 515 else ""))
        group = frame(left, "#c6d3df", padx=1, pady=1)
        group.pack(fill="both", expand=True)
        self.urls = tk.Text(group, height=4, width=24, font=(FAMILY, -13), padx=7, pady=1, fg=INK,
                            bg=WHITE, wrap="none", relief="flat", undo=True, highlightthickness=0)
        scroll = ttk.Scrollbar(group, command=self.urls.yview)
        self.urls.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.urls.pack(fill="both", expand=True)
        right.grid_columnconfigure(1, weight=1)
        self.site_field = field(right, "下载站点", combo(right, self.site, (AUTO, MIRROR, OFFICIAL), 15, True), 0, 0)
        label(right, "ID 类型", SUB, SMALL).grid(row=0, column=2, padx=(0, 7))
        self.kind_field = combo(right, self.kind, tuple(KINDS.values()), 7)
        self.kind_field.grid(row=0, column=3, sticky="ew")
        self.folder_field = field(right, "保存目录", entry(right, self.folder, 14), 1, 0)
        choose = button(right, "选择", self.select_directory)
        choose.grid(row=1, column=2, sticky="ew", padx=(0, 6))
        button(right, "打开目录", self.open_folder).grid(row=1, column=3, sticky="ew")
        self.token_field = field(right, "Token", entry(right, self.token, 14, show="*"), 2, 0)
        label(right, color=TEAL, font=SMALL, textvariable=self.actual_host, width=16).grid(
            row=2, column=2, columnspan=2, sticky="w")
        self.token_field.bind("<FocusIn>", lambda e: self.status.set("Token 可留空，仅限原站使用，不会保存到本地。"))
        self.lockables += [self.urls, self.site_field, self.kind_field, self.folder_field, choose, self.token_field]
        self.site_field.bind("<<ComboboxSelected>>", lambda e: self.status.set("已选择下载站点  " + self.site.get()))
        self.site_field.bind("<FocusIn>", lambda e: self.status.set("自动模式跟随链接，手动选择或输入站点可统一指定下载来源。"))
        self.urls.bind("<FocusIn>", lambda e: self.status.set("支持完整链接或 作者/仓库名 。完整链接自动识别类型，简写按右侧「ID 类型」解析。"))

    def filters(self):
        divider = frame(self.editor, LINE, height=1)
        divider.pack(fill="x", padx=28)
        wrap = frame(self.editor, padx=14, pady=4)
        wrap.pack(fill="x", padx=14)
        self.scan_btn = button(wrap, "扫描文件", self.start_scan, "Main.TButton")
        self.scan_btn.pack(side="right", fill="y", padx=(4, 0), pady=4)
        inner = frame(wrap)
        inner.pack(side="left", expand=True, fill="x")
        inner.grid_columnconfigure(1, weight=3)
        inner.grid_columnconfigure(3, weight=2)
        a = field(inner, "包含词", entry(inner, self.inc, 12), 0, 0)
        b = field(inner, "排除词", entry(inner, self.exc, 9), 0, 2)
        c = field(inner, "匹配", combo(inner, self.mode, ("任一命中", "全部命中"), 9), 0, 4)
        d = ttk.Checkbutton(inner, text="完整词", variable=self.boundary)
        d.grid(row=0, column=6, sticky="w")
        e = field(inner, "后缀", entry(inner, self.suffix, 10), 1, 0)
        f = field(inner, "类别", combo(inner, self.category, CATEGORIES, 12), 1, 2)
        label(inner, "多词用空格或逗号分隔", SUB, SMALL).grid(row=1, column=4, columnspan=2, sticky="w")
        clear = button(inner, "重置筛选", self.reset_filter)
        clear.grid(row=1, column=6, sticky="e")
        self.lockables += [a, b, c, d, e, f, clear]
        for widget in [a, b, e]:
            widget.bind("<FocusIn>", lambda event: self.status.set(
                "在完整文件路径中搜索。导入表格时保留选项，扫描结果默认全选匹配。后缀示例：.parquet, .tar"))

    def footer(self):
        panel = frame(self.root, padx=16, pady=9)
        panel.pack(fill="x", side="bottom")
        status = frame(panel)
        status.pack(fill="x")
        label(status, color=TEAL, font=BOLD, textvariable=self.task_info).pack(side="right", padx=(12, 0))
        self.status_text = label(status, color=SUB, font=SMALL, textvariable=self.status)
        self.status_text.pack(side="left", fill="x", expand=True)
        self.progress = ttk.Progressbar(panel, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(7, 9))
        bar = frame(panel)
        bar.pack(fill="x")
        for caption, var, options, width in [
                ("并发", self.workers, tuple(map(str, range(1, 9))), 3),
                ("自动重试", self.tries, ("0", "3", "6", "10", "20", "不限"), 5),
                ("上限 GB", self.limit, None, 6)]:
            label(bar, caption, SUB, SMALL).pack(side="left", padx=(0, 5))
            widget = combo(bar, var, options, width) if options else entry(bar, var, width)
            widget.pack(side="left", padx=(0, 10))
            self.lockables.append(widget)
        label(bar, "0 不限", SUB, SMALL).pack(side="left")
        self.start_btn = button(bar, "下载所选", self.begin, "Main.TButton")
        self.pause = button(bar, "暂停", self.cancel)
        self.retry_btn = button(bar, "重试失败", lambda: self.begin(failed=True))
        for w in [self.start_btn, self.pause, self.retry_btn]:
            w.pack(side="right", padx=(8, 0))

    def listing(self):
        self.list_panel = panel = frame(self.root, padx=12, pady=6)
        panel.pack(fill="both", expand=True, padx=14, pady=10)
        bar = frame(panel)
        bar.pack(fill="x", pady=(0, 7))
        label(bar, "文件清单", INK, BOLD).pack(side="left", padx=(0, 14))
        label(bar, color=TEAL, font=BOLD, textvariable=self.counts).pack(side="left", fill="x", expand=True)
        for title, action in (("导出 CSV", self.export), ("全不选", lambda: self.choose("none")),
                              ("反选", lambda: self.choose("invert")), ("全选匹配", lambda: self.choose("all"))):
            b = button(bar, title, action)
            b.pack(side="right", padx=(6, 0))
            self.lockables.append(b)
        later = frame(panel)
        later.pack(side="bottom", fill="x", pady=(6, 0))
        label(later, "点击左侧方框勾选，空格切换多行，双击查看路径", SUB, SMALL).pack(side="left")
        self.next_btn = button(later, "下一页", lambda: self.goto(1))
        self.next_btn.pack(side="right")
        label(later, color=SUB, font=SMALL, textvariable=self.pages).pack(side="right", padx=10)
        self.prev_btn = button(later, "上一页", lambda: self.goto(-1))
        self.prev_btn.pack(side="right")
        cols = [("check", "选", 42), ("repo", "仓库", 170), ("path", "文件路径", 355), ("size", "大小", 100),
                ("hit", "命中词", 80), ("type", "类别", 109), ("state", "状态", 105)]
        self.table = t = ttk.Treeview(panel, show="headings", height=4, columns=[c for c, _, _ in cols])
        self.headings = {}
        for c, heading, width in cols:
            self.headings[c] = heading
            t.heading(c, text=heading, anchor="center" if c == "check" else "w", command=lambda key=c: self.sort(key))
            t.column(c, width=width, minwidth=38, stretch=c in ("repo", "path"),
                     anchor="center" if c == "check" else "w")
        t.tag_configure("odd", background="#f5f8fb")
        t.tag_configure("ok", foreground=DARK)
        t.tag_configure("bad", foreground=RED)
        t.tag_configure("active", foreground="#185da2")
        scroll = ttk.Scrollbar(panel, orient="vertical", command=t.yview)
        scroll.pack(side="right", fill="y")
        hscroll = ttk.Scrollbar(panel, orient="horizontal", command=t.xview)
        hscroll.pack(side="bottom", fill="x")
        t.configure(yscrollcommand=scroll.set, xscrollcommand=hscroll.set)
        t.pack(fill="both", expand=True)
        t.bind("<Button-1>", self.click)
        t.bind("<space>", self.space)
        t.bind("<Double-1>", self.details)
        self.empty = tk.Label(t, text="扫描后可在这里预览、筛选并勾选文件", font=FONT, bg=WHITE, fg=SUB)

    def log(self, message):
        self.log_lines.append(time.strftime("%H:%M:%S  ") + message)

    def logs(self):
        show_text(self.root, "操作记录", "\n".join(self.log_lines) or "暂无记录")

    def fail(self, exc):
        reason = friendly(exc)
        self.log(reason)
        messagebox.showerror("操作未完成", reason, parent=self.root)

    def address_changed(self, _):
        if self.urls.edit_modified():
            self.urls.edit_modified(False)
            self.update_source()

    def update_source(self, *_):
        try:
            choice = site_choice(self.site.get())
            sources = listed_sources(self.signature()[0]) if choice == AUTO else {choice}
            if len(sources) > 1:
                self.actual_host.set("按链接分别连接")
            else:
                host = urlsplit(next(iter(sources), OFFICIAL)).netloc
                self.actual_host.set(host if len(host) <= 17 else host[:15] + "…")
        except ValueError:
            self.actual_host.set("请填写站点地址")

    def hub(self, stop, *, scanning=False, sources=None):
        if sources is None:
            sources = listed_sources(self.signature()[0])
        return Hub(self.site.get(), self.token.get(), stop,
                   -1 if self.tries.get() == "不限" else int(self.tries.get()),
                   lambda msg: self.events.put(("notice", msg)), timeout=15 if scanning else 35,
                   sources=sources, limits=self.limits)

    @staticmethod
    def source_names(hub, records):
        choices = {record.source for record in records}
        return "、".join(sorted({hub.for_source(src).site for src in choices}))

    def signature(self):
        return self.urls.get("1.0", "end-1c").strip(), self.kind.get()

    def append(self, values):
        prev = self.signature()[0].splitlines()
        text = "\n".join(dict.fromkeys(prev + values))
        self.urls.delete("1.0", "end")
        self.urls.insert("1.0", text)
        self.urls.see("end")
        self.status.set("仓库列表已更新，请点击「扫描文件」。")

    def import_list(self):
        path = filedialog.askopenfilename(title="导入文件清单或 TXT 仓库列表", filetypes=[
            ("下载清单或仓库列表", "*.csv *.xlsx *.tsv *.txt"), ("下载清单", "*.csv *.xlsx *.tsv"),
            ("仓库列表", "*.txt")])
        if not path:
            return
        try:
            if Path(path).suffix.lower() != ".txt":
                self.import_table(path)
                return
            data = Path(path).read_bytes()
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("gb18030")
            # Only the exact published directory lists use the bundled index.
            # Ordinary TXT files still open for a live scan.
            if "ZONOS3-dataset" in text and SIX_LIST.exists():
                files = load_manifest(SIX_LIST)[0]
                supplied = {line.strip().strip('"').rstrip("/") for line in text.splitlines() if line.strip()}
                for mode in ("supplement", "audio", "paired", "all"):
                    if supplied == set(self.directory_links(self.subset(files, mode))):
                        self.six_preset(mode)
                        return
            if self.imported is not None:
                if not messagebox.askyesno("导入仓库列表", "用 TXT 中的地址替换当前清单？已下载文件会保留。"):
                    return
                self.clear()
                self.reset_filter()
            self.append(text.splitlines())
        except Exception as exc:
            self.fail(exc)

    def show_repos(self, files):
        lines = []
        for kind, repo, rev, source in dict.fromkeys((f.kind, f.repo, f.rev, f.source) for f in files):
            if not source and rev == "main":
                lines.append(f"{kind}:{repo}")
            else:
                url = (source or OFFICIAL) + ("/datasets/" if kind == "dataset" else "/") + repo
                lines.append(url if rev == "main" else url + "/tree/" + quote(rev, safe=""))
        self.append(lines)
        self.update_source()

    @staticmethod
    def directory_links(files):
        return list(dict.fromkeys(
            f"{f.source}/datasets/{f.repo}/tree/main/{quote(f.path.rsplit('/', 1)[0])}" for f in files))

    @staticmethod
    def subset(files, mode):
        if mode == "all":
            return files
        paired = [f for f in files if f.repo != ZONOS[-1]]
        if mode == "paired":
            return paired
        if mode == "audio":
            return [f for f in paired if f.path.startswith("data/")]
        if mode == "supplement":
            return [f for f in paired if f.path.startswith(("data/", "overlay/"))]
        raise ValueError("未知预设")

    def import_table(self, path, mode=None):
        files, selected, hits = load_manifest(path, "dataset" if self.kind.get() == "数据集" else "model")
        if mode:
            original = dict(zip(files, hits.values()))
            files = self.subset(files, mode)
            files.sort(key=lambda f: not f.path.startswith("data/") if mode != "all" else False)
            selected, hits = set(range(len(files))), {k: original[f] for k, f in enumerate(files)}
        if self.signature()[0] and not messagebox.askyesno("导入清单", "替换当前输入和预览？下载目录和已有文件会保留。"):
            return
        self.clear()
        self.reset_filter()
        if mode:
            self.append(self.directory_links(files))
            self.urls.see("1.0")
            self.update_source()
        else:
            self.show_repos(files)
        self.files, self.imported, self.import_hits = files, selected, hits
        self.scanned_source = self.signature()
        self.apply_filter()
        msg = (f"已读取 {len(files):,} 行，勾选 {len(selected):,} 个 · {size_str(self.selected_size())}。"
               "无需扫描，核对后点击「下载所选」。要下载全部可点「全选匹配」。")
        self.status.set(msg)
        self.log(f"{Path(path).name}   {msg}")
        return True

    def select_directory(self):
        path = filedialog.askdirectory(title="选择保存目录")
        if path:
            self.folder.set(os.path.normpath(path))

    def open_folder(self):
        try:
            if not self.folder.get().strip():
                raise ValueError("请选择保存目录。")
            path = Path(self.folder.get()).expanduser().resolve()
            path.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(path)
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
        except OSError as exc:
            self.fail(exc)
        except ValueError as exc:
            self.fail(exc)

    def clear(self):
        self.urls.delete("1.0", "end")
        self.files, self.errors, self.stats, self.scanned_source = [], [], {}, None
        self.imported, self.import_hits = None, {}
        self.progress["value"] = 0
        self.task_info.set("")
        self.start_btn.config(text="下载所选")
        self.apply_filter()
        self.status.set("已清空本次预览，已下载文件及断点仍保留。")

    def reset_filter(self):
        for value in (self.inc, self.exc, self.suffix):
            value.set("")
        self.category.set(CATEGORIES[0])
        self.boundary.set(False)
        self.mode.set("任一命中")

    def presets_menu(self):
        if not hasattr(self, "menu"):
            self.menu = tk.Menu(self.root, tearoff=False, font=FONT)
            self.menu.add_command(label="已有标注 · 补 33 个音频包和 3 个配套表",
                                  command=lambda: self.six_preset("supplement"))
            self.menu.add_command(label="只下载 33 个音频包", command=lambda: self.six_preset("audio"))
            self.menu.add_command(label="指定六语 · 全部 375 个文件，免扫描", command=self.six_preset)
            self.menu.add_command(label="泰语和越南语 · 音频与转写 69 个文件，免扫描",
                                  command=lambda: self.six_preset("paired"))
            self.menu.add_command(label="原始示例 · 扫描多语种，默认只选标注候选", command=self.preset)
        button_ = self.preset_button
        try:
            self.menu.tk_popup(button_.winfo_rootx(), button_.winfo_rooty() + button_.winfo_height())
        finally:
            self.menu.grab_release()

    def six_preset(self, mode="all"):
        if self.busy:
            return
        try:
            if not self.import_table(SIX_LIST, mode):
                return
        except Exception as exc:
            self.fail(exc)
            return
        if mode in ("supplement", "audio"):
            suffix = "和 3 个配套表" if mode == "supplement" else ""
            self.status.set(f"已选泰语 7 个、越南语 26 个音频包{suffix}。无需扫描，确认目录后点击「下载所选」。")
            self.log("音频位于 data 目录，解开 TAR 包即可看到 OPUS 音频和 JSON 标注。")
            return
        if mode == "paired":
            self.status.set("已选泰语和越南语 33 个音频包、33 个标注文件和 3 个配套表，可直接下载。")
            return
        self.status.set("粤语、泰语、马来语、越南语、印尼语已全选，闽南语未找到独立配置。无需扫描，点击「下载所选」。")
        self.log("六语清单含泰语、越南语音频包，另三种语言仅有标注与配套表。未找到闽南语独立配置。")

    def preset(self):
        if self.signature()[0] and not messagebox.askyesno("载入示例", "用 ZONOS3 的 4 个数据集及语种筛选条件替换当前输入？"):
            return
        self.clear()
        self.reset_filter()
        self.kind.set("数据集")
        self.append([f"{MIRROR}/datasets/{repo}" for repo in ZONOS])
        self.urls.see("1.0")
        self.inc.set(LANGS)
        self.boundary.set(True)
        self.category.set("标注候选")
        self.limit.set("2000")
        self.status.set("ZONOS3 已载入 4 个仓库。默认只选标注候选。要同时下载音频包，请将类别改为「全部文件」。")

    def filter_changed(self, *_):
        if self.pending_filter:
            self.root.after_cancel(self.pending_filter)
        self.pending_filter = self.root.after(300, self.apply_filter)

    def apply_filter(self):
        if self.pending_filter:
            self.root.after_cancel(self.pending_filter)
            self.pending_filter = None
        self.active_filter = Filter(self.inc.get(), self.exc.get(), self.suffix.get(), self.category.get(),
                                    self.mode.get() == "全部命中", self.boundary.get())
        self.hits = {i: hit or self.import_hits.get(i, "") for i, f in enumerate(self.files)
                     if (hit := self.active_filter.match(f)) is not None}
        self.matched = list(self.hits)
        self.chosen = set(self.matched)
        if self.imported is not None:
            self.chosen.intersection_update(self.imported)
        self.page, self.sorting = 0, ""
        if self.imported is not None:
            self.status.set("筛选只在导入清单内生效，保留选择列和手动勾选。点「全选匹配」可全选当前结果。")
        elif self.files:
            self.status.set(f"已勾选全部 {len(self.matched):,} 个匹配文件。修改筛选条件会重新勾选。")
        self.refresh()
        self.controls()

    def selected_size(self):
        return sum(self.files[i].size for i in self.chosen)

    def counts_update(self):
        origin = "导入" if self.imported is not None else "扫描"
        self.counts.set(f"{origin} {len(self.files):,}    匹配 {len(self.matched):,}    已选 {len(self.chosen):,}  ·  {size_str(self.selected_size())}")

    def choose(self, mode):
        if self.busy:
            return
        if mode == "none":
            self.chosen.clear()
        elif mode == "all":
            self.chosen = set(self.matched)
        else:
            self.chosen.symmetric_difference_update(self.matched)
        if self.imported is not None:
            self.imported.difference_update(self.matched)
            self.imported.update(self.chosen)
        self.refresh()
        self.controls()

    def sort(self, column):
        if column == "check":
            self.choose("none" if len(self.chosen) == len(self.matched) else "all")
            return
        self.direction = not self.direction if column == self.sorting else False
        self.sorting = column
        keys = {"size": lambda i: self.files[i].size, "repo": lambda i: self.files[i].repo.casefold(),
                "path": lambda i: self.files[i].path.casefold(), "hit": lambda i: self.hits[i],
                "type": lambda i: self.files[i].category, "state": lambda i: self.stats.get(i, ("",))[0]}
        self.matched.sort(key=keys[column], reverse=self.direction)
        self.page = 0
        self.refresh()

    def goto(self, delta):
        self.page += delta
        self.refresh()

    def row(self, i):
        f = self.files[i]
        state, done, _ = self.stats.get(i, ("待下载", 0, ""))
        tag = {"完成": "ok", "已跳过": "ok", "失败": "bad", "下载中": "active"}.get(state, "idle")
        if state == "下载中" and f.size:
            state = f"{done / f.size:.1%}"
        title = ("数据集" if f.kind == "dataset" else "模型") + " / " + f.repo
        if f.rev != "main":
            title += "@" + f.rev
        cells = ("☑" if i in self.chosen else "☐", title, f.path, size_str(f.size), self.hits[i], f.category, state)
        return cells, tag

    def refresh(self):
        self.counts_update()
        count = max(1, math.ceil(len(self.matched) / PAGE))
        self.page = min(max(self.page, 0), count - 1)
        self.pages.set(f"第 {self.page + 1} / {count} 页")
        self.prev_btn.config(state="normal" if self.page else "disabled")
        self.next_btn.config(state="normal" if self.page + 1 < count else "disabled")
        t = self.table
        t.delete(*t.get_children())
        for key, heading in self.headings.items():
            t.heading(key, text=heading + ((" ↓" if self.direction else " ↑") if key == self.sorting else ""))
        for n, i in enumerate(self.matched[self.page * PAGE:(self.page + 1) * PAGE]):
            cells, tag = self.row(i)
            t.insert("", "end", iid=str(i), values=cells, tags=("odd" if n % 2 else "even", tag))
        if self.matched:
            self.empty.place_forget()
        else:
            self.empty.config(text="没有匹配文件，请调整筛选条件" if self.files else "扫描后可在这里预览、筛选并勾选文件")
            self.empty.place(relx=.5, rely=.62, anchor="center")
        t.yview_moveto(0)

    def update_row(self, i):
        if self.table.exists(str(i)):
            values, tag = self.row(i)
            self.table.item(str(i), values=values, tags=(self.table.item(str(i), "tags")[0], tag))

    def toggle(self, indices):
        if not self.busy:
            for i in indices:
                self.chosen.symmetric_difference_update({i})
                if self.imported is not None:
                    self.imported.symmetric_difference_update({i})
                self.update_row(i)
            self.counts_update()
            self.controls()

    def click(self, e):
        row = self.table.identify_row(e.y)
        if row and self.table.identify_column(e.x) == "#1":
            self.toggle([int(row)])
            return "break"

    def space(self, _):
        self.toggle(map(int, self.table.selection()))
        return "break"

    def details(self, e):
        row = self.table.identify_row(e.y)
        if not row or self.table.identify_column(e.x) == "#1":
            return
        i = int(row)
        f = self.files[i]
        state, _, error = self.stats.get(i, ("待下载", 0, ""))
        try:
            site = self.hub(threading.Event()).for_source(f.source).site
        except ValueError as exc:
            self.fail(exc)
            return
        show_text(self.root, "文件详情", f"{f.repo}  ·  {f.rev}\n{f.path}\n\n{size_str(f.size)}  ·  {f.size:,} 字节\n"
                  f"{f.category}  ·  {state}\n{error}\n\n{Path(self.folder.get()) / f.relative}\n\n"
                  f"{f.url(site)}\n\n{f.sha256 or f.oid}")

    def export(self):
        if self.pending_filter:
            self.apply_filter()
        if not self.files and not self.errors:
            self.fail(ValueError("请先扫描仓库。"))
            return
        path = filedialog.asksaveasfilename(title="导出当前匹配项（含勾选状态）", defaultextension=".csv",
                                            initialfile="下载清单.csv", filetypes=[("CSV 清单", "*.csv")])
        if path:
            try:
                self.manifest(Path(path), self.matched)
                if self.errors:
                    target = Path(path)
                    write_csv(target.with_name(target.stem + "_扫描错误.csv"), ["仓库", "文件", "错误"], self.errors)
                self.status.set(f"已导出 {len(self.matched):,} 条记录，扫描错误 {len(self.errors)} 条。")
            except OSError as exc:
                self.fail(exc)

    def manifest(self, path, indices):
        export_files(path, ((self.files[i], i in self.chosen, self.hits.get(i, ""),
                             self.stats.get(i, ("待下载",))[0], self.stats.get(i, ("", 0, ""))[2]) for i in indices))

    def controls(self):
        def enable(widget, active):
            widget.config(state="normal" if active else "disabled")
        for w in self.lockables:
            if isinstance(w, ttk.Combobox) and w is not self.site_field:
                w.config(state="disabled" if self.busy else "readonly")
            else:
                enable(w, not self.busy)
        enable(self.pause, bool(self.busy))
        self.pause.configure(text="停止扫描" if self.busy == "scan" else "暂停")
        enable(self.last, not self.busy and self.has_previous)
        enable(self.scan_btn, not self.busy)
        enable(self.start_btn, not self.busy and bool(self.chosen))
        enable(self.retry_btn, not self.busy and any(s[0] == "失败" for s in self.stats.values()))

    def launch(self, name, worker):
        self.busy = name
        self.controls()
        self.settings(True)
        self.progress["value"] = 0
        self.task_info.set("")
        if name == "scan":
            self.progress.configure(mode="indeterminate")
            self.progress.start(15)

        def task():
            try:
                result = worker()
            except Stopped:
                self.events.put(("end", None))
            except Exception as exc:
                self.events.put(("error", friendly(exc)))
            else:
                self.events.put(("end", result))
        threading.Thread(target=task, daemon=True).start()

    def start_scan(self):
        if self.busy:
            return
        if self.imported is not None and self.signature() == self.scanned_source:
            if not messagebox.askyesno("清单可直接下载", "导入的文件已可直接下载，重新扫描会丢失当前勾选并读取整个仓库。仍要重新扫描吗？", default="no"):
                return
        if self.pending_filter:
            self.apply_filter()
        self.stop = threading.Event()
        try:
            hub = self.hub(self.stop, scanning=True)
            text, kind = self.signature()
            targets = parse_targets(text, "dataset" if kind == "数据集" else "model", hub.site)
        except ValueError as exc:
            self.fail(exc)
            return
        self.scanned_source = self.signature()
        self.files, self.stats, self.errors = [], {}, []
        self.imported, self.import_hits = None, {}
        self.apply_filter()
        self.start_btn.config(text="下载所选")
        self.scan_hosts = self.source_names(hub, targets)
        self.log(f"扫描 {len(targets)} 个仓库或路径 · {self.scan_hosts}")
        self.launch("scan", lambda: scan(hub, targets, lambda s: self.events.put(("status", s)),
                                         lambda files: self.events.put(("partial", files))))

    def partial_scan(self, files):
        start = len(self.files)
        self.files.extend(files)
        old = len(self.matched)
        for i, file in enumerate(files, start=start):
            hit = self.active_filter.match(file)
            if hit is not None:
                self.hits[i] = hit
                self.matched.append(i)
                self.chosen.add(i)
        if old < (self.page + 1) * PAGE and len(self.matched) != old:
            self.refresh()
        else:
            self.counts_update()
            n_pages = max(1, math.ceil(len(self.matched) / PAGE))
            self.pages.set(f"第 {self.page + 1} / {n_pages} 页")
            self.next_btn.config(state="normal" if self.page + 1 < n_pages else "disabled")
        if not self.matched:
            self.empty.config(text=f"已读取 {len(self.files):,} 个文件，当前条件暂无匹配，正在继续扫描…")

    def finish_scan(self, result):
        self.files, self.errors = result or ([], [])
        self.apply_filter()
        for label_, path, why in self.errors:
            self.log(f"扫描失败   {label_} {path}   {why}")
        title = "扫描已停止，清单不完整" if self.stop.is_set() else "扫描结束"
        msg = f"{title}，共 {len(self.files):,} 个文件，匹配 {len(self.matched):,} 个。"
        if self.errors:
            msg += f"有 {len(self.errors)} 项错误，详见操作记录。"
        self.status.set(f"{msg}   {self.scan_hosts}")
        self.log(msg)
        if self.errors and not self.closing and not self.stop.is_set():
            messagebox.showwarning("扫描有错误", msg + "\n\n" + "\n".join("  ".join(r) for r in self.errors[:3]))

    def begin(self, failed=False):
        if self.busy:
            return
        if self.pending_filter:
            self.apply_filter()
        if self.signature() != self.scanned_source:
            self.fail(ValueError("仓库地址或 ID 类型已变化，请重新扫描文件。"))
            return
        ids = ([i for i, s in self.stats.items() if s[0] == "失败"] if failed
               else [i for i in self.matched if i in self.chosen])
        if not ids:
            return
        self.stop = threading.Event()
        try:
            hub = self.hub(self.stop, sources={self.files[i].source for i in ids})
            servers = self.source_names(hub, (self.files[i] for i in ids))
            folder = self.folder.get().strip().strip('"')
            if not folder or not Path(folder).expanduser().is_absolute():
                raise ValueError("请选择保存目录，或输入绝对路径。")
            folder = str(Path(folder).expanduser().resolve())
            root = output_root(folder)
            workers = int(self.workers.get())
            if not 1 <= workers <= 8:
                raise ValueError("并发数应为 1 到 8。")
            cap = float(self.limit.get().strip() or "0")
            total = sum(self.files[i].size for i in ids)
            if not math.isfinite(cap) or cap < 0:
                raise ValueError("容量上限应为非负数。")
            if cap and total > cap * 1e9:
                raise ValueError(f"所选文件为 {size_str(total)}，超过 {cap:g} GB 上限。请减少勾选或调整上限。")
        except (ValueError, OSError) as exc:
            self.fail(exc)
            return
        title = "重试全部失败文件" if failed else "下载勾选文件"
        warning = f"\n有 {len(self.errors)} 项扫描错误，本次仅包含已列出的文件。\n" if self.errors else ""
        if failed:
            warning += "\n重试范围包括当前筛选隐藏的失败项。\n"
        if not messagebox.askyesno(title, f"{len(ids):,} 个文件，共 {size_str(total)}\n\n站点  {servers}\n目录  {folder}\n"
                                   f"{warning}\n已完成文件会校验并跳过。未完成文件将自动续传。\n\n现在开始吗？"):
            return
        items = [(i, self.files[i]) for i in ids]
        try:
            root.mkdir(parents=True, exist_ok=True)
            save_queue(self.queuefile, hub.choice, folder, (item for _, item in items))
            self.has_previous = True
        except OSError as exc:
            self.fail(exc)
            return
        self.batch, self.total, self.completed, self.done_bytes = ids, total, 0, 0
        self.rate_time, self.rate_bytes, self.speed = time.monotonic(), 0, 0
        self.out, self.batch_site, self.batch_folder = root, hub.choice, folder
        for i in ids:
            self.stats[i] = ("等待中", 0, "")
        self.refresh()
        self.status.set("正在连接下载站点…")
        self.log(f"开始下载 {len(ids):,} 个文件 · {size_str(total)} · {servers} · {folder}")
        seen = {}

        def report(i, done, state, error):
            now = time.monotonic()
            if state == "下载中" and now - seen.get(i, 0) < .15:
                return
            seen[i] = now
            self.events.put(("item", (i, done, state, error)))

        self.launch("download", lambda: run_batch(hub, root, items, workers, report))

    def item_update(self, data):
        index, done, state, error = data
        last_state, last, _ = self.stats[index]
        if done is None:
            done = last
        if state == "下载中":
            self.rate_bytes += max(0, done - last)
        if state in ("完成", "已跳过", "失败"):
            self.completed += 1
        self.done_bytes += done - last
        self.stats[index] = (state, done, error)
        self.update_row(index)
        if last_state != state:
            name = self.files[index].path
            self.status.set(f"{state}   {name}")
            if state in ("失败", "完成", "已跳过"):
                self.log(f"{state}  {self.files[index].repo}/{name}  {error}")

    def progress_update(self):
        now = time.monotonic()
        if now - self.rate_time > .8:
            self.speed = self.rate_bytes / (now - self.rate_time)
            self.rate_bytes, self.rate_time = 0, now
        ratio = self.done_bytes / self.total if self.total else self.completed / max(1, len(self.batch))
        self.progress["value"] = 100 * ratio
        self.task_info.set(f"{self.completed:,} / {len(self.batch):,}    {size_str(self.done_bytes)} / {size_str(self.total)}"
                           f"     {ratio:.1%}     {size_str(self.speed)}/s")

    def finish_download(self):
        for i in self.batch:
            state, done, _ = self.stats[i]
            if state not in ("完成", "已跳过", "失败"):
                self.stats[i] = ("暂停", done, "")
        counts = Counter(self.stats[i][0] for i in self.batch)
        pending = [i for i in self.batch if self.stats[i][0] in ("暂停", "失败")]
        try:
            save_queue(self.queuefile, self.batch_site, self.batch_folder,
                       (self.files[i] for i in pending or self.batch), bool(pending))
            reports = self.out / ".hf-download" / "reports"
            reports.mkdir(parents=True, exist_ok=True)
            suffix = datetime.now().strftime("_%Y%m%d_%H%M%S.csv")
            self.manifest(reports / ("下载清单" + suffix), self.batch)
            if counts["失败"]:
                self.manifest(reports / ("下载失败" + suffix), [i for i in self.batch if self.stats[i][0] == "失败"])
            if self.errors:
                write_csv(reports / ("扫描错误" + suffix), ["仓库", "文件", "错误"], self.errors)
        except (ValueError, OSError) as exc:
            self.log("保存任务记录失败  " + str(exc))
            if not self.closing:
                messagebox.showwarning("任务记录", f"保存任务或清单时出错。\n{exc}")
        self.refresh()
        self.progress_update()
        self.task_info.set(f"{size_str(self.done_bytes)} / {size_str(self.total)}")
        self.start_btn.config(text="继续下载" if counts["暂停"] else "下载所选")
        status = "已暂停" if counts["暂停"] else "任务结束"
        msg = (f"{status}   完成 {counts['完成']}   跳过 {counts['已跳过']}   失败 {counts['失败']}   "
               f"待续传 {counts['暂停']}   ·   清单见 .hf-download/reports")
        self.status.set(msg)
        self.log(msg)

    def offer_restore(self):
        if self.busy or self.signature()[0]:
            return
        try:
            site, folder, files, unfinished = load_queue(self.queuefile)
            if unfinished and messagebox.askyesno("上次任务未完成", f"上次还有 {len(files):,} 个文件未完成。\n{site}\n{folder}\n\n恢复清单并检查下载设置？"):
                self.restore()
        except Exception as exc:
            self.log(f"读取上次任务失败  {exc}")

    def restore(self):
        try:
            site, folder, files, unfinished = load_queue(self.queuefile)
        except Exception as exc:
            self.fail(exc)
            return
        if self.signature()[0] and not messagebox.askyesno("恢复任务", "恢复上次任务会替换当前输入及清单，继续吗？"):
            return
        self.clear()
        self.reset_filter()
        self.site.set(site)
        self.folder.set(folder)
        self.token.set("")
        self.show_repos(files)
        self.files = files
        self.scanned_source = self.signature()
        self.apply_filter()
        self.start_btn.config(text="继续下载" if unfinished else "下载所选")
        self.status.set("已恢复上次清单，直接点击下载即可。重新扫描会列出所在仓库的所有文件。")

    def cancel(self):
        self.stop.set()
        self.pause.config(state="disabled")
        self.status.set("正在停止扫描…" if self.busy == "scan" else "等待当前数据块结束，已保存的断点会保留…")

    def poll(self):
        deadline = time.monotonic() + .045
        while time.monotonic() < deadline:
            try:
                kind, data = self.events.get_nowait()
            except queue.Empty:
                break
            if kind in ("status", "notice"):
                self.status.set(data)
                if kind == "notice":
                    self.log(data)
            elif kind == "partial":
                self.partial_scan(data)
            elif kind == "item":
                self.item_update(data)
            elif kind in ("end", "error"):
                was = self.busy
                self.busy = ""
                if was == "scan":
                    self.progress.stop()
                    self.progress.configure(mode="determinate", value=0)
                    self.finish_scan(data if kind == "end" else None)
                elif was == "download":
                    self.finish_download()
                self.controls()
                if self.closing:
                    self.close()
                    return
                if kind == "error":
                    self.fail(RuntimeError(data))
        if self.busy == "download":
            self.progress_update()
        self.root.after(90, self.poll)

    def close(self):
        if self.busy:
            if not self.closing and messagebox.askyesno("任务运行中", "停止当前任务并退出？下载断点会保留。"):
                self.closing = True
                self.cancel()
            return
        self.settings(True)
        self.root.destroy()


def main():
    if os.name == "nt":
        ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    if "--self-test" in sys.argv:
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            app = App(root, Path(folder))
            app.preset()
            root.update()
            targets = parse_targets(app.signature()[0])
            if len(targets) != 4 or app.category.get() != "标注候选" or app.hub(app.stop).site != MIRROR:
                raise RuntimeError("preset check failed")
            app.clear()
            app.six_preset()
            root.update()
            if len(app.chosen) != 375 or app.selected_size() != 53750449263:
                raise RuntimeError("six-language manifest check failed")
            app.clear()
            app.six_preset("supplement")
            root.update()
            if len(app.chosen) != 36 or app.selected_size() != 49366306472:
                raise RuntimeError("audio supplement check failed")
            app.close()
        return
    app = App(root)

    def unexpected(cls, exc, trace):
        app.log("".join(traceback.format_exception(cls, exc, trace)))
        app.fail(exc)
    root.report_callback_exception = unexpected
    root.mainloop()


if __name__ == "__main__":
    main()
