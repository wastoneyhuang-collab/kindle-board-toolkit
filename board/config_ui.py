"""Kindle 看板 · 统一控制台（tkinter）

集成了：
1. 看板服务一键启停、实时状态与局域网地址显示
2. 一键同步电脑局域网地址到 Kindle（替代分散的 sync-address.bat）
3. 左侧实时 800x600 预览 + 右侧模块化配置（含 Token 数据源提示、每日语录编辑与可选 DeepSeek AI 语录生成）
"""

import importlib.util
import json
import os
import sys
import threading
import tkinter as tk
import webbrowser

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

# 兼容两种目录结构：1) 与 board.py 同目录；2) 桌面精简版（KindleBoard.exe 在顶层，运行文件在 core/）
if os.path.isfile(os.path.join(APP_DIR, "board.py")):
    BOARD_DIR = APP_DIR
elif os.path.isfile(os.path.join(APP_DIR, "core", "board.py")):
    BOARD_DIR = os.path.join(APP_DIR, "core")
else:
    raise SystemExit("找不到 board.py，请确认它位于程序同目录或 core/ 子目录中：\n%s" % APP_DIR)

for _p in (BOARD_DIR, APP_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_board_path = os.path.join(BOARD_DIR, "board.py")
_spec = importlib.util.spec_from_file_location("board", _board_path)
board = importlib.util.module_from_spec(_spec)
sys.modules["board"] = board
_spec.loader.exec_module(board)

import kindle_sync  # noqa: E402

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
    "countdown": "重要倒数日",
    "music": "正在播放",
    "news": "科技简讯",
    "frame": "墨水屏小相框",
}
# 时钟、天气固定在左边，日历点时钟进去看，右边只放内容模块
RIGHT_CHOICES = ["token", "perf", "stock", "nextclass", "todo", "sticky", "note",
                 "countdown", "music", "news", "frame"]

SLOT_KEYS = ["r1", "r2", "r3"]
SLOT_TITLES = ["右上格", "右中格", "右下格"]


class App:
    def __init__(self, root):
        self.root = root
        root.title("Kindle 看板 · 控制台")
        root.configure(bg="#f4f4f4")
        root.minsize(1060, 720)

        self.cfg = board.load_config()
        self.current_slot = 0
        self.preview_img = None
        self._photo = None
        self._resize_job = None
        self._server_running = False

        self._build_ui()
        self._load_slot_widgets()
        self._poll_service_status()
        self.refresh_preview()

    # ---------- UI ----------
    def _build_ui(self):
        # 1. 顶部服务与设备控制条
        ctrl = ttk.LabelFrame(self.root, text="服务与设备连接", padding=(10, 6))
        ctrl.pack(fill="x", padx=12, pady=(10, 4))

        self.srv_badge = ttk.Label(ctrl, text="○ 检测服务中…", foreground="#666",
                                   font=("Microsoft YaHei UI", 9, "bold"))
        self.srv_badge.pack(side="left", padx=(0, 12))

        self.lan_label = ttk.Label(ctrl, text="局域网地址：检测中…", foreground="#444")
        self.lan_label.pack(side="left", padx=(0, 14))

        self.btn_toggle_srv = ttk.Button(ctrl, text="启动服务", width=10, command=self._toggle_server)
        self.btn_toggle_srv.pack(side="left", padx=3)

        ttk.Button(ctrl, text="有线/无线连接同步", command=self._sync_kindle).pack(side="left", padx=3)
        ttk.Button(ctrl, text="浏览器预览", command=self._open_browser_preview).pack(side="left", padx=3)

        # 2. 布局栏
        top = ttk.Frame(self.root, padding=(12, 6))
        top.pack(fill="x")

        ttk.Label(top, text="左上有：").pack(side="left")
        ttk.Label(top, text="时钟（点开是日历）", foreground="#666").pack(side="left", padx=(0, 12))
        ttk.Label(top, text="左下是：").pack(side="left")
        ttk.Label(top, text="天气", foreground="#666").pack(side="left", padx=(0, 14))

        ttk.Label(top, text="右边三格：").pack(side="left")
        self.slot_boxes = []
        for i in range(3):
            box = ttk.Combobox(top, width=14, state="readonly",
                               values=[MODULE_LABELS[m] for m in RIGHT_CHOICES])
            box.bind("<<ComboboxSelected>>", lambda e, idx=i: self._on_slot_choice(idx))
            box.pack(side="left", padx=3)
            self.slot_boxes.append(box)
            if i < 2:
                ttk.Label(top, text="·").pack(side="left")

        # 3. 主体：左预览 + 右配置
        body = ttk.Frame(self.root, padding=(12, 0, 12, 8))
        body.pack(fill="both", expand=True)

        left = ttk.LabelFrame(body, text="预览（Kindle 800×600 实际效果）", padding=8)
        left.pack(side="left", fill="both", expand=True)
        self.preview_label = ttk.Label(left, background="#dddddd", anchor="center")
        self.preview_label.pack(fill="both", expand=True)
        self.preview_label.bind("<Configure>", self._on_preview_resize)

        right = ttk.LabelFrame(body, text="当前模块设置", padding=10, width=340)
        right.pack(side="right", fill="y", padx=(12, 0))
        right.pack_propagate(False)

        self.slot_tabs = ttk.Frame(right)
        self.slot_tabs.pack(fill="x", pady=(0, 8))
        self.tab_buttons = []
        for i, title in enumerate(SLOT_TITLES):
            b = ttk.Button(self.slot_tabs, text=title, width=9,
                           command=lambda idx=i: self._select_slot(idx))
            b.pack(side="left", padx=(0, 4))
            self.tab_buttons.append(b)

        self.slot_hint = ttk.Label(right, text="", foreground="#444", wraplength=310)
        self.slot_hint.pack(fill="x", pady=(0, 6))

        self.editor_holder = ttk.Frame(right)
        self.editor_holder.pack(fill="both", expand=True)

        # 3a. 通用文本编辑器（股票/待办/便签）
        self.text_box = ttk.Frame(self.editor_holder)
        self.editor_text = tk.Text(self.text_box, wrap="word", height=12,
                                   font=("Microsoft YaHei UI", 10), relief="solid",
                                   borderwidth=1)
        self.editor_scroll = ttk.Scrollbar(self.text_box, command=self.editor_text.yview)
        self.editor_text.configure(yscrollcommand=self.editor_scroll.set)
        self.editor_text.pack(side="left", fill="both", expand=True)
        self.editor_scroll.pack(side="right", fill="y")

        # 3b. 提示卡片（性能 / Token 数据源说明）
        self.empty_hint = ttk.Label(self.editor_holder, text="", foreground="#555",
                                    wraplength=305, justify="left")

        # 3c. 课表导入面板
        self.sched_box = ttk.Frame(self.editor_holder)
        self.sched_status = ttk.Label(self.sched_box, text="", foreground="#555",
                                      wraplength=300, justify="left")
        self.sched_status.pack(fill="x", pady=(0, 8))
        ttk.Button(self.sched_box, text="选择 .ics 导入课表",
                   command=self._import_ics).pack(fill="x")
        self.sched_msg = ttk.Label(self.sched_box, text="", foreground="#1a7f37",
                                   wraplength=300, justify="left")
        self.sched_msg.pack(fill="x", pady=(8, 0))

        # 3d. 每日语录 + 可选内置 AI 生成面板
        self.note_box = ttk.Frame(self.editor_holder)
        ttk.Label(self.note_box, text="当前展示语录（note.txt）：", foreground="#444").pack(anchor="w")
        self.note_text = tk.Text(self.note_box, wrap="word", height=4,
                                 font=("Microsoft YaHei UI", 10), relief="solid", borderwidth=1)
        self.note_text.pack(fill="x", pady=(2, 6))

        note_btns = ttk.Frame(self.note_box)
        note_btns.pack(fill="x", pady=(0, 6))
        ttk.Button(note_btns, text="从本地语录池换一句", command=self._roll_local_note).pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.btn_ai_gen = ttk.Button(note_btns, text="立即 AI 生成一句", command=self._gen_ai_note)
        self.btn_ai_gen.pack(side="left", expand=True, fill="x")

        photo_btns = ttk.Frame(self.note_box)
        photo_btns.pack(fill="x", pady=(0, 8))
        ttk.Button(photo_btns, text="更换右下角配图", command=self._pick_custom_photo).pack(side="left", expand=True, fill="x", padx=(0, 4))
        ttk.Button(photo_btns, text="恢复默认配图", command=self._reset_default_photo).pack(side="left", expand=True, fill="x")

        ttk.Separator(self.note_box, orient="horizontal").pack(fill="x", pady=4)
        self.ai_enabled_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            self.note_box,
            text="启用内置 AI 自动生成（无需依赖外部 dsh）",
            variable=self.ai_enabled_var,
        ).pack(anchor="w", pady=(2, 4))

        ai_form = ttk.Frame(self.note_box)
        ai_form.pack(fill="x")
        ttk.Label(ai_form, text="API Base:").grid(row=0, column=0, sticky="w", pady=2)
        self.ai_base_var = tk.StringVar()
        ttk.Entry(ai_form, textvariable=self.ai_base_var).grid(row=0, column=1, sticky="ew", padx=(4, 0), pady=2)

        ttk.Label(ai_form, text="Model:").grid(row=1, column=0, sticky="w", pady=2)
        self.ai_model_var = tk.StringVar()
        ttk.Entry(ai_form, textvariable=self.ai_model_var).grid(row=1, column=1, sticky="ew", padx=(4, 0), pady=2)

        ttk.Label(ai_form, text="API Key:").grid(row=2, column=0, sticky="w", pady=2)
        self.ai_key_var = tk.StringVar()
        ttk.Entry(ai_form, textvariable=self.ai_key_var, show="*").grid(row=2, column=1, sticky="ew", padx=(4, 0), pady=2)
        ai_form.columnconfigure(1, weight=1)

        self.note_msg = ttk.Label(
            self.note_box,
            text="说明：支持手动编辑、本地语录池、外部 dsh 定时写入，或填入 DeepSeek / OpenAI 兼容 Key 自动生成（仅存于本地配置，不会上传 Git）。",
            foreground="#666",
            wraplength=305,
            justify="left",
        )
        self.note_msg.pack(fill="x", pady=(6, 0))

        # 4. 底部操作栏
        bottom = ttk.Frame(self.root, padding=(12, 0, 12, 12))
        bottom.pack(fill="x")
        self.status = ttk.Label(bottom, text="", foreground="#555")
        self.status.pack(side="left")
        ttk.Button(bottom, text="保存并生效", command=self.save).pack(side="right")
        ttk.Button(bottom, text="重新预览", command=self.refresh_preview).pack(side="right", padx=6)

    # ---------- service & device ----------
    def _poll_service_status(self):
        running = kindle_sync.is_server_running(8088)
        self._server_running = running
        ip, iface = kindle_sync.detect_lan_ip()
        if running:
            self.srv_badge.configure(text="● 服务运行中 (:8088)", foreground="#1a7f37")
            self.btn_toggle_srv.configure(text="停止服务")
        else:
            self.srv_badge.configure(text="○ 服务未启动", foreground="#b42318")
            self.btn_toggle_srv.configure(text="启动服务")
        if ip:
            self.lan_label.configure(text=f"本机地址：http://{ip}:8088（{iface}）")
        else:
            self.lan_label.configure(text="本机地址：未检测到局域网连接")
        self.root.after(4000, self._poll_service_status)

    def _toggle_server(self):
        if self._server_running:
            ok, msg = kindle_sync.stop_server(8088)
        else:
            self.status.configure(text="正在启动看板服务…")
            self.root.update_idletasks()
            ok, msg = kindle_sync.start_server(BOARD_DIR, 8088)
        self.status.configure(text=msg)
        if not ok:
            messagebox.showwarning("服务操作提示", msg)
        self._poll_service_status()

    def _sync_kindle(self):
        res = kindle_sync.sync_address_to_kindle(BOARD_DIR, 8088)
        if res["ok"]:
            self.status.configure(text="已通过 USB 有线同步地址到 Kindle：" + (res["url"] or ""))
            messagebox.showinfo("有线同步成功", res["message"])
        elif res.get("wireless_ready"):
            self.status.configure(text="未插线 · 已就绪无线自动发现（UDP :8089）")
            messagebox.showinfo("无线模式就绪", res["message"])
        else:
            self.status.configure(text="同步未完成，请检查网络或 USB 连接")
            messagebox.showwarning("连接提示", res["message"])

    def _open_browser_preview(self):
        if not self._server_running:
            ok, msg = kindle_sync.start_server(BOARD_DIR, 8088)
            if not ok:
                messagebox.showwarning("无法打开预览", "看板服务未启动：" + msg)
                return
        webbrowser.open("http://127.0.0.1:8088/board")

    # ---------- panels ----------
    def _hide_all_panels(self):
        self.text_box.pack_forget()
        self.empty_hint.pack_forget()
        self.sched_box.pack_forget()
        self.note_box.pack_forget()

    def _slot_module(self, idx):
        right = self.cfg.get("right") or []
        if idx < len(right):
            return (right[idx] or {}).get("module") or RIGHT_CHOICES[idx]
        return RIGHT_CHOICES[idx]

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

    # ---------- note & AI ----------
    def _load_note_panel(self):
        cur_note, _ = board.read_note()
        self.note_text.delete("1.0", "end")
        self.note_text.insert("1.0", cur_note)
        ai = self.cfg.get("ai_note") if isinstance(self.cfg.get("ai_note"), dict) else {}
        self.ai_enabled_var.set(bool(ai.get("enabled")))
        self.ai_base_var.set(ai.get("api_base") or "https://api.deepseek.com/v1")
        self.ai_model_var.set(ai.get("model") or "deepseek-chat")
        self.ai_key_var.set(ai.get("api_key") or "")

    def _collect_note_panel(self):
        new_note = self.note_text.get("1.0", "end-1c").strip()
        if new_note:
            try:
                with open(board.NOTE_FILE, "w", encoding="utf-8") as fh:
                    fh.write(new_note)
            except OSError:
                pass
        ai = dict(self.cfg.get("ai_note") or {})
        ai["enabled"] = bool(self.ai_enabled_var.get())
        ai["api_base"] = self.ai_base_var.get().strip() or "https://api.deepseek.com/v1"
        ai["model"] = self.ai_model_var.get().strip() or "deepseek-chat"
        ai["api_key"] = self.ai_key_var.get().strip()
        self.cfg["ai_note"] = ai

    def _roll_local_note(self):
        pick = board.refresh_note(force_ai=False)
        if pick:
            self.note_text.delete("1.0", "end")
            self.note_text.insert("1.0", pick)
            self.note_msg.configure(text="已换一句语录并写入 note.txt", foreground="#1a7f37")
            self.refresh_preview()

    def _pick_custom_photo(self):
        path = filedialog.askopenfilename(
            title="选择右下角自定义配图（自动居中裁为正方形）",
            filetypes=[("图片文件", "*.png *.jpg *.jpeg *.webp"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            raw = Image.open(path).convert("RGBA")
            im = Image.new("RGB", raw.size, (255, 255, 255))
            im.paste(raw, mask=raw.split()[3])
            w, h = im.size
            side = min(w, h)
            im = im.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
            im = im.resize((160, 160), Image.LANCZOS)
            dst = os.path.join(BOARD_DIR, "photo.png")
            im.save(dst, format="PNG", optimize=True)
            self.note_msg.configure(text="已更换自定义配图（photo.png），Kindle 将自动刷新", foreground="#1a7f37")
            self.refresh_preview()
        except Exception as exc:  # noqa: BLE001
            self.note_msg.configure(text="配图导入失败：%s" % exc, foreground="#b42318")

    def _reset_default_photo(self):
        removed = False
        for name in ("photo.png", "photo.jpg", "photo.jpeg", "photo.webp"):
            p = os.path.join(BOARD_DIR, name)
            if os.path.isfile(p):
                try:
                    os.remove(p)
                    removed = True
                except OSError:
                    pass
        msg = "已恢复默认配图" if removed else "当前已经是默认配图"
        self.note_msg.configure(text=msg, foreground="#1a7f37")
        self.refresh_preview()

    def _gen_ai_note(self):
        self._collect_note_panel()
        self.btn_ai_gen.configure(state="disabled")
        self.note_msg.configure(text="正在调用 AI 生成语录…", foreground="#555")

        def worker():
            text, err = board.generate_ai_note(self.cfg)
            def done():
                self.btn_ai_gen.configure(state="normal")
                if text:
                    try:
                        with open(board.NOTE_FILE, "w", encoding="utf-8") as fh:
                            fh.write(text)
                    except OSError:
                        pass
                    self.note_text.delete("1.0", "end")
                    self.note_text.insert("1.0", text)
                    self.note_msg.configure(text="AI 生成成功并已写入 note.txt", foreground="#1a7f37")
                    self.refresh_preview()
                else:
                    self.note_msg.configure(text="AI 生成失败：%s" % (err or "未知错误"), foreground="#b42318")
            self.root.after(0, done)

        threading.Thread(target=worker, daemon=True).start()

    # ---------- slots ----------
    def _load_slot_widgets(self):
        for i, box in enumerate(self.slot_boxes):
            box.set(MODULE_LABELS.get(self._slot_module(i), self._slot_module(i)))
        self._select_slot(self.current_slot)

    def _on_slot_choice(self, idx):
        label = self.slot_boxes[idx].get()
        mod = next((m for m, lb in MODULE_LABELS.items() if lb == label), "perf")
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
        self.editor_text.delete("1.0", "end")
        self._hide_all_panels()

        if mod == "stock":
            codes = (self.cfg.get("stock") or {}).get("codes") or []
            self.editor_text.insert("1.0", "\n".join(codes))
            self.text_box.pack(fill="both", expand=True)
            self.slot_hint.configure(text="%s：股票（每行一个代码，如 sh600519）" % SLOT_TITLES[idx])
        elif mod == "todo":
            self.editor_text.insert("1.0", "\n".join(str(t) for t in (self.cfg.get("todo") or [])))
            self.text_box.pack(fill="both", expand=True)
            self.slot_hint.configure(text="%s：待办（每行一条）" % SLOT_TITLES[idx])
        elif mod == "sticky":
            self.editor_text.insert("1.0", str(self.cfg.get("sticky") or ""))
            self.text_box.pack(fill="both", expand=True)
            self.slot_hint.configure(text="%s：便签（想写什么写什么）" % SLOT_TITLES[idx])
        elif mod == "nextclass":
            self.sched_status.configure(text=self._sched_status_text())
            self.sched_msg.configure(text="")
            self.sched_box.pack(fill="both", expand=True, pady=6)
            self.slot_hint.configure(text="%s：课程显示（在这里导入 .ics 课表）" % SLOT_TITLES[idx])
        elif mod == "note":
            self._load_note_panel()
            self.note_box.pack(fill="both", expand=True, pady=4)
            self.slot_hint.configure(text="%s：每日语录（支持手动 / 本地池 / AI 生成）" % SLOT_TITLES[idx])
        elif mod == "countdown":
            cd = self.cfg.get("countdown") if isinstance(self.cfg.get("countdown"), dict) else {}
            self.editor_text.insert("1.0", "%s\n%s" % (cd.get("title") or "寒假放假", cd.get("date") or "2027-01-15"))
            self.text_box.pack(fill="both", expand=True)
            self.slot_hint.configure(text="%s：重要倒数日（第1行写标题，第2行写 YYYY-MM-DD）" % SLOT_TITLES[idx])
        elif mod == "news":
            nc = self.cfg.get("news") if isinstance(self.cfg.get("news"), dict) else {}
            self.editor_text.insert("1.0", nc.get("source") or "tech")
            self.text_box.pack(fill="both", expand=True)
            self.slot_hint.configure(text="%s：科技简讯（填 tech 为 IT之家/少数派 RSS，填 github 为 GitHub Trending）" % SLOT_TITLES[idx])
        elif mod == "music":
            self.empty_hint.configure(text="「正在播放」自动读取 Windows 当前媒体播放状态（网易云/QQ音乐/Spotify/浏览器）。\n\n在 Kindle 上点按此区域可直接切换 播放 / 暂停。")
            self.empty_hint.pack(fill="both", expand=True, pady=16)
            self.slot_hint.configure(text="%s：正在播放（点击切换播放/暂停）" % SLOT_TITLES[idx])
        elif mod == "frame":
            self.empty_hint.configure(text="「墨水屏小相框」自动对图片做 Floyd-Steinberg 1-bit 黑白像素抖动。\n\n可在手机 App「语录与配图」页上传相框照片，或将图片命名为 frame.png 放入核心目录。")
            self.empty_hint.pack(fill="both", expand=True, pady=16)
            self.slot_hint.configure(text="%s：墨水屏小相框" % SLOT_TITLES[idx])
        elif mod == "token":
            has_usage = os.path.isfile(board.USAGE_JSON)
            state_line = "状态：已检测到 usage.json，数据可正常显示。" if has_usage else "状态：未检测到 usage.json（看板上会显示提示文案）。"
            self.empty_hint.configure(
                text=(
                    f"{state_line}\n\n"
                    "说明：本模块用于展示近 7 天 API / Token 消费统计，需配合外部工具（如 dsh）定期导出 usage.json 到 board/ 目录。\n\n"
                    "如果你没有使用外部用量统计工具，可以直接在上方下拉框切换为「性能」「课程显示」「待办」或「便签」。"
                )
            )
            self.empty_hint.pack(fill="both", expand=True, pady=12)
            self.slot_hint.configure(text="%s：%s（外部数据源模块）" % (SLOT_TITLES[idx], label))
        else:
            self.empty_hint.configure(text="「%s」自动采集本机 CPU / 内存 / 网络数据，无需额外配置。" % label)
            self.empty_hint.pack(fill="both", expand=True, pady=16)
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
        elif mod == "countdown":
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            self.cfg["countdown"] = {
                "title": lines[0] if len(lines) >= 1 else "目标倒数",
                "date": lines[1] if len(lines) >= 2 else "",
            }
        elif mod == "news":
            src = text.strip().lower()
            self.cfg["news"] = {"source": "github" if src == "github" else "tech"}
        elif mod == "note":
            self._collect_note_panel()

        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
                json.dump(self.cfg, fh, ensure_ascii=False, indent=2)
        except OSError as exc:
            messagebox.showerror("保存失败", str(exc))
            return
        note = "已保存到 board.config.json"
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
            note += "（看板服务未运行，可点击顶部「启动服务」）"
        self.refresh_preview()
        self.status.configure(text=note + " · Kindle 30 秒内自动刷新")


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
