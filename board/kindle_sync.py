"""Kindle 看板辅助模块：服务启停、局域网 IP 识别与 Kindle 地址一键同步。"""

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request

import psutil

VIRTUAL_ADAPTER_RE = re.compile(
    r"VMware|VirtualBox|vEthernet|Hyper-V|Loopback|Tailscale|ZeroTier|WSL|Npcap|TAP|Bluetooth|蓝牙|NPF|"
    r"tun\b|wintun|clash|mihomo|sing-box|wireguard|openvpn|vpn|utun|kite-tun",
    re.IGNORECASE,
)
WIRELESS_RE = re.compile(r"WLAN|Wi-Fi|WiFi|无线|Wireless", re.IGNORECASE)


def detect_lan_ip():
    """自动识别当前电脑最适合 Kindle 连接的局域网 IPv4 地址（过滤虚拟网卡）。"""
    cands = []
    stats = psutil.net_if_stats()
    addrs = psutil.net_if_addrs()
    for iface, addr_list in addrs.items():
        if VIRTUAL_ADAPTER_RE.search(iface):
            continue
        st = stats.get(iface)
        if st and not st.isup:
            continue
        for a in addr_list:
            if a.family != socket.AF_INET:
                continue
            ip = a.address
            if not ip or ip.startswith("127.") or ip.startswith("169.254."):
                continue
            score = 10
            if ip.startswith(("192.168.", "10.", "172.")):
                score += 50
            if not WIRELESS_RE.search(iface):
                score += 20
            cands.append((score, ip, iface))

    # 用 UDP 探测默认出口路由对应的本地 IP，给予最高权重
    route_ip = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        route_ip = s.getsockname()[0]
        s.close()
    except OSError:
        pass

    if route_ip and not route_ip.startswith(("127.", "169.254.")):
        for idx, (score, ip, iface) in enumerate(cands):
            if ip == route_ip:
                cands[idx] = (score + 100, ip, iface)
                break
        else:
            if not cands:
                cands.append((150, route_ip, "默认出口"))

    if not cands:
        return None, None
    cands.sort(key=lambda x: x[0], reverse=True)
    return cands[0][1], cands[0][2]


def find_kindle_drive():
    """扫描已连接的 Kindle USB 盘符（Windows）。"""
    for part in psutil.disk_partitions(all=False):
        mp = part.mountpoint
        if not mp:
            continue
        if os.name == "nt" and mp.upper().startswith("C:"):
            continue
        for probe in ("kindleboard", "koreader", "documents", "system"):
            if os.path.exists(os.path.join(mp, probe)):
                return mp
    return None


def is_server_running(port=8088):
    """检查本地看板 HTTP 服务是否正在运行。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/layout.json", timeout=1.2) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


def start_server(board_dir, port=8088):
    """后台启动 board.py 服务。"""
    if is_server_running(port):
        return True, "看板服务已在运行"
    board_py = os.path.join(board_dir, "board.py")
    if not os.path.isfile(board_py):
        return False, f"找不到 board.py：{board_py}"

    py = sys.executable
    if os.name == "nt" and py.lower().endswith("python.exe"):
        pyw = py[:-10] + "pythonw.exe"
        if os.path.isfile(pyw):
            py = pyw

    creationflags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    try:
        subprocess.Popen(
            [py, board_py, "--port", str(port)],
            cwd=board_dir,
            creationflags=creationflags,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        return False, f"启动失败：{exc}"

    for _ in range(16):
        time.sleep(0.25)
        if is_server_running(port):
            return True, f"看板服务已启动（端口 {port}）"
    return False, "服务启动超时，请检查端口占用或日志"


def stop_server(port=8088):
    """停止监听指定端口的 board.py 进程。"""
    stopped = 0
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmd = " ".join(proc.info.get("cmdline") or []).lower()
            if "board.py" in cmd and proc.pid != os.getpid():
                proc.terminate()
                stopped += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if stopped:
        time.sleep(0.5)
        return True, f"已停止看板服务（{stopped} 个进程）"
    return False, "未找到正在运行的 board.py 进程"


def sync_address_to_kindle(board_dir, port=8088):
    """一键将电脑当前局域网地址写入已连接的 Kindle，并更新插件默认兜底地址。"""
    ip, iface = detect_lan_ip()
    if not ip:
        return {"ok": False, "ip": None, "url": None, "kindle": None,
                "message": "未检测到可用的局域网 IP，请先连接 Wi-Fi 或网线。"}

    url = f"http://{ip}:{port}"
    kindle = find_kindle_drive()
    if not kindle:
        srv_ok = is_server_running(port)
        return {
            "ok": False,
            "wireless_ready": srv_ok,
            "ip": ip,
            "url": url,
            "kindle": None,
            "message": (
                f"未检测到 USB 连接的 Kindle，当前将使用无线模式（UDP :8089 自动发现）。\n\n"
                f"· 电脑局域网地址：{url}（{iface}）\n"
                f"· 看板服务状态：{'运行中' if srv_ok else '未启动（请先点「启动服务」）'}\n\n"
                "只要 Kindle 与电脑在同一局域网（且防火墙放行 TCP 8088 / UDP 8089），\n"
                "在 Kindle 打开 Kindle Board 即可自动发现新地址并重连。\n"
                "如校园网屏蔽广播，可插上 USB 数据线再点此按钮改走有线直写。"
            ),
        }

    notes = [f"检测到 Kindle：{kindle}", f"写入局域网地址：{url}（{iface}）"]
    kb_dir = os.path.join(kindle, "kindleboard")
    srv_txt = os.path.join(kb_dir, "server.txt")
    try:
        os.makedirs(kb_dir, exist_ok=True)
        with open(srv_txt, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(url + "\n")
    except OSError as exc:
        return {"ok": False, "ip": ip, "url": url, "kindle": kindle,
                "message": f"写入 {srv_txt} 失败：{exc}"}

    # 顺手更新 Kindle 上插件的默认兜底地址
    lua_path = os.path.join(kindle, "koreader", "plugins", "board.koplugin", "boardwidget.lua")
    if os.path.isfile(lua_path):
        try:
            with open(lua_path, "r", encoding="utf-8") as fh:
                lua = fh.read()
            lua2 = re.sub(
                r'local DEFAULT_SERVER = "http://[^"]+"',
                f'local DEFAULT_SERVER = "{url}"',
                lua,
            )
            if lua2 != lua:
                with open(lua_path, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(lua2)
                notes.append("已同步更新插件默认地址（boardwidget.lua）")
        except OSError:
            pass

    return {
        "ok": True,
        "ip": ip,
        "url": url,
        "kindle": kindle,
        "message": "\n".join(notes) + "\n\n安全弹出 Kindle 拔线后，点 Kindle Board 即可连接。",
    }
