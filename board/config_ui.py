"""Kindle 看板 · 桌面配置程序（tkinter）

左边实时预览，右边选模块、填参数，保存后写 board.config.json，
电脑上的 board.py 会按 mtime 自动重读，Kindle 30 秒内自己刷新。
"""

import json
import os
import sys
import tkinter as tk

# board.py 里用到、但本文件不直接用，显式 import 让 PyInstaller 一起打包
import argparse  # noqa: F401
import http.server  # noqa: F401
import socketserver  # noqa: F401
import urllib.request  # noqa: F401

from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageDraw, ImageFont, ImageTk  # noqa: F401

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

sys.path.insert(0, APP_DIR)
import importlib.util

_board_path = os.path.join(APP_DIR, "board.py")
if not os.path.isfile(_board_path):
    raise SystemExit("找不到 board.py，请把它放在这个程序旁边：\n%s" % APP_DIR)
_spec = importlib.util.spec_from_file_location("board", _board_path)
board = importlib.util.module_from_spec(_spec)
sys.modules["board"] = board
_spec.loader.exec_module(board)

CONFIG_PATH = board.CONFIG_JSON

MODULE_LABELS = {
    "clock": "时钟",
    "weather": "天气",
    "token": "API / Token 用量",
    "perf": "性能",
    "stock": "股票",
    "nextclass": "课程显示",
    "todo": "待办",
    "sticky": "便签",
    "note": "每日语录",
}
# 时钟、天气固定在左边，日历点时钟进去看，右边只放内容模块
RIGHT_CHOICES = ["token", "perf", "stock", "nextclass", "todo", "sticky", "note"]

SLOT_KEYS = ["r1", "r2", "r3"]
SLOT_TITLES = ["右上格", "右中格", "右下格"]


class App:
    def __init__(self, root):
        self.root = root
        root.title("Kindle 看板 · 配置")
        root.configure(bg="#f4f4f4")
        root.minsize(1000, 680)

        self.cfg = board.load_config()
        self.current_slot = 0
        self.preview_img = None
        self._photo = None
        self._resize_job = None

        self._build_ui()
        self._load_slot_widgets()
        self.refresh_preview()

    # ---------- UI ----------
    def _build_ui(self):
        top = ttk.Frame(self.root, padding=(12, 10))
        top.pack(fill="x")

        ttk.Label(top, text="左上有：").pack(side="left")
        ttk.Label(top, text="时钟（点开是日历）", foreground="#666").pack(side="left", padx=(0, 14))
        ttk.Label(top, text="左下是：").pack(side="left")
        ttk.Label(top, text="天气", foreground="#666").pack(side="left", padx=(0, 16))

        ttk.Label(top, text="右边三格：").pack(side="left")
        ttk.Label(top, text="（只放内容，时钟和天气在左边）", foreground="#888").pack(side="left", padx=(0, 10))
        self.slot_var = tk.StringVar()
        self.slot_boxes = []
        for i in range(3):
            box = ttk.Combobox(top, width=9, state="readonly",
                               values=[MODULE_LABELS[m] for m in RIGHT_CHOICES])
            box.bind("<<ComboboxSelected>>", lambda e, idx=i: self._on_slot_choice(idx))
            box.pack(side="left", padx=3)
            self.slot_boxes.append(box)
            if i < 2:
                ttk.Label(top, text="·").pack(side="left")

        body = ttk.Frame(self.root, padding=(12, 0, 12, 8))
        body.pack(fill="both", expand=True)

        left = ttk.LabelFrame(body, text="预览（Kindle 上的样子）", padding=8)
        left.pack(side="left", fill="both", expand=True)
        self.preview_label = ttk.Label(left, background="#dddddd", anchor="center")
        self.preview_label.pack(fill="both", expand=True)
        self.preview_label.bind("<Configure>", self._on_preview_resize)

        right = ttk.LabelFrame(body, text="这一格的设置", padding=10, width=300)
        right.pack(side="right", fill="y", padx=(12, 0))
        right.pack_propagate(False)

        self.slot_tabs = ttk.Frame(right)
        self.slot_tabs.pack(fill="x", pady=(0, 8))
        self.tab_buttons = []
        for i, title in enumerate(SLOT_TITLES):
            b = ttk.Button(self.slot_tabs, text=title, width=8,
                           command=lambda idx=i: self._select_slot(idx))
            b.pack(side="left", padx=(0, 4))
            self.tab_buttons.append(b)

        self.slot_hint = ttk.Label(right, text="", foreground="#666", wraplength=270)
        self.slot_hint.pack(fill="x", pady=(0, 6))

        self.editor_holder = ttk.Frame(right)
        self.editor_holder.pack(fill="both", expand=True)
        self.editor_text = tk.Text(self.editor_holder, wrap="word", height=12,
                                   font=("Microsoft YaHei UI", 10), relief="solid",
                                   borderwidth=1)
        self.editor_scroll = ttk.Scrollbar(self.editor_holder, command=self.editor_text.yview)
        self.editor_text.configure(yscrollcommand=self.editor_scroll.set)
        self.empty_hint = ttk.Label(self.editor_holder, text="", foreground="#888",
                                    wraplength=250, justify="left")
        self.sched_box = ttk.Frame(self.editor_holder)
        self.sched_status = ttk.Label(self.sched_box, text="", foreground="#555",
                                      wraplength=250, justify="left")
        self.sched_status.pack(fill="x", pady=(0, 8))
        ttk.Button(self.sched_box, text="选择 .ics 导入课表",
                   command=self._import_ics).pack(fill="x")
        self.sched_msg = ttk.Label(self.sched_box, text="", foreground="#1a7f37",
                                   wraplength=250, justify="left")
        self.sched_msg.pack(fill="x", pady=(8, 0))
        self._show_editor(False)

        bottom = ttk.Frame(self.root, padding=(12, 0, 12, 12))
        bottom.pack(fill="x")
        self.status = ttk.Label(bottom, text="", foreground="#555")
        self.status.pack(side="left")
        ttk.Button(bottom, text="保存并生效", command=self.save).pack(side="right")
        ttk.Button(bottom, text="重新预览", command=self.refresh_preview).pack(side="right", padx=6)

    def _slot_module(self, idx):
        right = self.cfg.get("right") or []
        if idx < len(right):
            return (right[idx] or {}).get("module") or RIGHT_CHOICES[idx]
        return RIGHT_CHOICES[idx]

    def _show_editor(self, on):
        self.sched_box.pack_forget()
        if on:
            self.empty_hint.pack_forget()
            self.editor_text.pack(side="left", fill="both", expand=True)
            self.editor_scroll.pack(side="right", fill="y")
        else:
            self.editor_text.pack_forget()
            self.editor_scroll.pack_forget()
            self.empty_hint.pack(fill="both", expand=True, pady=20)

    def _show_sched(self, on):
        if on:
            self.editor_text.pack_forget()
            self.editor_scroll.pack_forget()
            self.empty_hint.pack_forget()
            self.sched_box.pack(fill="both", expand=True, pady=6)
        else:
            self.sched_box.pack_forget()

    def _sched_status_text(self):
        try:
            st = board.schedule_status()
        except Exception as exc:  # noqa: BLE001
            return "读取课表失败：%s" % exc
        if not st.get("exists"):
            return "还没导入课表，去 WakeUp 里导出 .ics 再选进来。"
        return "已载入 %d 条事件 · %d 门课 · 本周 %d 节" % (
            st.get("events", 0), len(st.get("courses") or []), st.get("this_week", 0))

    def _import_ics(self):
        path = filedialog.askopenfilename(
            title="选择 WakeUp 导出的课表",
            filetypes=[("日历文件", "*.ics"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
            st = board.save_schedule_ics(raw.decode("utf-8-sig", "replace"))
        except Exception as exc:  # noqa: BLE001
            self.sched_msg.configure(text="导入失败：%s" % exc, foreground="#b42318")
            return
        self.sched_msg.configure(
            text="导入成功：%d 条事件、%d 门课" % (st["events"], len(st["courses"])),
            foreground="#1a7f37")
        self.sched_status.configure(text=self._sched_status_text())
        self.refresh_preview()

    # ---------- slots ----------
    def _load_slot_widgets(self):
        for i, box in enumerate(self.slot_boxes):
            box.set(MODULE_LABELS.get(self._slot_module(i), self._slot_module(i)))
        self._select_slot(self.current_slot)

    def _on_slot_choice(self, idx):
        label = self.slot_boxes[idx].get()
        mod = next((m for m, lb in MODULE_LABELS.items() if lb == label), "token")
        right = self.cfg.setdefault("right", [])
        while len(right) < 3:
            right.append({})
        right[idx] = dict(right[idx] or {})
        right[idx]["module"] = mod
        self._select_slot(idx)
        self.refresh_preview()

    def _select_slot(self, idx):
        self.current_slot = idx
        for i, b in enumerate(self.tab_buttons):
            b.state(["pressed"] if i == idx else ["!pressed"])
        mod = self._slot_module(idx)
        label = MODULE_LABELS.get(mod, mod)
        self.slot_hint.configure(text="%s：%s" % (SLOT_TITLES[idx], label))
        self.editor_text.delete("1.0", "end")
        self._show_sched(False)
        if mod == "stock":
            codes = (self.cfg.get("stock") or {}).get("codes") or []
            self.editor_text.insert("1.0", "\n".join(codes))
            self._show_editor(True)
            self.slot_hint.configure(text="%s：股票（每行一个代码，如 sh600519）" % SLOT_TITLES[idx])
        elif mod == "todo":
            self.editor_text.insert("1.0", "\n".join(str(t) for t in (self.cfg.get("todo") or [])))
            self._show_editor(True)
            self.slot_hint.configure(text="%s：待办（每行一条）" % SLOT_TITLES[idx])
        elif mod == "sticky":
            self.editor_text.insert("1.0", str(self.cfg.get("sticky") or ""))
            self._show_editor(True)
            self.slot_hint.configure(text="%s：便签（想写什么写什么）" % SLOT_TITLES[idx])
        elif mod == "nextclass":
            self.sched_status.configure(text=self._sched_status_text())
            self.sched_msg.configure(text="")
            self._show_sched(True)
            self.slot_hint.configure(text="%s：课程显示（在这里导入课表）" % SLOT_TITLES[idx])
        else:
            self._show_editor(False)
            self.empty_hint.configure(text="「%s」不用设置，\n在上面换个模块就行。" % label)
            self.slot_hint.configure(text="%s：%s" % (SLOT_TITLES[idx], label))

    # ---------- preview ----------
    def _on_preview_resize(self, _event=None):
        if self._resize_job:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(120, self._fit_preview)

    def _fit_preview(self):
        self._resize_job = None
        if self.preview_img is None:
            return
        w = max(200, self.preview_label.winfo_width() - 8)
        h = max(150, self.preview_label.winfo_height() - 8)
        scale = min(w / self.preview_img.width, h / self.preview_img.height)
        size = (max(1, int(self.preview_img.width * scale)),
                max(1, int(self.preview_img.height * scale)))
        self._photo = ImageTk.PhotoImage(self.preview_img.resize(size, Image.LANCZOS))
        self.preview_label.configure(image=self._photo)

    def refresh_preview(self):
        self.status.configure(text="正在渲染…")
        self.root.update_idletasks()
        restore = board._zpix_ctx()
        try:
            img = board.render_board(self.cfg)
        except Exception as exc:  # noqa: BLE001
            self.status.configure(text="渲染失败：%s" % exc)
            return
        finally:
            restore()
        self.preview_img = img
        self._fit_preview()
        self.status.configure(text="预览已更新 · 保存后 Kindle 30 秒内自动刷新")

    # ---------- save ----------
    def save(self):
        mod = self._slot_module(self.current_slot)
        text = self.editor_text.get("1.0", "end-1c")
        if mod == "stock":
            codes = [c.strip() for c in text.replace(",", "\n").split("\n") if c.strip()]
            self.cfg.setdefault("stock", {})["codes"] = codes
        elif mod == "todo":
            self.cfg["todo"] = [t.strip() for t in text.split("\n") if t.strip()]
        elif mod == "sticky":
            self.cfg["sticky"] = text.strip()
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
                json.dump(self.cfg, fh, ensure_ascii=False, indent=2)
        except OSError as exc:
            messagebox.showerror("保存失败", str(exc))
            return
        note = "已保存到 board.config.json"
        # 正在跑的 board.py 可能不是这个文件夹里的那份：直接 POST 给它，改完立刻生效
        try:
            payload = json.dumps(self.cfg, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                "http://127.0.0.1:8088/api/config",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2) as resp:
                if resp.status != 200:
                    raise OSError("HTTP %s" % resp.status)
            note += "，并已通知正在运行的看板"
        except Exception:  # noqa: BLE001
            note += "；没连上正在跑的 board.py（先双击启动看板.bat 再保存就会自动同步）"
        self.refresh_preview()
        self.status.configure(text=note + " · Kindle 30 秒内自动刷新")


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
