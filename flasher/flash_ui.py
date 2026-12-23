# -*- coding: utf-8 -*-
"""Kindle Flasher - Desktop utility for Kindle KT4 (5.18.1)."""

import ctypes
import os
import sys
import threading
import tkinter as tk
import zipfile
from tkinter import messagebox, ttk

APP_DIR = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
           else os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import flash_core as fc  # noqa: E402

KO_NAME = "koreader-kindlehf-v2026.07.1.zip"


def _writable(path):
    try:
        probe = os.path.join(path, ".kindleflash-write-test")
        with open(probe, "wb") as f:
            f.write(b"x")
        os.remove(probe)
        return True
    except OSError:
        return False


def pick_base():
    if _writable(APP_DIR):
        return APP_DIR
    base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "KindleFlash")
    os.makedirs(base, exist_ok=True)
    return base


def ensure_resources(base, jb):
    need = [os.path.join(jb, "jb-offline.so"), os.path.join(jb, "jb.sh"),
            os.path.join(jb, "spidercat-offline.azw3"), os.path.join(jb, KO_NAME)]
    plugin = os.path.join(jb, "board.koplugin")
    have_core = all(os.path.exists(p) for p in need)
    if getattr(sys, "frozen", False):
        zpath = os.path.join(getattr(sys, "_MEIPASS", ""), "res.zip")
    else:
        zpath = os.path.join(base, "res.zip")
    if not os.path.exists(zpath):
        return have_core and os.path.isdir(plugin)
    os.makedirs(jb, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        if not have_core:
            z.extractall(jb)
        else:
            for n in z.namelist():
                if n.startswith("board.koplugin/"):
                    z.extract(n, jb)
    return (all(os.path.exists(p) for p in need)
            and (os.path.isdir(os.path.join(jb, "board.koplugin"))
                 or os.path.isdir(os.path.join(base, "board.koplugin"))))


BASE = pick_base()
JB = os.path.join(BASE, "jailbreak")
resources_ok = ensure_resources(BASE, JB)
fc.BASE = BASE
fc.JB_DIR = JB
fc.KO_ZIP = os.path.join(JB, KO_NAME)
fc.LOG_FILE = os.path.join(BASE, "flash.log")
fc.SRC = {
    "jbso": {"src": os.path.join(JB, "jb-offline.so"), "dst": "jb.so", "size": 6004},
    "jbsh": {"src": os.path.join(JB, "jb.sh"), "dst": "jb.sh", "size": 5299364},
    "book": {"src": os.path.join(JB, "spidercat-offline.azw3"),
             "dst": os.path.join("documents", "spidercat.azw3"), "size": 484178},
}

# Win11 minimal light palette
BG = "#f3f3f3"
SURFACE = "#ffffff"
BORDER = "#e5e5e5"
BTN_BG = "#fbfbfb"
BTN_HOVER = "#f0f0f0"
BTN_BORDER = "#d1d1d1"
ACCENT = "#0067c0"
ACCENT_HOVER = "#005a9e"
INK = "#1a1a1a"
MUTED = "#616161"
OK_FG = "#0f7b0f"
ERR_FG = "#c42b1c"
WARN_FG = "#9d5d00"
LOG_BG = "#fafafa"

UI_FONT = "Microsoft YaHei UI"
MONO_FONT = "Consolas"


class App(object):
    def __init__(self, root):
        self.root = root
        self.busy = False
        self.last_log = None
        root.title("Kindle Flasher")
        root.geometry("760x580")
        root.minsize(700, 520)
        root.configure(bg=BG)
        self._build()
        self.tick()

    # ---------- UI Helpers ----------
    def _panel(self, parent, pady=(0, 10), expand=False):
        f = tk.Frame(parent, bg=SURFACE, highlightthickness=1,
                     highlightbackground=BORDER)
        f.pack(fill="both" if expand else "x", expand=expand, padx=16, pady=pady)
        return f

    def _btn(self, parent, text, cmd, accent=False, subtle=False, side="left", padx=(0, 8)):
        bg = ACCENT if accent else (BG if subtle else BTN_BG)
        fg = "#ffffff" if accent else INK
        abg = ACCENT_HOVER if accent else BTN_HOVER
        b = tk.Button(
            parent,
            text=text,
            command=cmd,
            relief="flat",
            bd=0,
            cursor="hand2",
            font=(UI_FONT, 9, "bold") if accent else (UI_FONT, 9),
            padx=14 if not subtle else 10,
            pady=6 if not subtle else 4,
            bg=bg,
            fg=fg,
            activebackground=abg,
            activeforeground=fg,
            disabledforeground="#a0a0a0",
            highlightthickness=1,
            highlightbackground=ACCENT if accent else BTN_BORDER,
        )
        b.pack(side=side, padx=padx)
        return b

    # ---------- Layout ----------
    def _build(self):
        # Header
        head = tk.Frame(self.root, bg=BG)
        head.pack(fill="x", padx=16, pady=(14, 10))

        left_h = tk.Frame(head, bg=BG)
        left_h.pack(side="left")
        tk.Label(left_h, text="Kindle Flasher", bg=BG, fg=INK,
                 font=(UI_FONT, 14, "bold")).pack(side="left")
        tk.Label(left_h, text="KT4 / 5.18.1", bg=BG, fg=MUTED,
                 font=(MONO_FONT, 9)).pack(side="left", padx=(10, 0), pady=(3, 0))

        self._btn(head, "说明文档", self.on_help, subtle=True, side="right", padx=(0, 0))

        # Device Status Strip
        dev_box = self._panel(self.root)
        dev_row = tk.Frame(dev_box, bg=SURFACE)
        dev_row.pack(fill="x", padx=14, pady=(10, 4))
        self.dev_dot = tk.Label(dev_row, text="●", bg=SURFACE, fg=MUTED,
                                font=(UI_FONT, 10))
        self.dev_dot.pack(side="left", padx=(0, 6))
        self.dev_label = tk.Label(dev_row, text="检测设备中...", bg=SURFACE, fg=INK,
                                  font=(UI_FONT, 10, "bold"), anchor="w")
        self.dev_label.pack(side="left")
        self.jb_badge = tk.Label(dev_row, text="", bg=SURFACE, fg=MUTED,
                                 font=(MONO_FONT, 9))
        self.jb_badge.pack(side="right")

        self.dev_sub = tk.Label(dev_box, text="", bg=SURFACE, fg=MUTED,
                                font=(MONO_FONT, 9), anchor="w")
        self.dev_sub.pack(fill="x", padx=14, pady=(0, 10))

        # Primary Workflow
        main_box = self._panel(self.root)
        tk.Label(main_box, text="主流程", bg=SURFACE, fg=MUTED,
                 font=(UI_FONT, 9)).pack(anchor="w", padx=14, pady=(10, 6))

        row_main = tk.Frame(main_box, bg=SURFACE)
        row_main.pack(fill="x", padx=14, pady=(0, 8))
        self.btn_start = self._btn(row_main, "1. 写入 JB", self.on_start, accent=True)
        self.btn_verify = self._btn(row_main, "2. 校验状态", self.on_verify)
        self.btn_ko = self._btn(row_main, "3. 安装 KOReader", self.on_ko)
        self.btn_board = self._btn(row_main, "4. 安装看板插件", self.on_board)

        sep = tk.Frame(main_box, bg=BORDER, height=1)
        sep.pack(fill="x", padx=14, pady=(2, 8))

        self.hint = tk.Label(main_box, text="连接 Kindle USB 存储后开始。", bg=SURFACE,
                             fg=MUTED, font=(UI_FONT, 9), wraplength=690,
                             justify="left", anchor="w")
        self.hint.pack(fill="x", padx=14, pady=(0, 10))

        # Maintenance Strip
        maint_box = self._panel(self.root)
        maint_row = tk.Frame(maint_box, bg=SURFACE)
        maint_row.pack(fill="x", padx=14, pady=9)
        tk.Label(maint_row, text="维护", bg=SURFACE, fg=MUTED,
                 font=(UI_FONT, 9)).pack(side="left", padx=(0, 12))
        self.btn_fill = self._btn(maint_row, "填盘防更新", self.on_fill, subtle=True)
        self.btn_cancel = self._btn(maint_row, "停止填盘", self.on_cancel, subtle=True)
        self.btn_unfill = self._btn(maint_row, "清理填盘", self.on_unfill, subtle=True)
        self.btn_repair = self._btn(maint_row, "修复重复入口", self.on_repair, subtle=True)
        self.btn_awake = self._btn(maint_row, "24h 亮屏脚本", self.on_keep_awake, subtle=True)

        # Log Output
        log_box = self._panel(self.root, pady=(0, 14), expand=True)
        tk.Label(log_box, text="输出日志", bg=SURFACE, fg=MUTED,
                 font=(UI_FONT, 9)).pack(anchor="w", padx=14, pady=(8, 4))
        wrap = tk.Frame(log_box, bg=LOG_BG, highlightthickness=1,
                        highlightbackground=BORDER)
        wrap.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        self.log = tk.Text(wrap, height=10, bg=LOG_BG, fg="#2b2b2b", relief="flat",
                           font=(MONO_FONT, 9), wrap="word", padx=10, pady=8)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.log.configure(state="disabled")

        if not resources_ok:
            fc.log("[WARN] jailbreak 资源目录不完整: %s" % JB)

    # ---------- Status Polling ----------
    def tick(self):
        try:
            st = fc.status()
            self.render(st)
        except Exception as exc:  # noqa: BLE001
            self.hint.configure(text="状态轮询异常: %s" % exc, fg=ERR_FG)
        self.root.after(1000, self.tick)

    def render(self, st):
        dev = st.get("device")
        fill = st.get("fill") or {}
        ko = st.get("ko") or {}
        files = st.get("files") or {}

        if dev:
            jb_ok = bool(st.get("jailbroken"))
            names = ("jbso", "jbsh", "book")
            ready = sum(
                1 for k in names
                if (files.get(k).get("ok") if isinstance(files.get(k), dict) else bool(files.get(k)))
            )
            self.dev_dot.configure(fg=OK_FG)
            self.dev_label.configure(text="%s %s" % (dev["drive"], dev["label"]), fg=INK)
            jb_txt = "JAILBROKEN" if jb_ok else "STOCK"
            if jb_ok and st.get("jailbroken_at"):
                jb_txt += " (%s)" % st["jailbroken_at"]
            self.jb_badge.configure(text=jb_txt, fg=OK_FG if jb_ok else MUTED)
            self.dev_sub.configure(
                text="Free %d / %d MB  |  Fillers %d MB  |  JB Files %d/3" % (
                    dev["free_mb"], dev["total_mb"], dev["fillers_mb"], ready),
                fg=MUTED,
            )
        else:
            self.dev_dot.configure(fg=ERR_FG)
            self.dev_label.configure(text="未检测到 Kindle", fg=INK)
            self.jb_badge.configure(text="OFFLINE", fg=MUTED)
            self.dev_sub.configure(text="请通过 USB 连接 Kindle 并确认已挂载为磁盘。", fg=MUTED)

        running = bool(fill.get("running")) or bool(ko.get("running")) or self.busy
        has_dev = bool(dev)
        self.btn_start.configure(state="normal" if (has_dev and not running) else "disabled")
        self.btn_fill.configure(state="normal" if (has_dev and not running) else "disabled")
        self.btn_cancel.configure(state="normal" if fill.get("running") else "disabled")
        self.btn_verify.configure(state="normal" if not self.busy else "disabled")
        self.btn_unfill.configure(
            state="normal" if (has_dev and dev["fillers_mb"] > 0 and not running) else "disabled")
        self.btn_ko.configure(
            state="normal" if (has_dev and st.get("jailbroken") and not running) else "disabled")
        self.btn_repair.configure(state="normal" if (has_dev and not running) else "disabled")
        self.btn_awake.configure(
            state="normal" if (has_dev and st.get("jailbroken") and not running) else "disabled")
        self.btn_board.configure(
            state="normal" if (has_dev and st.get("jailbroken")
                               and (ko.get("done") or st.get("board_installed")) and not running)
            else "disabled")

        if fill.get("running"):
            total = fill.get("total") or 0
            writ = fill.get("written") or 0
            eta = int(fill.get("eta") or 0)
            self._hint("填盘中 %d%% (%.0f / %.0f MB, %.1f MB/s, ETA ~%d min)" % (
                int(fill.get("percent") or 0), writ / 1048576.0, total / 1048576.0,
                float(fill.get("speed") or 0), max(1, eta // 60)), MUTED)
        elif ko.get("running"):
            self._hint("安装 KOReader %d%% - %s" % (
                int(ko.get("percent") or 0), ko.get("stage") or ""), MUTED)
        elif ko.get("error"):
            self._hint("KOReader 安装失败: %s" % ko["error"], ERR_FG)
        elif st.get("board_installed"):
            bd = st.get("board") or {}
            srv = (" (%s)" % bd["server"]) if bd.get("server") else ""
            self._hint("看板插件已安装%s。拔线后在书库打开 Kindle Board 即可。" % srv, OK_FG)
        elif ko.get("done"):
            self._hint("KOReader 已安装。可直接拔线使用，或继续点击「4. 安装看板插件」。", OK_FG)
        elif st.get("jailbroken"):
            self._hint("已检测到 JAILBROKEN.txt。如有填盘请先清理，随后安装 KOReader。", OK_FG)
        elif not has_dev and st.get("stage") == "ready":
            self._hint("已拔线。在 Kindle 书库打开 spidercat.azw3，等待自动重启后重新连接并校验。", INK)
        elif not has_dev:
            self._hint("等待设备接入。刷机期间保持 Kindle 飞行模式 / 关闭 Wi-Fi。", MUTED)
        elif st.get("stage") == "ready":
            self._hint("JB 文件已写入。请安全弹出并拔线，在 Kindle 书库打开 spidercat.azw3 触发越狱。", WARN_FG)
        elif st.get("stage") == "failed":
            self._hint("未通过校验：请确认已运行 spidercat.azw3 并完成重启，再重新校验。", ERR_FG)
        else:
            self._hint("设备就绪。点击「1. 写入 JB」开始，防更新填盘可在下方维护区按需执行。", MUTED)

        logs = st.get("log") or []
        if logs != self.last_log:
            self.last_log = list(logs)
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            self.log.insert("end", "\n".join(logs) if logs else "Ready.")
            self.log.see("end")
            self.log.configure(state="disabled")

    def _hint(self, text, color):
        self.hint.configure(text=text, fg=color)

    # ---------- Actions ----------
    def _run(self, fn, name):
        if self.busy:
            return
        self.busy = True
        try:
            self.render(fc.status())
        except Exception as exc:  # noqa: BLE001
            self.busy = False
            self.hint.configure(text="状态刷新异常: %s" % exc, fg=ERR_FG)
            return

        def work():
            try:
                res = fn()
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": str(exc)}
            self.root.after(0, lambda: self._done(res, name))

        threading.Thread(target=work, daemon=True).start()

    def on_help(self):
        for candidate in (
            os.path.join(BASE, "使用说明.txt"),
            os.path.join(os.path.dirname(BASE), "docs", "USAGE.md"),
        ):
            if os.path.exists(candidate):
                try:
                    os.startfile(candidate)
                    return
                except OSError:
                    messagebox.showinfo("说明文档", candidate)
                    return
        messagebox.showinfo("说明文档", "未找到使用说明文件（docs/USAGE.md 或 使用说明.txt）。")

    def _done(self, res, name):
        self.busy = False
        if not res.get("ok"):
            messagebox.showerror("操作失败", res.get("error") or "未知错误")
        elif name == "verify":
            if res.get("jailbroken"):
                messagebox.showinfo("校验通过", "检测到 JAILBROKEN.txt。\n\n可执行清理填盘（如有）并安装 KOReader。")
            else:
                extra = ""
                if res.get("hints"):
                    extra = "\n\n日志:\n" + "\n".join(res["hints"])[:800]
                messagebox.showwarning("校验未通过", (res.get("detail") or "未找到 JAILBROKEN.txt") + extra)
        elif name == "start":
            messagebox.showinfo("写入完成", "JB 文件已写入 Kindle。\n\n安全弹出并拔线后，在书库打开 spidercat.azw3 等待重启。")
        elif name == "ko":
            messagebox.showinfo("安装完成", "KOReader 已部署至 Kindle。\n\n拔线后在书库打开 KOReader；如出现重复图标可使用「修复重复入口」。")
        elif name == "repair" and res.get("message"):
            messagebox.showinfo("清理完成", res["message"])
        elif name == "board" and res.get("message"):
            messagebox.showinfo("部署完成", res["message"])
        elif name == "keep_awake" and res.get("message"):
            messagebox.showinfo("写入完成", res["message"])
        self.render(fc.status())

    def on_start(self):
        self._run(fc.start_all, "start")

    def on_fill(self):
        self._run(lambda: fc.start_fill(fc.TARGET_FREE_MB), "fill")

    def on_cancel(self):
        fc.cancel_fill()

    def on_verify(self):
        self._run(fc.verify, "verify")

    def on_unfill(self):
        self._run(fc.remove_fillers, "unfill")

    def on_ko(self):
        if not messagebox.askyesno("安装 KOReader", "解压 KOReader 至 Kindle 根目录并写入启动入口？"):
            return
        self._run(fc.install_koreader, "ko")

    def on_repair(self):
        if not messagebox.askyesno("修复重复入口", "清理旧的 KOReader 启动入口与索引（保留程序本体）？"):
            return
        self._run(fc.reset_koreader_launcher, "repair")

    def on_board(self):
        if not messagebox.askyesno("安装看板插件", "写入 board.koplugin 并在书库生成 Kindle Board 启动入口？"):
            return
        self._run(fc.install_board, "board")

    def on_keep_awake(self):
        if not messagebox.askyesno(
            "24h 亮屏脚本",
            "在 Kindle 书库写入 KeepAwake.sh（禁用自动息屏）与 RestoreSleep.sh（恢复息屏）？\n\n"
            "底层调用 lipc-set-prop com.lab126.powerd preventScreenSaver，建议插电使用。",
        ):
            return
        self._run(fc.install_keep_awake, "keep_awake")


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
