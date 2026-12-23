# -*- coding: utf-8 -*-
"""Kindle 一键刷机向导：后端逻辑 + 页面。

board.py 里 /flash 与 /api/flash/* 路由调用这里。
设计目标：主人只管点按钮，文件准备、填盘、验证、KOReader 都由程序干；
唯一需要人做的是拔线、在 Kindle 上打开那本书。
"""
import ctypes
import json
import os
import shutil
import threading
import time
import zipfile
from collections import deque
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
JB_DIR = os.path.join(BASE, "jailbreak")
KO_ZIP = os.path.join(JB_DIR, "koreader-kindlehf-v2026.07.1.zip")
LOG_FILE = os.path.join(BASE, "flash.log")

TARGET_FREE_MB = 85
CHUNK = 4 * 1024 * 1024
DRIVE_WANT = "Kindle"

SRC = {
    "jbso": {"src": os.path.join(JB_DIR, "jb-offline.so"), "dst": "jb.so", "size": 6004},
    "jbsh": {"src": os.path.join(JB_DIR, "jb.sh"), "dst": "jb.sh", "size": 5299364},
    "book": {"src": os.path.join(JB_DIR, "spidercat-offline.azw3"),
             "dst": os.path.join("documents", "spidercat.azw3"), "size": 484178},
}
LAUNCHER_SH = """#!/bin/sh
# Name: KOReader
# Icon: /mnt/us/koreader/resources/koreader.png
# DontUseFBInk

/mnt/us/koreader/koreader.sh --kual
"""
KO_GUIDE = ("KOReader 装好了 ✓ 拔线后在 Kindle 书库打开 KOReader 图标（一本书的样子）："
            "第一次进去选「简体中文」和字体，就能看书了；想回原生书库，点屏幕上方呼出菜单找「退出」。")
BOARD_SH = """#!/bin/sh
# Name: Kindle Board
# Author: KindleFlash
# DontUseFBInk
# 强制 KOReader 启动进 documents 目录（文件管理器），
# 而不是自动打开上次的书——否则看板盖上来之前会先闪出那本书。
echo 1 > /mnt/us/.kb_autostart
/mnt/us/koreader/koreader.sh /mnt/us/documents
"""

_LOCK = threading.RLock()
LOG = deque(maxlen=300)
STATE = {
    "fill": {"running": False, "done": False, "cancelled": False,
             "written": 0, "total": 0, "target_mb": TARGET_FREE_MB,
             "percent": 0, "speed": 0, "error": "", "drive": ""},
    "ko": {"running": False, "done": False, "percent": 0, "stage": "", "error": ""},
    "prep": {"running": False, "done": False, "messages": [], "error": ""},
    "stage": "",  # start | filled | need_unplug | waiting | success | failed
}


def log(msg):
    line = "%s  %s" % (datetime.now().strftime("%H:%M:%S"), msg)
    with _LOCK:
        LOG.append(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ---------- Windows 磁盘 ----------
def _label(root):
    buf = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    try:
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), buf, 261, None, None, None, fs, 261)
    except Exception:
        return ""
    return buf.value if ok else ""


def _space(root):
    avail = ctypes.c_ulonglong(0)
    total = ctypes.c_ulonglong(0)
    free = ctypes.c_ulonglong(0)
    try:
        ok = ctypes.windll.kernel32.GetDiskFreeSpaceExW(
            ctypes.c_wchar_p(root), ctypes.byref(avail),
            ctypes.byref(total), ctypes.byref(free))
    except Exception:
        return None
    if not ok:
        return None
    return {"total": total.value, "free": avail.value}


def _is_removable(root):
    try:
        return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) == 2
    except Exception:
        return False


def find_device():
    """返回 Kindle 盘根路径，如 'F:\\'，找不到返回 None。"""
    for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
        root = letter + ":\\"
        if not os.path.isdir(root):
            continue
        sp = _space(root)
        if not sp:
            continue
        label = _label(root)
        if label.lower() == DRIVE_WANT.lower():
            return root
        # 卷名没写对时，用目录特征兜底
        if (os.path.isdir(os.path.join(root, "documents"))
                and os.path.isdir(os.path.join(root, "system"))
                and _is_removable(root)):
            return root
    return None


def _free_mb(root):
    sp = _space(root)
    return None if not sp else sp["free"] / (1024.0 * 1024.0)


# ---------- 状态 ----------
def _file_state(root):
    out = {}
    for key, spec in SRC.items():
        p = os.path.join(root, spec["dst"])
        try:
            size = os.path.getsize(p) if os.path.isfile(p) else 0
        except Exception:
            size = 0
        out[key] = {"ok": size == spec["size"], "size": size, "want": spec["size"],
                    "path": spec["dst"]}
    ko_dir = os.path.join(root, "koreader", "koreader.sh")
    ko_ok = os.path.isfile(ko_dir)
    launcher = os.path.join(root, "documents", "KOReader.sh")
    out["ko"] = {"ok": ko_ok}
    out["launcher"] = {"ok": os.path.isfile(launcher)}
    return out


def _fillers_mb(root):
    d = os.path.join(root, "fillers")
    if not os.path.isdir(d):
        return 0
    total = 0
    try:
        for name in os.listdir(d):
            try:
                total += os.path.getsize(os.path.join(d, name))
            except Exception:
                pass
    except Exception:
        pass
    return int(total / (1024.0 * 1024.0))


def status():
    root = find_device()
    with _LOCK:
        fill = dict(STATE["fill"])
        ko = dict(STATE["ko"])
        prep = dict(STATE["prep"])
        board = dict(STATE.get("board") or {})
        stage = STATE["stage"]
    out = {"ok": True, "device": None, "files": {}, "jailbroken": False,
           "jailbroken_at": "", "fill": fill, "ko": ko, "prep": prep,
           "board": board, "board_installed": False,
           "stage": stage, "log": list(LOG)[-40:],
           "target_free_mb": TARGET_FREE_MB, "ts": time.time()}
    if root:
        sp = _space(root) or {"total": 0, "free": 0}
        jb = os.path.join(root, "documents", "JAILBROKEN.txt")
        out["device"] = {
            "drive": root, "label": _label(root),
            "total": sp["total"], "free": sp["free"],
            "free_mb": round(sp["free"] / (1024.0 * 1024.0)),
            "total_mb": round(sp["total"] / (1024.0 * 1024.0)),
            "fillers_mb": _fillers_mb(root),
        }
        out["files"] = _file_state(root)
        out["board_installed"] = os.path.isfile(os.path.join(root, "documents", "KindleBoard.sh"))
        out["keep_awake_installed"] = os.path.isfile(os.path.join(root, "documents", "KeepAwake.sh"))
        srv = os.path.join(root, "kindleboard", "server.txt")
        if os.path.isfile(srv):
            line = _safe_read(srv, 200).splitlines()
            if line:
                out["board"]["server"] = line[0].strip()
        if os.path.isfile(jb):
            out["jailbroken"] = True
            try:
                out["jailbroken_at"] = time.strftime(
                    "%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(jb)))
            except Exception:
                pass
    return out


# ---------- 准备 ----------
def prepare():
    root = find_device()
    if not root:
        return {"ok": False, "error": "没找到 Kindle 磁盘，先把设备用 USB 连上电脑"}
    msgs = []
    try:
        os.makedirs(os.path.join(root, "documents"), exist_ok=True)
        for key, spec in SRC.items():
            if not os.path.isfile(spec["src"]):
                msgs.append("× 缺少源文件 %s" % os.path.basename(spec["src"]))
                continue
            dst = os.path.join(root, spec["dst"])
            need = 0
            if not os.path.isfile(dst):
                need = 1
            elif os.path.getsize(dst) != spec["size"]:
                need = 1
            if need:
                log("拷贝 %s → %s" % (os.path.basename(spec["src"]), spec["dst"]))
                tmp = dst + ".part"
                shutil.copyfile(spec["src"], tmp)
                if os.path.getsize(tmp) != spec["size"]:
                    os.remove(tmp)
                    msgs.append("× %s 拷完大小不对" % spec["dst"])
                    continue
                os.replace(tmp, dst)
                msgs.append("✓ %s 已拷入（%.1f MB）" % (spec["dst"], spec["size"] / 1048576.0))
            else:
                msgs.append("✓ %s 已就位" % spec["dst"])
        with _LOCK:
            STATE["prep"] = {"running": False, "done": all(
                "×" not in m for m in msgs), "messages": msgs, "error": ""}
            if STATE["stage"] == "":
                STATE["stage"] = "start"
    except Exception as exc:  # noqa: BLE001
        log("准备失败：%s" % exc)
        with _LOCK:
            STATE["prep"] = {"running": False, "done": False, "messages": msgs,
                             "error": str(exc)}
        return {"ok": False, "error": str(exc), "messages": msgs}
    return {"ok": True, "messages": msgs}


# ---------- 填盘 ----------
def _fill_worker(root, target_mb):
    d = os.path.join(root, "fillers")
    st = STATE["fill"]
    written = 0
    started = time.time()
    try:
        os.makedirs(d, exist_ok=True)
        free = _free_mb(root) or 0
        total = max(0, int((free - target_mb) * 1024 * 1024))
        with _LOCK:
            st.update({"running": True, "done": False, "cancelled": False,
                       "written": 0, "total": total, "percent": 0,
                       "target_mb": target_mb, "error": "", "drive": root,
                       "speed": 0, "eta": 0})
        log("开始填盘：目标剩 %d MB，需要写约 %d MB" % (target_mb, total // 1048576))
        buf = os.urandom(CHUNK)
        # 单个大文件顺序写，FAT32 上比一堆 4MB 小文件快一倍
        with open(os.path.join(d, "fill.bin"), "ab") as f:
            while written < total:
                with _LOCK:
                    if st["cancelled"]:
                        log("填盘已取消")
                        break
                f.write(buf)
                f.flush()
                written += CHUNK
                speed = written / max(0.001, time.time() - started) / 1048576.0
                with _LOCK:
                    st["written"] = written
                    st["percent"] = min(99, int(written * 100.0 / total)) if total else 100
                    st["speed"] = round(speed, 1)
                    st["eta"] = int(max(0, total - written) / (speed * 1048576.0)) if speed > 0.2 else 0
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        with _LOCK:
            st.update({"running": False,
                       "done": not st["cancelled"],
                       "percent": 100 if not st["cancelled"] else st["percent"]})
            if not st["cancelled"]:
                STATE["stage"] = "filled"
                log("填盘完成：剩 %.0f MB，防更新已生效" % (_free_mb(root) or 0))
    except Exception as exc:  # noqa: BLE001
        with _LOCK:
            st.update({"running": False, "error": str(exc)})
        log("填盘失败：%s" % exc)
    except Exception as exc:  # noqa: BLE001
        with _LOCK:
            st.update({"running": False, "error": str(exc)})
        log("填盘失败：%s" % exc)


def start_fill(target_mb=None):
    root = find_device()
    if not root:
        return {"ok": False, "error": "没找到 Kindle 磁盘"}
    with _LOCK:
        if STATE["fill"]["running"]:
            return {"ok": False, "error": "填盘已经在跑了"}
    target_mb = int(target_mb or TARGET_FREE_MB)
    with _LOCK:
        STATE["fill"].update({"running": True, "done": False, "cancelled": False,
                              "written": 0, "total": 0, "percent": 0,
                              "target_mb": target_mb, "error": ""})
    threading.Thread(target=_fill_worker, args=(root, target_mb), daemon=True).start()
    return {"ok": True}


def cancel_fill():
    with _LOCK:
        STATE["fill"]["cancelled"] = True
    return {"ok": True}


def start_all():
    """一键：准备文件（不填盘，刷机期间别连 WiFi 就不会被更新）。"""
    r = prepare()
    if not r.get("ok"):
        return r
    with _LOCK:
        STATE["stage"] = "ready"
    log("一键流程：文件就位，可以拔线开刷了")
    return {"ok": True, "messages": r.get("messages", []), "stage": "ready"}


def remove_fillers():
    root = find_device()
    if not root:
        return {"ok": False, "error": "没找到 Kindle 磁盘"}
    d = os.path.join(root, "fillers")
    n = 0
    try:
        if os.path.isdir(d):
            for name in os.listdir(d):
                try:
                    os.remove(os.path.join(d, name))
                    n += 1
                except Exception:
                    pass
            os.rmdir(d)
        log("已清空填盘文件 %d 个（%.1f MB 还给设备）" % (n, 0))
        with _LOCK:
            STATE["fill"].update({"done": False, "percent": 0, "written": 0})
        return {"ok": True, "removed": n}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


# ---------- KOReader ----------
def _ko_worker(root):
    st = STATE["ko"]
    try:
        if not os.path.isfile(KO_ZIP):
            raise RuntimeError("找不到 KOReader 压缩包：%s" % KO_ZIP)
        z = zipfile.ZipFile(KO_ZIP)
        entries = [e for e in z.infolist() if not e.is_dir()]
        total = len(entries)
        log("开始解压 KOReader（%d 个文件）" % total)
        with _LOCK:
            st.update({"running": True, "done": False, "percent": 0,
                       "stage": "解压中", "error": ""})
        for i, e in enumerate(entries):
            target = os.path.join(root, e.filename.replace("/", os.sep))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(e) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            if i % 20 == 0 or i == total - 1:
                with _LOCK:
                    st.update({"percent": int((i + 1) * 100.0 / total),
                               "stage": "解压中 %d/%d" % (i + 1, total)})
        z.close()
        with _LOCK:
            st.update({"percent": 99, "stage": "写启动器"})
        launcher = os.path.join(root, "documents", "KOReader.sh")
        os.makedirs(os.path.dirname(launcher), exist_ok=True)
        with open(launcher, "wb") as f:
            f.write(LAUNCHER_SH.replace("\n", "\r\n").encode("utf-8"))
        log("KOReader 安装完成，已生成 documents/KOReader.sh")
        log(KO_GUIDE)
        with _LOCK:
            st.update({"running": False, "done": True, "percent": 100,
                       "stage": "完成"})
    except Exception as exc:  # noqa: BLE001
        with _LOCK:
            st.update({"running": False, "error": str(exc)})
        log("KOReader 安装失败：%s" % exc)


def install_koreader():
    root = find_device()
    if not root:
        return {"ok": False, "error": "没找到 Kindle 磁盘"}
    with _LOCK:
        if STATE["ko"]["running"]:
            return {"ok": False, "error": "已经在安装了"}
        if STATE["fill"]["done"] and _free_mb(root) is not None and _free_mb(root) < 300:
            return {"ok": False, "error": "盘太满了，先点「清空填盘文件」再装"}
    threading.Thread(target=_ko_worker, args=(root,), daemon=True).start()
    return {"ok": True}


def reset_koreader_launcher():
    """清掉旧的 KOReader 入口，让 Kindle 重新扫描一遍，再重装就只剩一个图标。"""
    root = find_device()
    if not root:
        return {"ok": False, "error": "没找到 Kindle 磁盘"}
    removed = []
    targets = [os.path.join(root, "documents", "KOReader.sh"),
               os.path.join(root, "documents", "KOReader.sdr")]
    for p in targets:
        try:
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
                removed.append(os.path.basename(p))
            elif os.path.isfile(p):
                os.remove(p)
                removed.append(os.path.basename(p))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": "删不掉 %s：%s" % (p, exc)}
    docs = os.path.join(root, "documents")
    try:
        for name in os.listdir(docs):
            if name.startswith("KOReader.") and name.endswith((".mbp", ".mbp1", ".apnx")):
                os.remove(os.path.join(docs, name))
                removed.append(name)
    except Exception:
        pass
    log("已清掉旧入口：%s" % (", ".join(removed) if removed else "本来就没有"))
    log("现在拔掉数据线，等 Kindle 回书库（原来那个打不开的 KOReader 图标会消失），再插回来点一次「安装 KOReader」。")
    with _LOCK:
        STATE["ko"].update({"done": False, "percent": 0, "stage": "", "error": ""})
    return {"ok": True, "message": "旧入口已经清掉了（%s）。\n\n现在拔掉数据线，回 Kindle 书库看一眼：打不开的那个 KOReader 应该没了；"
                                   "再插回电脑点「安装 KOReader」，就会只生成一个新入口。" % (", ".join(removed) or "没有旧文件")}


# ---------- 看板入口 ----------
def _lan_ip():
    """拿本机在局域网里的 IPv4（Kindle 要连的那个）。"""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return ""
    finally:
        s.close()


def _board_src():
    for d in (os.path.join(BASE, "board.koplugin"), os.path.join(JB_DIR, "board.koplugin")):
        if os.path.isdir(d):
            return d
    return ""


def install_board():
    """在 Kindle 书库生成 Kindle Board 入口：KOReader 插件 + 启动脚本 + 服务器地址。"""
    root = find_device()
    if not root:
        return {"ok": False, "error": "没找到 Kindle 磁盘"}
    if not os.path.isfile(os.path.join(root, "koreader", "koreader.sh")):
        return {"ok": False, "error": "还没装 KOReader，先把 KOReader 装好，再装看板入口"}
    src = _board_src()
    if not src:
        return {"ok": False, "error": "程序里缺少 board.koplugin，请重新解压完整压缩包"}
    dst = os.path.join(root, "koreader", "plugins", "board.koplugin")
    try:
        os.makedirs(dst, exist_ok=True)
        for name in os.listdir(src):
            p = os.path.join(src, name)
            if os.path.isfile(p):
                shutil.copy2(p, os.path.join(dst, name))
        doc = os.path.join(root, "documents")
        os.makedirs(doc, exist_ok=True)
        with open(os.path.join(doc, "KindleBoard.sh"), "w", encoding="utf-8", newline="\n") as f:
            f.write(BOARD_SH)
        ip = _lan_ip()
        server = "http://%s:8088" % ip if ip else ""
        if server:
            kb = os.path.join(root, "kindleboard")
            os.makedirs(kb, exist_ok=True)
            with open(os.path.join(kb, "server.txt"), "w", encoding="utf-8", newline="\n") as f:
                f.write(server + "\n")
    except Exception as exc:  # noqa: BLE001
        log("看板入口安装失败：%s" % exc)
        return {"ok": False, "error": "写文件失败：%s" % exc}
    with _LOCK:
        STATE["board"] = {"done": True, "server": server, "at": datetime.now().strftime("%Y-%m-%d %H:%M")}
    log("看板入口装好了：documents/KindleBoard.sh + koreader/plugins/board.koplugin，服务器 %s" % (server or "（没拿到本机 IP）"))
    if not server:
        return {"ok": False, "error": "没拿到电脑的局域网 IP（是不是没连 WiFi？），连上 WiFi 后再点一次"}
    return {"ok": True, "server": server,
            "message": "看板入口装好了 ✓\n\n拔线回 Kindle 书库，第一页会多一个 Kindle Board，"
                       "点开就是看板（和以前一样，不用开浏览器）。\n\n电脑上要先把「启动看板.bat」跑起来，"
                       "Kindle 和电脑连同一个 WiFi。\n当前看板地址：%s" % server}


KEEP_AWAKE_SH = (
    "#!/bin/sh\n"
    "# Name: KeepAwake (24h Always-On)\n"
    "# Author: Wastoneyhuang-Collab\n"
    "# DontUseFBInk\n"
    "lipc-set-prop com.lab126.powerd preventScreenSaver 1\n"
)

RESTORE_SLEEP_SH = (
    "#!/bin/sh\n"
    "# Name: RestoreSleep (Auto-Sleep)\n"
    "# Author: Wastoneyhuang-Collab\n"
    "# DontUseFBInk\n"
    "lipc-set-prop com.lab126.powerd preventScreenSaver 0\n"
)


def install_keep_awake():
    """写入 24h 常亮 / 恢复自动息屏两个 Kindle 书库一键脚本（lipc preventScreenSaver）。"""
    root = find_device()
    if not root:
        return {"ok": False, "error": "未检测到 Kindle 磁盘"}
    doc = os.path.join(root, "documents")
    try:
        os.makedirs(doc, exist_ok=True)
        with open(os.path.join(doc, "KeepAwake.sh"), "w", encoding="utf-8", newline="\n") as f:
            f.write(KEEP_AWAKE_SH)
        with open(os.path.join(doc, "RestoreSleep.sh"), "w", encoding="utf-8", newline="\n") as f:
            f.write(RESTORE_SLEEP_SH)
    except Exception as exc:  # noqa: BLE001
        log("24h 亮屏脚本写入失败: %s" % exc)
        return {"ok": False, "error": "写入失败: %s" % exc}
    log("已写入常亮控制脚本: documents/KeepAwake.sh, documents/RestoreSleep.sh")
    return {
        "ok": True,
        "message": (
            "已写入两个书库快捷脚本：\n"
            "  - KeepAwake.sh：禁用自动息屏（24h 常亮，建议插电使用）\n"
            "  - RestoreSleep.sh：恢复默认自动息屏\n\n"
            "拔线后在 Kindle 书库点击对应入口即可切换（重启后自动恢复默认）。"
        ),
    }


# ---------- 验证 ----------
def verify():
    root = find_device()
    if not root:
        return {"ok": False, "stage": "waiting",
                "error": "设备还没插回来（或者还没拔线）"}
    jb = os.path.join(root, "documents", "JAILBROKEN.txt")
    if os.path.isfile(jb):
        with _LOCK:
            STATE["stage"] = "success"
        log("验证成功：JAILBROKEN.txt 在，越狱完成")
        return {"ok": True, "jailbroken": True,
                "detail": _safe_read(jb, 400)}
    # 找找失败痕迹
    hints = []
    for name in ("jb.sh.log", "h.log", "h2.log", "h3.log", "t.log"):
        p = os.path.join(root, name)
        if os.path.isfile(p):
            hints.append("%s：%s" % (name, _safe_read(p, 300)))
    with _LOCK:
        STATE["stage"] = "failed"
    log("验证失败：没看到 JAILBROKEN.txt")
    return {"ok": True, "jailbroken": False, "hints": hints,
            "detail": "没有 JAILBROKEN.txt，说明那本书可能没跑起来，或者还没重启完。"}


def _safe_read(path, limit):
    try:
        with open(path, "rb") as f:
            data = f.read(limit)
        return data.decode("utf-8", "replace").strip()
    except Exception:
        return ""


# ---------- 路由 ----------
def action(name, body=None):
    body = body or {}
    if name == "prepare":
        return prepare()
    if name == "start":
        return start_all()
    if name == "fill":
        return start_fill(body.get("target_mb"))
    if name == "cancel":
        return cancel_fill()
    if name == "unfill":
        return remove_fillers()
    if name == "install_koreader":
        return install_koreader()
    if name == "reset_koreader_launcher":
        return reset_koreader_launcher()
    if name == "install_board":
        return install_board()
    if name == "verify":
        return verify()
    return {"ok": False, "error": "unknown action"}


# ---------- 页面 ----------
def page():
    return PAGE


PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kindle 一键刷机</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f4f5f7;color:#1c1e21;font:15px/1.65 -apple-system,"Microsoft YaHei UI","Segoe UI",sans-serif}
.wrap{max-width:860px;margin:0 auto;padding:18px 16px 48px}
h1{font-size:26px;margin:6px 0 2px}
.sub{color:#687078;font-size:13px;margin:0 0 16px}
.card{background:#fff;border-radius:14px;padding:16px 18px;margin:0 0 14px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.card h2{font-size:16px;margin:0 0 10px;display:flex;align-items:center;gap:8px}
.dot{width:10px;height:10px;border-radius:50%;background:#c9ced4;flex:none}
.dot.ok{background:#28a05c}.dot.bad{background:#d9483f}.dot.run{background:#e0a007}
.dot.run{animation:pulse 1s infinite}
@keyframes pulse{50%{opacity:.35}}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.pill{font-size:12px;border-radius:999px;padding:2px 9px;background:#eef0f2;color:#5b636b}
.pill.ok{background:#e6f5ec;color:#1d7a45}.pill.bad{background:#fdeceb;color:#b3372f}
.btn{appearance:none;border:0;border-radius:10px;padding:9px 16px;font-size:14px;background:#eef0f2;color:#1c1e21;cursor:pointer}
.btn:hover{filter:brightness(.97)}
.btn.primary{background:#1a6fe8;color:#fff;font-weight:600}
.btn.big{font-size:17px;padding:14px 26px;border-radius:12px}
.btn.danger{background:#fdeceb;color:#b3372f}
.btn:disabled{opacity:.45;cursor:not-allowed}
.bar{height:12px;border-radius:999px;background:#e9ecef;overflow:hidden;margin:8px 0 4px}
.bar > i{display:block;height:100%;width:0;background:#1a6fe8;transition:width .3s}
.bar.green > i{background:#28a05c}
.tiny{font-size:12.5px;color:#687078}
.bigmsg{font-size:20px;font-weight:700;line-height:1.5;margin:6px 0}
ol{margin:8px 0 0;padding-left:22px}
pre{background:#f7f8fa;border-radius:10px;padding:10px 12px;font-size:12px;max-height:180px;overflow:auto;white-space:pre-wrap;margin:8px 0 0}
.kv{display:flex;gap:6px 18px;flex-wrap:wrap;font-size:13.5px;color:#4b535b}
.hidden{display:none!important}
.warn{background:#fff7e6;border-left:4px solid #e0a007;padding:10px 12px;border-radius:8px;font-size:13.5px;margin:8px 0}
footer{text-align:center;font-size:12.5px;color:#8a9199;margin-top:22px}
footer a{color:#1a6fe8;text-decoration:none;margin:0 8px}
</style></head><body><div class="wrap">
<h1>Kindle 一键刷机</h1>
<p class="sub">文件准备、填盘防水、验证、装 KOReader 都在这儿点；你只要插拔线和在 Kindle 上点一下书。</p>

<div class="card" id="c-device">
  <h2><span class="dot" id="d-device"></span>设备</h2>
  <div class="kv" id="device-kv"><span class="tiny">正在检测…</span></div>
</div>

<div class="card" id="c-step1">
  <h2><span class="dot" id="d-step1"></span>第 1 步 · 一键开始</h2>
  <div class="row">
    <button class="btn primary big" id="btn-start" onclick="startAll()">开始刷机（一键）</button>
    <button class="btn" id="btn-fill" onclick="act('fill')">填盘防更新（可选，约 20 分钟）</button>
    <button class="btn" id="btn-cancel" onclick="act('cancel')">停止填盘</button>
  </div>
  <div class="tiny" style="margin-top:8px">一键模式不填盘，刷机期间别连 WiFi 就不会被官方更新；想彻底锁住更新再点填盘。</div>
  <div id="prep-msg" class="tiny" style="margin-top:8px"></div>
  <div id="fill-box" class="hidden">
    <div class="bar" id="fill-bar"><i></i></div>
    <div class="tiny" id="fill-txt"></div>
  </div>
</div>

<div class="card" id="c-step2">
  <h2><span class="dot" id="d-step2"></span>第 2 步 · 拔线，在 Kindle 上打开那本书</h2>
  <div id="step2-body"></div>
  <div class="row" style="margin-top:10px">
    <button class="btn" onclick="act('verify')">插回后验证结果</button>
    <button class="btn" onclick="act('unfill')">清空填盘文件</button>
    <button class="btn primary" id="btn-ko" onclick="act('install_koreader')">安装 KOReader</button>
    <button class="btn" id="btn-repair" onclick="repairKo()">修复重复入口</button>
    <button class="btn" id="btn-board" onclick="installBoard()">安装看板入口</button>
  </div>
  <div id="ko-box" class="hidden">
    <div class="bar green" id="ko-bar"><i></i></div>
    <div class="tiny" id="ko-txt"></div>
  </div>
</div>

<div class="card">
  <h2>运行日志</h2>
  <pre id="log">等待操作…</pre>
</div>

<footer><a href="/board">看板</a><a href="/setup">控制台</a><a href="/guide">刷机说明</a></footer>
</div>
<script>
var ST=null, polls=0, timer=null, everMissing=false;
function el(id){return document.getElementById(id)}
function fmt(n){return (n/1048576).toFixed(1)}
async function api(u,body){
  var opt=body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{};
  var r=await fetch(u,opt); return await r.json();
}
async function refresh(){
  try{ ST=await api('/api/flash/status'); }catch(e){ return; }
  render();
}
function setDot(id,cls){ var d=el(id); d.className='dot'+(cls?(' '+cls):''); }
function render(){
  var dev=ST.device, f=ST.fill||{}, ko=ST.ko||{}, pr=ST.prep||{}, files=ST.files||{};
  if(dev){
    el('device-kv').innerHTML='<span>'+dev.drive+' '+(dev.label||'')+'</span>'+
      '<span>剩余 '+dev.free_mb+' MB / 共 '+dev.total_mb+' MB</span>'+
      '<span>fillers '+(dev.fillers_mb||0)+' MB</span>'+
      (ST.jailbroken?'<span class="pill ok">已越狱</span>':'<span class="pill">未越狱</span>');
    setDot('d-device','ok');
  }else{
    el('device-kv').innerHTML='<span class="pill bad">没检测到 Kindle</span><span class="tiny">用 USB 连上、解锁屏幕，等电脑弹出磁盘</span>';
    setDot('d-device','bad');
    everMissing=true;
  }
  var f1=el('d-step1');
  if(f.running){setDot('d-step1','run')} else if(f.error){setDot('d-step1','bad')}
  else if(f.done||f.percent>=100){setDot('d-step1','ok')} else {setDot('d-step1','')}
  if(pr.messages && pr.messages.length){ el('prep-msg').innerHTML=pr.messages.map(function(m){return '<div>'+m+'</div>'}).join('') }
  if(f.running||f.percent>0||f.error){
    el('fill-box').classList.remove('hidden');
    el('fill-bar').querySelector('i').style.width=(f.percent||0)+'%';
    var t='填盘中 '+(f.percent||0)+'%';
    if(f.total) t+='（'+(f.written/1048576).toFixed(0)+' / '+(f.total/1048576).toFixed(0)+' MB，'+(f.speed||0)+' MB/s）';
    if(f.eta>0 && !f.done) t+='　约剩 '+Math.ceil(f.eta/60)+' 分钟';
    if(f.error) t+='　错误：'+f.error;
    if(f.done) t='填盘完成 ✓ 现在盘里只剩一点点空位，系统不会偷偷升级了';
    el('fill-txt').textContent=t;
  }
  el('btn-cancel').disabled=!f.running;
  el('btn-start').disabled=!!f.running;
  el('btn-fill').disabled=!!f.running;
  /* 第二步提示 */
  var s2=el('step2-body'), txt='', ready=(ST.stage==='ready'||ST.stage==='filled'||pr.done||f.done||f.percent>=100);
  if(!dev && ready){
    txt='<div class="bigmsg">数据线已经拔掉了，保持别插。</div><div>拿 Kindle 打开书库第一页的 <b>spidercat</b>，点开等它自己跑：会闪屏、翻几页，最后自动重启。跑完把线插回电脑。</div>';
    setDot('d-step2','run');
  } else if(!dev){
    txt='<div class="tiny">先把 Kindle 插上电脑，点上面的「开始刷机」。</div>';
    setDot('d-step2','');
  } else if(ko.done){
    txt='<div class="bigmsg">KOReader 装好了 ✓</div><div>拔掉数据线，在 Kindle 书库打开 <b>KOReader</b> 图标：第一次选「简体中文」和字体就能看书；想回原生书库，点屏幕上方呼出菜单找「退出」。<br>还想在书库点 <b>Kindle Board</b> 直接看板的话，插着线点一下「安装看板入口」。<br>书库里要是看到两个 KOReader，点「修复重复入口」清掉旧的再装一次。</div>';
    setDot('d-step2','ok');
  } else if(ST.jailbroken){
    txt='<div class="bigmsg">越狱成功 ✓</div><div>JAILBROKEN.txt 已经出现（'+(ST.jailbroken_at||'')+'）。点「清空填盘文件」把空间还回去，再点「安装 KOReader」。</div>';
    setDot('d-step2','ok');
  } else if(f.running){
    txt='<div>正在填盘，等跑完这里会提示拔线。</div>';
    setDot('d-step2','run');
  } else if(ready){
    txt='<div class="warn"><b>现在拔掉数据线</b>，在 Kindle 书库第一页点开 <b>spidercat</b>，等它闪屏跑完、自动重启。<br>跑的时候别按电源键、别关机、别插电脑、别连 WiFi。</div>';
    setDot('d-step2','run');
  } else {
    txt='<div class="tiny">点上面的「开始刷机」，程序会把三个文件都放好。</div>';
    setDot('d-step2','');
  }
  if(s2.innerHTML!==txt) s2.innerHTML=txt;
  if(ko.running||ko.done||ko.error){
    el('ko-box').classList.remove('hidden');
    el('ko-bar').querySelector('i').style.width=(ko.percent||0)+'%';
    el('ko-txt').textContent=ko.error?('KOReader 出错：'+ko.error):(ko.done?'KOReader 装好了 ✓ 拔线后在 Kindle 书库打开 KOReader 图标：第一次选「简体中文」和字体就能看书；想回原生书库，点屏幕上方呼出菜单找「退出」。':(ko.stage||'')+' '+(ko.percent||0)+'%');
  }
  el('btn-ko').disabled=!ST.jailbroken;
  el('btn-repair').disabled=!ST.jailbroken;
  el('btn-board').disabled=!(ST.jailbroken && (ko.done || ST.board_installed));
  el('log').textContent=(ST.log||[]).join('\n')||'等待操作…';
}
async function act(name,body){
  var r=await api('/api/flash/'+name,body||{});
  if(!r.ok && r.error){ alert(r.error); }
  else if(r.message){ alert(r.message); }
  await refresh();
}
async function repairKo(){
  if(!confirm('清掉旧的 KOReader 入口（不影响已经装好的程序）？')) return;
  await act('reset_koreader_launcher');
}
async function installBoard(){
  if(!confirm('在 Kindle 书库生成「Kindle Board」看板入口？\n（电脑上的看板程序要开着，Kindle 和电脑同一个 WiFi）')) return;
  await act('install_board');
}
async function startAll(){ await act('start'); }
refresh();
timer=setInterval(refresh,1500);
</script></body></html>
"""
