# -*- coding: utf-8 -*-
"""Kindle 一键刷机 · 桌面版

双击运行，所有操作都在这个窗口里点：
文件准备 → 拔线开书 → 验证 → 清填盘 → 装 KOReader。
"""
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
    """优先用程序所在目录；装在只读位置时退到 %LOCALAPPDATA%\\KindleFlash。"""
    if _writable(APP_DIR):
        return APP_DIR
    base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "KindleFlash")
    os.makedirs(base, exist_ok=True)
    return base


def ensure_resources(base, jb):
    """首次运行时把 exe 内打包的越狱材料解到 jailbreak/ 目录；
    不首次也每次顺手刷新插件（几十 KB，省得升级了还是旧插件）。"""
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


# 打包后 __file__ 在临时解包目录，资源一律按 exe/脚本所在目录找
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

BG = "#f4f6f9"
CARD = "#ffffff"
INK = "#1d2430"
MUTED = "#6b7684"
BLUE = "#2160d8"
RED = "#c0392b"
GREEN = "#1e8e4f"


class App(object):
    def __init__(self, root):
        self.root = root
        self.busy = False
        self.last_log = None
        root.title("Kindle 一键刷机")
        root.geometry("820x700")
        root.minsize(760, 640)
        root.configure(bg=BG)
        self._build()
        self.tick()

    # ---------- 界面 ----------
    def _card(self, parent, **kw):
        f = tk.Frame(parent, bg=CARD, highlightthickness=1,
                     highlightbackground="#e3e7ee")
        f.pack(fill="x", padx=18, pady=(0, 12), **kw)
        return f

    def _build(self):
        head = tk.Frame(self.root, bg=BG)
        head.pack(fill="x", padx=20, pady=(16, 10))
        tk.Label(head, text="Kindle 一键刷机", bg=BG, fg=INK,
                 font=("Microsoft YaHei UI", 19, "bold")).pack(anchor="w")
        tk.Label(head, text="文件准备、填盘、验证、装 KOReader 都在这里点；你只需要插拔线、在 Kindle 上点开那本书。",
                 bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(4, 0))

        # 设备
        card = self._card(self.root)
        tk.Label(card, text="设备", bg=CARD, fg=INK,
                 font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", padx=16, pady=(12, 2))
        self.dev_label = tk.Label(card, text="正在查找 Kindle…", bg=CARD, fg=INK,
                                  font=("Microsoft YaHei UI", 13, "bold"), anchor="w")
        self.dev_label.pack(fill="x", padx=16)
        self.dev_sub = tk.Label(card, text="", bg=CARD, fg=MUTED,
                                font=("Microsoft YaHei UI", 10), anchor="w")
        self.dev_sub.pack(fill="x", padx=16, pady=(2, 12))

        # 第 1 步
        card = self._card(self.root)
        tk.Label(card, text="第 1 步 · 一键开始", bg=CARD, fg=INK,
                 font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", padx=16, pady=(12, 8))
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", padx=16)
        self.btn_start = self._btn(row, "开始刷机（一键）", self.on_start, primary=True, big=True)
        self.btn_fill = self._btn(row, "填盘防更新（可选，约 20 分钟）", self.on_fill)
        self.btn_cancel = self._btn(row, "停止填盘", self.on_cancel)
        tk.Label(card, text="一键模式不填盘，刷机期间别连 WiFi 就不会被官方更新；想彻底锁住更新再点填盘。",
                 bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 9), wraplength=740,
                 justify="left").pack(anchor="w", padx=16, pady=(8, 12))

        # 第 2 步
        card = self._card(self.root)
        tk.Label(card, text="第 2 步 · 拔线，在 Kindle 上打开那本书", bg=CARD, fg=INK,
                 font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", padx=16, pady=(12, 6))
        self.hint = tk.Label(card, text="插上 Kindle，点上面的「开始刷机（一键）」。", bg=CARD,
                             fg=MUTED, font=("Microsoft YaHei UI", 11), wraplength=740,
                             justify="left", anchor="w")
        self.hint.pack(fill="x", padx=16, pady=(0, 10))
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", padx=16, pady=(0, 14))
        self.btn_verify = self._btn(row, "插回后验证结果", self.on_verify)
        self.btn_unfill = self._btn(row, "清空填盘文件", self.on_unfill)
        self.btn_ko = self._btn(row, "安装 KOReader", self.on_ko, primary=True)
        self.btn_repair = self._btn(row, "修复重复入口", self.on_repair)
        self.btn_board = self._btn(row, "安装看板入口", self.on_board)
        row2 = tk.Frame(card, bg=CARD)
        row2.pack(fill="x", padx=16, pady=(0, 14))
        self._btn(row2, "打开使用说明（KOReader 怎么用 / 看板怎么连）", self.on_help)

        # 日志
        card = self._card(self.root)
        tk.Label(card, text="运行日志", bg=CARD, fg=INK,
                 font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", padx=16, pady=(12, 6))
        wrap = tk.Frame(card, bg=CARD)
        wrap.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        self.log = tk.Text(wrap, height=9, bg="#f7f9fc", fg="#33404f", relief="flat",
                           font=("Consolas", 9), wrap="word", padx=10, pady=8)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.log.configure(state="disabled")

        if not resources_ok:
            fc.log("× 越狱材料不完整：%s 里缺少文件，请重新下载完整程序" % JB)

    def _btn(self, parent, text, cmd, primary=False, big=False):
        b = tk.Button(parent, text=text, command=cmd, relief="flat", cursor="hand2",
                      font=("Microsoft YaHei UI", 11, "bold") if big else ("Microsoft YaHei UI", 10),
                      padx=18 if big else 14, pady=10 if big else 8,
                      bg=BLUE if primary else "#e8edf5",
                      fg="#ffffff" if primary else INK,
                      activebackground="#1a52ba" if primary else "#dbe4f0",
                      activeforeground="#ffffff" if primary else INK,
                      disabledforeground="#9aa5b4")
        b.pack(side="left", padx=(0, 10))
        return b

    # ---------- 状态刷新 ----------
    def tick(self):
        try:
            st = fc.status()
            self.render(st)
        except Exception as exc:  # noqa: BLE001
            self.hint.configure(text="状态读取失败：%s" % exc, fg=RED)
        self.root.after(1000, self.tick)

    def render(self, st):
        dev = st.get("device")
        fill = st.get("fill") or {}
        ko = st.get("ko") or {}
        files = st.get("files") or {}

        if dev:
            jb = "已越狱" if st.get("jailbroken") else "未越狱"
            self.dev_label.configure(
                text="%s  %s" % (dev["drive"], dev["label"]), fg=INK)
            self.dev_sub.configure(
                text="剩余 %d MB / 共 %d MB    fillers %d MB    %s%s" % (
                    dev["free_mb"], dev["total_mb"], dev["fillers_mb"], jb,
                    ("（%s）" % st["jailbroken_at"]) if st.get("jailbroken_at") else ""),
                fg=GREEN if st.get("jailbroken") else MUTED)
            names = ("jbso", "jbsh", "book")
            ready = 0
            for key in names:
                item = files.get(key)
                if item.get("ok") if isinstance(item, dict) else bool(item):
                    ready += 1
            if ready < 3:
                self.dev_sub.configure(
                    text="剩余 %d MB / 共 %d MB    fillers %d MB    %s    文件还没放好" % (
                        dev["free_mb"], dev["total_mb"], dev["fillers_mb"], jb))
        else:
            self.dev_label.configure(text="没找到 Kindle 磁盘", fg=RED)
            self.dev_sub.configure(text="用数据线把 Kindle 插上电脑，等它出现在「此电脑」里。", fg=MUTED)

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
        self.btn_board.configure(
            state="normal" if (has_dev and st.get("jailbroken")
                               and (ko.get("done") or st.get("board_installed")) and not running)
            else "disabled")

        if fill.get("running"):
            total = fill.get("total") or 0
            writ = fill.get("written") or 0
            eta = int(fill.get("eta") or 0)
            self._hint("正在填盘 %d%% · 已写 %.0f / %.0f MB · %.1f MB/s · 约剩 %d 分钟" % (
                int(fill.get("percent") or 0), writ / 1048576.0, total / 1048576.0,
                float(fill.get("speed") or 0), max(1, eta // 60)), MUTED)
        elif ko.get("running"):
            self._hint("正在安装 KOReader %d%% · %s" % (
                int(ko.get("percent") or 0), ko.get("stage") or ""), MUTED)
        elif ko.get("error"):
            self._hint("KOReader 安装失败：%s" % ko["error"], RED)
        elif st.get("board_installed"):
            bd = st.get("board") or {}
            self._hint("看板入口装好了 ✓ 拔线回书库，点 Kindle Board 就是看板；电脑上要开着看板程序（启动看板.bat）"
                       + ("，地址 %s。" % bd["server"] if bd.get("server") else "。"), GREEN)
        elif ko.get("done"):
            self._hint("KOReader 装好了 ✓ 拔线后在 Kindle 书库打开 KOReader 图标：第一次选「简体中文」和字体；"
                       "想回原生书库，点屏幕上方呼出菜单找「退出」。也可以点「安装看板入口」，"
                       "以后书库点 Kindle Board 就能直接看板。", GREEN)
        elif st.get("jailbroken"):
            self._hint("越狱成功 ✓ JAILBROKEN.txt 已经出现，先点「清空填盘文件」把空间还回去，再点「安装 KOReader」。", GREEN)
        elif not has_dev and st.get("stage") == "ready":
            self._hint("数据线已经拔掉了，保持别插。拿 Kindle 打开书库第一页的 spidercat，"
                       "点开等它闪屏跑完、自动重启，跑完再把线插回电脑。", INK)
        elif not has_dev:
            self._hint("先把 Kindle 插上电脑，点上面的「开始刷机（一键）」。", MUTED)
        elif st.get("stage") == "ready":
            self._hint("文件已经放好了：现在拔掉数据线，在 Kindle 书库第一页点开 spidercat，"
                       "等它闪屏跑完、自动重启。跑的时候别按电源键、别关机、别插电脑、别连 WiFi。", RED)
        elif st.get("stage") == "failed":
            self._hint("上次验证没通过：确认那本书真的点开了、设备也重启过了，再点一次「插回后验证结果」。", RED)
        else:
            self._hint("插上 Kindle，点上面的「开始刷机（一键）」。", MUTED)

        logs = st.get("log") or []
        if logs != self.last_log:
            self.last_log = list(logs)
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            self.log.insert("end", "\n".join(logs) if logs else "等待操作…")
            self.log.see("end")
            self.log.configure(state="disabled")

    def _hint(self, text, color):
        self.hint.configure(text=text, fg=color)

    # ---------- 动作 ----------
    def _run(self, fn, name):
        if self.busy:
            return
        self.busy = True
        try:
            self.render(fc.status())
        except Exception as exc:  # noqa: BLE001
            self.busy = False
            self.hint.configure(text="状态刷新失败：%s" % exc, fg=RED)
            return
        def work():
            try:
                res = fn()
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": str(exc)}
            self.root.after(0, lambda: self._done(res, name))
        threading.Thread(target=work, daemon=True).start()

    def on_help(self):
        path = os.path.join(BASE, "使用说明.txt")
        if os.path.exists(path):
            try:
                os.startfile(path)
            except OSError:
                messagebox.showinfo("使用说明", path)
        else:
            messagebox.showinfo("使用说明", "没找到 使用说明.txt。\n请确认压缩包是完整解压出来的，"
                                        "说明书要和 KindleFlash.exe 放在同一层目录。")

    def _done(self, res, name):
        self.busy = False
        if not res.get("ok"):
            messagebox.showerror("出错了", res.get("error") or "未知错误")
        elif name == "verify":
            if res.get("jailbroken"):
                messagebox.showinfo("验证结果", "越狱成功 ✓\n\nJAILBROKEN.txt 已经出现。\n"
                                              "接着点「清空填盘文件」，再点「安装 KOReader」。")
            else:
                extra = ""
                if res.get("hints"):
                    extra = "\n\n日志痕迹：\n" + "\n".join(res["hints"])[:800]
                messagebox.showwarning("验证结果", (res.get("detail") or "没有发现 JAILBROKEN.txt") + extra)
        elif name == "start":
            messagebox.showinfo("文件已就位", "三个文件都放好了。\n\n现在拔掉数据线，"
                                            "在 Kindle 书库第一页点开 spidercat。")
        elif name == "ko":
            messagebox.showinfo(
                "KOReader 装好了 ✓",
                "拔掉数据线，在 Kindle 书库打开 KOReader 图标（一本书的样子）。\n\n"
                "· 第一次进去：选「简体中文」和字体，就能开始看书；\n"
                "· 想回原生书库：点屏幕上方呼出菜单，找「退出」；\n"
                "· 书库里要是看到两个 KOReader，点「修复重复入口」，清掉旧的再装一次。")
        elif name == "repair" and res.get("message"):
            messagebox.showinfo("旧入口清掉了", res["message"])
        elif name == "board" and res.get("message"):
            messagebox.showinfo("看板入口装好了 ✓", res["message"])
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
        if not messagebox.askyesno("安装 KOReader", "把 KOReader 解压到 Kindle 根目录并生成启动器？"):
            return
        self._run(fc.install_koreader, "ko")

    def on_repair(self):
        if not messagebox.askyesno("修复重复入口",
                                   "清掉旧的 KOReader 入口（只删启动器和旧索引，不动 koreader 程序）？\n\n"
                                   "做完拔线看一眼书库，再插回来重新点「安装 KOReader」。"):
            return
        self._run(fc.reset_koreader_launcher, "repair")

    def on_board(self):
        if not messagebox.askyesno("安装看板入口",
                                   "在 Kindle 书库生成「Kindle Board」入口（和以前一样，点开就是看板）？\n\n"
                                   "电脑上的看板程序要开着，Kindle 和电脑连同一个 WiFi。"):
            return
        self._run(fc.install_board, "board")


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
