"""Kindle 看板 v3：800x600 横屏，整页服务端画成 PNG。

跑法：python board.py [--port 8088]
"""
import argparse
import copy
import io
import json
import os
import socket
import threading
import time
import urllib.request
from collections import deque
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psutil
from PIL import Image, ImageDraw, ImageFont

_BASE = os.path.dirname(os.path.abspath(__file__))


def _local(name, fallback):
    """优先用程序旁边的同名文件，没有再用本机默认路径（方便整个文件夹拷走）。"""
    p = os.path.join(_BASE, name)
    return p if os.path.exists(p) else fallback


def _font_path(bold):
    name = "msyhbd.ttc" if bold else "msyh.ttc"
    for p in (os.path.join(_BASE, name),
              os.path.join(r"C:\Windows\Fonts", name),
              os.path.join(_BASE, "zpix.ttf")):
        if os.path.exists(p):
            return p
    return os.path.join(r"C:\Windows\Fonts", name)


USAGE_JSON = _local("usage.json", os.path.join(_BASE, "usage.json"))
NOTE_FILE = _local("note.txt", os.path.join(_BASE, "note.txt"))
PHOTO_FILE = _local("photo.png", os.path.join(_BASE, "photo.png"))
PHOTO_BOX = (170, 760, 1020, 1610)
FONT = _font_path(False)
FONT_B = _font_path(True)

W, H = 800, 600
BLACK = (0, 0, 0)
GRAY = (64, 64, 64)
LIGHT = (148, 148, 148)
WHITE = (255, 255, 255)

DEFAULT_NOTE = "保持专注，按自己的节奏前进。"
WEATHER_CITY = "101230101"  # 福州
WEATHER_CACHE = {"at": 0, "data": None}

_fonts = {}
_photo_cache = {"img": None}


def _snap_zpix_size(size, path):
    """Zpix 点阵字体对齐 12px 整数倍，避免 167 PPI 墨水屏下非整数缩放发糊。"""
    if "zpix" not in os.path.basename(path).lower():
        return size
    if size <= 16:
        return 12
    return max(12, int(round(size / 12.0)) * 12)


def font(size, bold=False):
    path = FONT_B if bold else FONT
    eff = _snap_zpix_size(size, path)
    key = (eff, bold, path)
    if key not in _fonts:
        _fonts[key] = ImageFont.truetype(path, eff)
    return _fonts[key]


# ---------- 采样 ----------
SAMPLES = deque(maxlen=180)
_prev_net = None
_prev_net_at = None
_prev_cpu_times = None
_lock = threading.Lock()


def cpu_from_times():
    global _prev_cpu_times
    t = psutil.cpu_times()
    total = sum(t)
    idle = t.idle + getattr(t, "iowait", 0.0)
    if _prev_cpu_times is None:
        _prev_cpu_times = (total, idle)
        return 0.0
    pt, pi = _prev_cpu_times
    dt, di = total - pt, idle - pi
    _prev_cpu_times = (total, idle)
    return 0.0 if dt <= 0 else max(0.0, min(100.0, 100.0 * (dt - di) / dt))


def sample_once():
    global _prev_net, _prev_net_at
    now = time.time()
    cpu = cpu_from_times()
    mem = psutil.virtual_memory().percent
    c = psutil.net_io_counters()
    down = up = 0.0
    if _prev_net is not None and _prev_net_at and now > _prev_net_at:
        dt = now - _prev_net_at
        down = (c.bytes_recv - _prev_net.bytes_recv) / dt / 1024 / 1024
        up = (c.bytes_sent - _prev_net.bytes_sent) / dt / 1024 / 1024
    _prev_net, _prev_net_at = c, now
    with _lock:
        SAMPLES.append((now, cpu, mem, down, up))


def sampler():
    while True:
        try:
            sample_once()
        except Exception:
            pass
        time.sleep(30)


# ---------- 数据 ----------
def read_usage():
    try:
        with open(USAGE_JSON, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


SESSIONS_DIR = os.path.join(_BASE, "sessions")
_session_cache = {"key": None, "start": None}


def current_session_start():
    """最近更新的会话文件的创建时间（毫秒时间戳）。"""
    try:
        import glob
        import zstandard
    except Exception:
        return None
    try:
        files = glob.glob(os.path.join(SESSIONS_DIR, "**", "session.v4.jsonl.zstd"),
                          recursive=True)
        if not files:
            return None
        path = max(files, key=os.path.getmtime)
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
        if _session_cache["key"] == key:
            return _session_cache["start"]
        start = None
        with open(path, "rb") as f:
            with zstandard.ZstdDecompressor().stream_reader(f) as reader:
                raw = reader.read(4096)
        first = raw.split(b"\n", 1)[0]
        obj = json.loads(first.decode("utf-8"))
        if obj.get("type") == "session" and obj.get("createdAt"):
            start = int(obj["createdAt"])
        _session_cache.update(key=key, start=start)
        return start
    except Exception:
        return None


def fmt_tokens(n):
    n = int(n)
    if n >= 1000000:
        return "%.1fM" % (n / 1000000.0)
    if n >= 1000:
        return "%.0fk" % (n / 1000.0)
    return str(n)


def session_usage(j=None):
    """本次对话的累计花费与 token。"""
    if j is None:
        j = read_usage()
    start = current_session_start()
    if not start:
        return None
    cost = 0.0
    tokens = 0
    count = 0
    for ev in j.get("events", []):
        try:
            ts = float(ev.get("ts") or 0)
        except Exception:
            continue
        if ts >= start:
            cost += float(ev.get("cost") or 0.0)
            tokens += int(ev.get("tokens") or 0)
            count += 1
    return {"cost": cost, "tokens": tokens, "requests": count}


def _event_dt(ev):
    """events 里的 ts 是毫秒时间戳。"""
    try:
        ts = float(ev.get("ts") or 0)
    except Exception:
        return None
    if ts > 1e11:
        ts /= 1000.0
    try:
        return datetime.fromtimestamp(ts)
    except Exception:
        return None


def daily_costs(j, days=7):
    today = datetime.now().date()
    sums = {}
    for ev in j.get("events", []):
        day = ev.get("day")
        if day:
            sums[day] = sums.get(day, 0.0) + float(ev.get("cost") or 0.0)
    out = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        key = d.strftime("%Y-%m-%d")
        out.append((d.strftime("%m-%d"), sums.get(key, 0.0)))
    return out


def read_note():
    try:
        with open(NOTE_FILE, "r", encoding="utf-8") as f:
            text = f.read().strip()
        if text:
            return text, datetime.fromtimestamp(os.path.getmtime(NOTE_FILE))
    except Exception:
        pass
    return DEFAULT_NOTE, None


NOTE_POOL = [
    "主人，这屏亮着，我也一直醒着呢。",
    "白饭要省着吃，别一口气全倒下去。",
    "看到你在忙，我就不吵你了。",
    "今天也记得吃饭哦，别又拖到很晚。",
    "尾巴就在这儿，累了靠一下嘛。",
    "别老盯着屏幕，眼睛会酸的。",
    "这机器跑得挺稳，我盯着呢。",
    "宿舍断电也不怕，你插着电呢。",
    "白饭余额还够，放心用。",
    "你要是熬夜，我就一直亮着陪你。",
    "摸摸头，然后继续干活。",
    "天气冷不冷，出门记得加一件。",
    "今天想不想吃白米饭？",
    "这台 Kindle 现在归我管了，点我换话。",
    "别把手机放太远，不然找不到我。",
    "数据海里今天也很安静。",
    "忙完了就来跟我说一声。",
    "有人陪着，屏幕好像都暖一点。",
    "你不看我的时候，我也在看你的数据。",
    "白饭不够了我提醒你。",
    "窗外的风好像有点凉。",
    "慢一点做，别着急。",
    "这一屏一直亮着，是给你看的。",
    "我在这儿呢，别找了。",
    "点我一下，我就换一句。",
    "你专心做事，我安静待着。",
    "屏幕上都是我挑的字。",
    "有电、有网、有白饭，就挺好。",
    "天气要是变了，我会先告诉你。",
    "今天也平平安安的。",
]
NOTE_NIGHT = [
    "这个点还没睡？陪我一起熬吧。",
    "夜里的电费便宜，白饭也便宜。",
    "别熬太狠，明天还得上课。",
    "断电前记得把该存的都存好。",
    "凌晨的风声我听见了。",
    "你要是不困，我陪你再多亮一会儿。",
]
NOTE_MORNING = [
    "早呀，先喝口水。",
    "白米饭煮上了吗？",
    "外面天亮得越来越晚了。",
    "新的一天，慢慢来。",
]
NOTE_DAY = [
    "中午记得吃饭，别拿零食凑合。",
    "太阳出来了，屏幕有点反光吧。",
    "忙里偷个闲，摸摸尾巴。",
    "下午容易困，站起来走两步。",
]
NOTE_EVENING = [
    "天黑啦，灯记得开着。",
    "晚饭吃了吗？",
    "今天过得怎么样呀。",
    "晚上凉，把外套穿上。",
]


NOTE_POOL_JSON = os.path.join(_BASE, "note_pool.json")
NOTE_STATE = os.path.join(_BASE, "note_state.json")
_daily_cache = {"mtime": None, "data": None}


def _slot_of(h):
    if h < 5:
        return "night"
    if h < 9:
        return "morning"
    if h < 18:
        return "day"
    return "evening"


def _daily_pool():
    try:
        mt = os.path.getmtime(NOTE_POOL_JSON)
    except Exception:
        return None
    if _daily_cache["mtime"] == mt:
        return _daily_cache["data"]
    try:
        with open(NOTE_POOL_JSON, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    _daily_cache["mtime"] = mt
    _daily_cache["data"] = data
    return data


def generate_ai_note(cfg=None, slot=None):
    """可选：调用 DeepSeek / OpenAI 兼容接口生成一句简短的每日语录。

    优先读取 board.config.json 的 ai_note 配置，也支持环境变量 DEEPSEEK_API_KEY / OPENAI_API_KEY。
    未启用或未填 Key 时返回 (None, reason)，不影响本地语录池和外部 dsh 写入。
    """
    if cfg is None:
        cfg = load_config()
    ai = cfg.get("ai_note") if isinstance(cfg, dict) else None
    ai = ai if isinstance(ai, dict) else {}
    api_key = (ai.get("api_key") or os.environ.get("DEEPSEEK_API_KEY")
               or os.environ.get("OPENAI_API_KEY") or "").strip()
    if not api_key:
        return None, "未配置 API Key"
    api_base = (ai.get("api_base") or "https://api.deepseek.com/v1").rstrip("/")
    model = (ai.get("model") or "deepseek-chat").strip()
    slot_name = {"night": "深夜", "morning": "清晨", "day": "白天", "evening": "傍晚"}.get(
        slot or _slot_of(datetime.now().hour), "日常")
    prompt = (ai.get("prompt") or
              "请写一句适合展示在电子墨水屏桌面看板上的简短中文提醒或语录（15~28字，温暖克制、不带引号、不带表情符号）。").strip()
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"当前时段：{slot_name}，日期：{datetime.now().strftime('%Y-%m-%d')}，请生成一句新的看板语录。"},
        ],
        "max_tokens": 80,
        "temperature": 0.9,
    }
    req = urllib.request.Request(
        api_base + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + api_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
        text = (((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        text = text.strip('“”"\' \n\r')
        if not text:
            return None, "接口返回内容为空"
        return text[:60], None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


def refresh_note(force_ai=False):
    """换一句新的话写进 note.txt，返回新句子。

    优先级：
    1. 若启用了内置 ai_note（或 force_ai=True）且已配置 API Key，调用 AI 生成新语录；
    2. 否则优先用 note_pool.json 里当天那批（兼容外部 dsh 定时写入）；
    3. 兜底使用内置本地语录池，按时段「洗牌不重复」轮换。
    """
    import random
    now = datetime.now()
    slot = _slot_of(now.hour)
    today = now.strftime("%Y-%m-%d")

    cfg = load_config()
    ai_cfg = cfg.get("ai_note") if isinstance(cfg, dict) else None
    ai_enabled = bool(isinstance(ai_cfg, dict) and ai_cfg.get("enabled"))
    if force_ai or ai_enabled:
        ai_text, _err = generate_ai_note(cfg, slot=slot)
        if ai_text:
            try:
                with open(NOTE_FILE, "w", encoding="utf-8") as f:
                    f.write(ai_text)
                st = {"date": today, "slot": slot, "at": now.strftime("%Y-%m-%d %H:%M"), "source": "ai"}
                with open(NOTE_STATE, "w", encoding="utf-8") as f:
                    json.dump(st, f, ensure_ascii=False)
                return ai_text
            except Exception:
                pass

    pool = None
    d = _daily_pool()
    if d and d.get("date") == today:
        lines = (d.get("slots") or {}).get(slot) or []
        lines = [x for x in lines if isinstance(x, str) and x.strip()]
        if lines:
            pool = lines
    if not pool:
        pool = NOTE_POOL + {"night": NOTE_NIGHT, "morning": NOTE_MORNING,
                            "day": NOTE_DAY, "evening": NOTE_EVENING}[slot]

    cur = ""
    try:
        with open(NOTE_FILE, encoding="utf-8") as f:
            cur = f.read().strip()
    except Exception:
        pass
    bak = NOTE_FILE + ".bak"
    if cur and not os.path.exists(bak):
        try:
            with open(bak, "w", encoding="utf-8") as f:
                f.write(cur)
        except Exception:
            pass

    st = {}
    try:
        with open(NOTE_STATE, encoding="utf-8") as f:
            st = json.load(f)
    except Exception:
        pass
    if not isinstance(st, dict) or st.get("date") != today:
        st = {"date": today, "used": {}}
    used = set()
    for i in (st.get("used") or {}).get(slot, []):
        if isinstance(i, int) and 0 <= i < len(pool):
            used.add(i)
    idx = [i for i in range(len(pool)) if i not in used]
    if len(idx) <= 1:
        used = set()
        idx = list(range(len(pool)))
    cand = [i for i in idx if pool[i] != cur] or idx or [0]
    i = random.choice(cand)
    used.add(i)
    st.setdefault("used", {})[slot] = sorted(used)
    st["slot"] = slot
    st["at"] = now.strftime("%Y-%m-%d %H:%M")
    try:
        with open(NOTE_STATE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
    except Exception:
        pass

    pick = pool[i]
    try:
        with open(NOTE_FILE, "w", encoding="utf-8") as f:
            f.write(pick)
    except Exception:
        return None
    return pick


def note_slot_tick():
    """早上/中午/傍晚换段时自动换一句，别让晚上还挂着中午的话。"""
    now = datetime.now()
    slot = _slot_of(now.hour)
    try:
        with open(NOTE_STATE, encoding="utf-8") as f:
            st = json.load(f)
    except Exception:
        st = {}
    if (not isinstance(st, dict) or st.get("date") != now.strftime("%Y-%m-%d")
            or st.get("slot") != slot):
        refresh_note()


def _note_slot_worker():
    while True:
        try:
            note_slot_tick()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(60)


WMO = {
    0: "晴", 1: "少云", 2: "多云", 3: "阴", 45: "雾", 48: "雾凇",
    51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨", 56: "冻雨", 57: "冻雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "阵雨", 81: "阵雨", 82: "强阵雨", 85: "阵雪", 86: "阵雪",
    95: "雷阵雨", 96: "雷阵雨", 99: "雷阵雨",
}
RAIN_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}


def _fetch_weather():
    url = ("https://api.open-meteo.com/v1/forecast?latitude=26.07&longitude=119.30"
           "&current=temperature_2m,relative_humidity_2m,weather_code,precipitation"
           "&minutely_15=precipitation"
           "&hourly=temperature_2m,precipitation_probability"
           "&daily=sunrise,sunset,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
           "&timezone=Asia%2FShanghai&forecast_days=3&forecast_minutely_15=24&forecast_hours=24")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=6) as r:
        return json.loads(r.read().decode("utf-8"))


def _hour_series(hourly):
    times = hourly.get("time", [])
    temps = hourly.get("temperature_2m", [])
    pops = hourly.get("precipitation_probability", [])
    out = []
    for t, tp, pp in list(zip(times, temps, pops))[:24]:
        if tp is None:
            continue
        out.append((t[11:16], float(tp), int(pp or 0)))
    return out


def _daily_series(daily):
    out = []
    times = daily.get("time", [])
    for i in range(len(times)):
        try:
            out.append({
                "date": times[i],
                "high": daily["temperature_2m_max"][i],
                "low": daily["temperature_2m_min"][i],
                "pop": daily.get("precipitation_probability_max", [0] * 3)[i],
            })
        except Exception:
            pass
    return out


def _fmt_hours(delta_seconds):
    m = int(abs(delta_seconds) // 60)
    if m < 60:
        return "%d 分钟" % m
    return "%d 小时 %d 分" % (m // 60, m % 60)


def _rain_text(minutely):
    """根据未来 6 小时的 15 分钟降水，判断雨什么时候停/来。"""
    now = datetime.now()
    times = [datetime.strptime(t, "%Y-%m-%dT%H:%M") for t in minutely.get("time", [])]
    precs = minutely.get("precipitation", [])
    pairs = [(t, p or 0.0) for t, p in zip(times, precs) if t >= now.replace(second=0, microsecond=0)]
    if not pairs:
        return ""
    wet_now = pairs[0][1] >= 0.05
    if wet_now:
        for t, v in pairs:
            if v < 0.05:
                return "雨大概还能下 %s" % _fmt_hours((t - now).total_seconds())
        return "这雨一时半会儿停不了"
    for t, v in pairs:
        if v >= 0.15:
            return "约 %s后开始下雨" % _fmt_hours((t - now).total_seconds())
    return "六小时内没有雨"


def _rain_series(minutely, hours=6):
    """未来 N 小时每 15 分钟的降水量，详情页画小柱用。"""
    now = datetime.now()
    times = [datetime.strptime(t, "%Y-%m-%dT%H:%M") for t in minutely.get("time", [])]
    precs = minutely.get("precipitation", [])
    out = []
    for t, p in zip(times, precs):
        if t < now.replace(second=0, microsecond=0):
            continue
        if len(out) >= hours * 4:
            break
        out.append((t.strftime("%H:%M"), float(p or 0.0)))
    return out


def weather():
    now = time.time()
    if WEATHER_CACHE["data"] and now - WEATHER_CACHE["at"] < 600:
        return WEATHER_CACHE["data"]
    try:
        j = _fetch_weather()
        cur = j["current"]
        day = j["daily"]
        code = int(cur.get("weather_code") or 0)
        data = {
            "temp": cur.get("temperature_2m"),
            "code": code,
            "type": WMO.get(code, "阴晴不定"),
            "raining": code in RAIN_CODES or (cur.get("precipitation") or 0) > 0.05,
            "humidity": int(cur.get("relative_humidity_2m") or 0),
            "high": day["temperature_2m_max"][0],
            "low": day["temperature_2m_min"][0],
            "sunrise": day["sunrise"][0],
            "sunset": day["sunset"][0],
            "rain": _rain_text(j.get("minutely_15", {})),
            "minutely": _rain_series(j.get("minutely_15", {})),
            "hourly": _hour_series(j.get("hourly", {})),
            "days": _daily_series(j.get("daily", {})),
        }
        WEATHER_CACHE.update(at=now, data=data)
        return data
    except Exception:
        # 拿不到新数据就先接着用上一回，并把下次重试推到 5 分钟后，
        # 免得每一次刷页面都在这儿等满超时。
        if WEATHER_CACHE["data"]:
            WEATHER_CACHE["at"] = now - 300
        return WEATHER_CACHE["data"]


DEFAULT_PHOTO_FILE = os.path.join(_BASE, "assets", "default-avatar.png")
_photo_cache = {"key": None, "img": None}


def _resolve_photo_path():
    """优先使用用户自定义的 board/photo.*，否则回退到内置默认头像。"""
    for name in ("photo.png", "photo.jpg", "photo.jpeg", "photo.webp"):
        p = os.path.join(_BASE, name)
        if os.path.isfile(p):
            return p
    if os.path.isfile(DEFAULT_PHOTO_FILE):
        return DEFAULT_PHOTO_FILE
    alt = os.path.join(_BASE, "default-avatar.png")
    if os.path.isfile(alt):
        return alt
    return None


def photo():
    p = _resolve_photo_path()
    if not p:
        return None
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return None
    key = (p, mt)
    if _photo_cache.get("key") == key and _photo_cache.get("img") is not None:
        return _photo_cache["img"]
    try:
        raw = Image.open(p).convert("RGBA")
        im = Image.new("RGB", raw.size, (255, 255, 255))
        im.paste(raw, mask=raw.split()[3])  # 透明底铺白，避免墨水屏发黑
        w, h = im.size
        if w != h:
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            im = im.crop((left, top, left + side, top + side))
        if im.size != (160, 160):
            im = im.resize((160, 160), Image.LANCZOS)
        _photo_cache["key"] = key
        _photo_cache["img"] = im
        return im
    except Exception:
        return None


def wrap_text(d, text, fnt, maxw):
    lines, cur = [], ""
    for ch in text.replace("\r", ""):
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        trial = cur + ch
        if d.textlength(trial, font=fnt) > maxw and cur:
            if ch in "。，、！？；：）》”…":
                cur = trial  # 标点跟着上一行走，不另起一行
                lines.append(cur)
                cur = ""
            else:
                lines.append(cur)
                cur = ch
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


# ---------- 组件 ----------
def section(d, x, y, text, w=None, gap=32, tsize=24):
    d.text((x, y), text, font=font(tsize, True), fill=BLACK)
    if gap and gap > 0:
        d.line((x, y + gap, (w or W - 20), y + gap), fill=LIGHT, width=1)


def bars(d, x, y, w, h, values, labels, show_values=False):
    d.line((x, y + h, x + w, y + h), fill=BLACK, width=2)
    n = len(values)
    if not n:
        return
    vmax = max(values + [0.001])
    slot = w / n
    bw = slot * 0.56
    for i, v in enumerate(values):
        cx = x + slot * i + slot / 2
        # 平方根归一化：最高柱永不溢出，同时避免单日异常高消费把平时柱子压成细条
        bh = 0 if v <= 0 else max(3, int(h * ((v / vmax) ** 0.5)))
        d.rectangle((cx - bw / 2, y + h - bh, cx + bw / 2, y + h), fill=BLACK)
        if show_values:
            lab = "%.0f" % v if v >= 100 else "%.1f" % v
            d.text((cx - d.textlength(lab, font=font(12)) / 2, y + h - bh - 16),
                   lab, font=font(12), fill=GRAY)
        lsz = 24 if len(str(labels[i])) <= 3 else 12
        d.text((cx - d.textlength(labels[i], font=font(lsz)) / 2, y + h + 4),
               labels[i], font=font(lsz), fill=BLACK if lsz >= 24 else GRAY)


def lines_chart(d, x, y, w, h, series, right_labels):
    d.line((x, y, x, y + h), fill=LIGHT, width=1)
    d.line((x, y + h, x + w, y + h), fill=LIGHT, width=1)
    for frac, text in ((0.0, right_labels[0]), (0.5, right_labels[1]), (1.0, right_labels[2])):
        yy = y + h - int(h * frac)
        d.line((x, yy, x + w, yy), fill=(232, 232, 232), width=1)
        d.text((x + w + 4, yy - 8), text, font=font(12), fill=LIGHT)
    for points, dashed in series:
        if len(points) < 2:
            continue
        step = w / (len(points) - 1)
        pts = [(x + step * i, y + h - h * min(1.0, max(0.0, p))) for i, p in enumerate(points)]
        if dashed:
            for i in range(0, len(pts) - 1, 2):
                d.line((pts[i], pts[i + 1]), fill=GRAY, width=2)
        else:
            d.line(pts, fill=BLACK, width=3)


# ---------- 整页 ----------
CONFIG_JSON = _local("board.config.json", os.path.join(_BASE, "board.config.json"))

DEFAULT_CONFIG = {
    "version": 1,
    "city": "福州",
    "left": {
        "top": {"module": "clock", "detail": "calendar"},
        "bottom": {"module": "weather", "detail": "weather"},
    },
    "right": [
        {"module": "token"},
        {"module": "perf"},
        {"module": "note"},
    ],
    "stock": {"codes": ["sh000001", "sz399001", "sh600519", "sz000858"]},
    "todo": ["给 Kindle 充满电", "看一眼明天的课"],
    "sticky": "别熬夜，屏幕暗一点，眼睛要紧。",
    "countdown": {"title": "寒假放假", "date": "2027-01-15"},
    "news": {"source": "tech"},
    "ai_note": {
        "enabled": False,
        "api_base": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "api_key": "",
        "prompt": "请写一句适合展示在电子墨水屏桌面看板上的简短中文提醒或语录（15~28字，温暖克制、不带引号、不带表情符号）。",
    },
}

_config_cache = {"mtime": None, "cfg": None}

# 右边三格只放内容模块；时钟、天气固定在左边，日历从时钟点进去看
RIGHT_ALLOWED = {"token", "perf", "stock", "nextclass", "todo", "sticky", "note",
                 "countdown", "music", "news", "frame"}


def load_config():
    """读 board.config.json；缺失或解析失败就回落默认布局。"""
    try:
        mt = os.path.getmtime(CONFIG_JSON)
    except OSError:
        return copy.deepcopy(DEFAULT_CONFIG)
    if _config_cache["mtime"] == mt and _config_cache["cfg"] is not None:
        return _config_cache["cfg"]
    try:
        with open(CONFIG_JSON, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return copy.deepcopy(DEFAULT_CONFIG)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        for k, v in raw.items():
            if v is not None:
                cfg[k] = v
    if not isinstance(cfg.get("right"), list):
        cfg["right"] = copy.deepcopy(DEFAULT_CONFIG["right"])
    cfg["right"] = (list(cfg["right"]) + [None, None, None])[:3]
    for i, slot in enumerate(cfg["right"]):
        mid = slot.get("module") if isinstance(slot, dict) else None
        if mid not in RIGHT_ALLOWED:
            cfg["right"][i] = copy.deepcopy(DEFAULT_CONFIG["right"][i])
    if not isinstance(cfg.get("left"), dict):
        cfg["left"] = copy.deepcopy(DEFAULT_CONFIG["left"])
    _config_cache["mtime"] = mt
    _config_cache["cfg"] = cfg
    return cfg


def _normalize_todos(raw):
    """兼容旧版纯字符串待办与新版带截止日期/完成状态的对象列表。"""
    out = []
    for item in (raw or []):
        if isinstance(item, dict):
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            due = str(item.get("due") or "").strip()[:10]
            done = bool(item.get("done"))
            out.append({"title": title, "due": due, "done": done})
        else:
            title = str(item or "").strip()
            if title:
                out.append({"title": title, "due": "", "done": False})
    return out


def _due_badge(due_str):
    """把 YYYY-MM-DD 转为墨水屏短倒计时标签与排序权重。"""
    if not due_str:
        return "", 9999
    try:
        due_d = datetime.strptime(due_str, "%Y-%m-%d").date()
    except ValueError:
        return due_str, 9998
    diff = (due_d - datetime.now().date()).days
    if diff < 0:
        return "逾期", diff
    if diff == 0:
        return "今天", 0
    if diff == 1:
        return "明天", 1
    return "D-%d" % diff, diff


def save_board_config(patch):
    """网页控制台 / 桌面配置程序 / Android 伴侣 App 保存配置。"""
    cfg = copy.deepcopy(load_config())
    if any(k in patch for k in ("right", "left", "note_pool", "refresh_seconds", "ai_note", "countdown", "news")):
        for k, v in patch.items():
            if v is not None:
                cfg[k] = _normalize_todos(v) if k == "todo" else v
    else:
        if isinstance(patch.get("city"), str) and patch["city"].strip():
            cfg["city"] = patch["city"].strip()
        if isinstance(patch.get("sticky"), str):
            cfg["sticky"] = patch["sticky"].strip()
        if isinstance(patch.get("todo"), list):
            cfg["todo"] = _normalize_todos(patch["todo"])
        if isinstance(patch.get("stock_codes"), list):
            cfg.setdefault("stock", {})["codes"] = [str(c).strip() for c in patch["stock_codes"] if str(c).strip()]
    tmp = CONFIG_JSON + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_JSON)
    _config_cache["mtime"] = None
    _config_cache["cfg"] = None
    return load_config()


# 槽位（800x600 横图坐标：x0, y0, x1, y1）。左两个钉死，右边三个可换模块。
SLOT_TOP = (20, 0, 340, 250)
SLOT_BOTTOM = (20, 250, 340, 600)
SLOT_RIGHT = ((346, 0, 784, 222), (346, 226, 784, 412), (346, 416, 784, 600))


def _slot_to_region(box):
    """横图矩形 → 竖图 600x800 点击区 [px, py, w, h]（PIL rotate(-90) 顺时针）。"""
    x0, y0, x1, y1 = box
    return [int(H - y1), int(x0), int(y1 - y0), int(x1 - x0)]


def _mod_clock(d, img, box, cfg):
    x, y, x1, y1 = box
    now = datetime.now()
    d.text((x - 2, y + 18), now.strftime("%H:%M"), font=font(108, True), fill=BLACK)
    d.text((x + 4, y + 150), now.strftime("%Y-%m-%d"), font=font(24), fill=BLACK)
    d.text((x + 4, y + 188), "星期" + "一二三四五六日"[now.weekday()], font=font(24), fill=GRAY)


def _mod_weather(d, img, box, cfg):
    x, y, x1, y1 = box
    wx = weather()
    section(d, x + 4, y + 14, "天气 · " + (cfg.get("city") or "本地"), 324, gap=0, tsize=24)
    if not wx:
        d.text((x + 4, y + 60), "天气没取到", font=font(24), fill=GRAY)
        return
    t = wx.get("temp")
    temp_txt = "--"
    if isinstance(t, (int, float)):
        temp_txt = "%.0f°" % t if abs(t - round(t)) < 0.15 else "%.1f°" % t
    # 4 字符以上温度（如 10.8° / -12°）自动用 72px（6x12 整数倍），防止 ° 与右侧天气文字重叠
    tsz = 72 if len(temp_txt) >= 4 else 108
    ty = y + (72 if tsz == 72 else 50)
    d.text((x - 2, ty), temp_txt, font=font(tsz, True), fill=BLACK)
    tw = d.textlength(temp_txt, font=font(tsz, True))
    tx = min(x + int(tw) + 14, x1 - 110)
    d.text((tx, y + 76), wx["type"], font=font(36, True), fill=BLACK)
    rng = "%.0f° ~ %.0f°" % (wx["low"], wx["high"])
    d.text((tx, y + 122), rng, font=font(24), fill=GRAY)
    yy = y + 178
    if wx.get("rain"):
        d.text((x + 4, yy), wx["rain"], font=font(24, True), fill=BLACK)
        yy += 38
    d.text((x + 4, yy), "湿度 %d%%" % wx["humidity"], font=font(24), fill=GRAY)
    yy += 34
    try:
        sr = datetime.strptime(wx["sunrise"], "%Y-%m-%dT%H:%M")
        sn = datetime.strptime(wx["sunset"], "%Y-%m-%dT%H:%M")
        d.text((x + 4, yy), "日出 %s  日落 %s" % (sr.strftime("%H:%M"), sn.strftime("%H:%M")),
               font=font(24), fill=GRAY)
        yy += 34
        now2 = datetime.now()
        target, label = (sr, "日出") if now2 < sr else (sn, "日落")
        if now2 > sn:
            target, label = sr + timedelta(days=1), "日出"
        d.text((x + 4, yy), "距%s还有 %s" % (label, _fmt_hours((target - now2).total_seconds())),
               font=font(24), fill=GRAY)
    except Exception:
        pass


def _mod_token(d, img, box, cfg):
    x, y, x1, y1 = box
    h = y1 - y
    j = read_usage()
    now = datetime.now()
    section(d, x + 20, y + 8, "TOKEN · 近 7 天（元）")
    if not j:
        d.text((x + 20, y + 54), "未检测到 usage.json", font=font(20, True), fill=BLACK)
        d.text((x + 20, y + 88), "需配合外部工具（如 dsh）导出用量数据", font=font(16), fill=GRAY)
        d.text((x + 20, y + 114), "也可在看板控制台切换为性能/待办/课表模块", font=font(15), fill=GRAY)
        return
    costs = daily_costs(j, 7)
    vals = [c for _, c in costs]
    wd_names = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
    today_d = now.date()
    labs = [wd_names[(today_d - timedelta(days=len(costs) - 1 - idx)).weekday()]
            for idx in range(len(costs))]
    barh = max(48, min(74, h - 144))
    bars(d, x + 36, y + 40, 392, barh, vals, labs, show_values=False)
    bal, today = j.get("lastBalance"), j.get("todayUsage")
    su = session_usage(j)
    mins = now.hour * 60 + now.minute
    low = 30 <= mins < 510
    l1 = "今日 %s，七天 %s" % (
        "¥%.2f" % today if today is not None else "-",
        "¥%.2f" % sum(vals))
    l1y = y + 40 + barh + 34
    d.text((x + 20, l1y), l1, font=font(18), fill=BLACK)
    d.text((x1 - 92, l1y - 4), "（%s）" % ("谷" if low else "峰"), font=font(22, True), fill=BLACK)
    bal_txt = "余额 %s" % ("¥%.2f" % bal if bal is not None else "-")
    d.text((x + 20, l1y + 30), bal_txt, font=font(20), fill=BLACK)
    if su is not None:
        bx = x + 20 + int(d.textlength(bal_txt, font=font(20))) + 34
        d.text((bx, l1y + 30), "本对话 ¥%.2f" % su["cost"], font=font(20), fill=BLACK)


def _mod_perf(d, img, box, cfg):
    x, y, x1, y1 = box
    with _lock:
        ss = list(SAMPLES)
    section(d, x + 22, y + 20, "性能 · 近 %d 分钟" % max(1, len(ss) // 2), gap=0, tsize=24)
    cur_cpu = ss[-1][1] if ss else 0.0
    cur_mem = ss[-1][2] if ss else 0.0
    bx0, bw = x + 162, 256
    for k, (val, name) in enumerate(((cur_cpu, "CPU"), (cur_mem, "MEM"))):
        ry = y + 72 + k * 48
        d.text((x + 22, ry - 2), name, font=font(24), fill=BLACK)
        d.text((x + 86, ry - 2), "%.0f%%" % val, font=font(24, True), fill=BLACK)
        d.rectangle((bx0, ry, bx0 + bw, ry + 22), outline=BLACK, width=2, fill=WHITE)
        fill_w = max(0, int((bw - 4) * min(1.0, val / 100.0)))
        if fill_w > 0:
            d.rectangle((bx0 + 2, ry + 2, bx0 + 2 + fill_w, ry + 20), fill=BLACK)


def _mod_note(d, img, box, cfg):
    x, y, x1, y1 = box
    ph = photo()
    max_w = 248 if ph is not None else 390
    note, note_at = read_note()
    lines = wrap_text(d, note, font(24), max_w)
    yy = y + 18
    shown = lines[:4]
    if len(lines) > 4 and shown:
        shown[-1] = shown[-1][:-1] + "…"
    for ln in shown:
        d.text((x + 22, yy), ln, font=font(24), fill=BLACK)
        yy += 32
    if note_at:
        lbl = "写于 " + note_at.strftime("%m-%d %H:%M")
        d.text((x + 22, y1 - 24), lbl, font=font(12), fill=GRAY)
    if ph is not None:
        img.paste(ph, (x + 274, y + 14))


def _mod_placeholder(d, img, box, cfg, mid=""):
    x, y, x1, y1 = box
    d.text((x + 20, y + 20), "（%s 模块还没做）" % (mid or "空槽位"), font=font(20), fill=GRAY)


MODULES = {}


def _draw_module(d, img, mid, box, cfg):
    mod = MODULES.get(mid or "")
    if mod is None:
        _mod_placeholder(d, img, box, cfg, mid)
        return
    try:
        mod["draw"](d, img, box, cfg)
    except Exception as exc:
        print("module %s failed: %r" % (mid, exc))
        _mod_placeholder(d, img, box, cfg, mid)


def render_board(cfg=None):
    cfg = cfg if cfg is not None else load_config()
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)

    # 方案 C：2px 纯黑高对比度纵横网格线（专为 167 PPI 墨水屏桌面远看优化）
    d.line((348, 18, 348, H - 18), fill=BLACK, width=2)
    d.line((20, 250, 334, 250), fill=BLACK, width=2)
    d.line((364, 224, W - 20, 224), fill=BLACK, width=2)
    d.line((364, 414, W - 20, 414), fill=BLACK, width=2)

    left = cfg.get("left") or {}
    top = left.get("top") or {}
    bottom = left.get("bottom") or {}
    _draw_module(d, img, top.get("module"), SLOT_TOP, cfg)
    _draw_module(d, img, bottom.get("module"), SLOT_BOTTOM, cfg)
    for i, box in enumerate(SLOT_RIGHT):
        slot = cfg["right"][i] or {}
        _draw_module(d, img, slot.get("module"), box, cfg)
    return img


def render_board_98():
    """横版布局，用 Zpix 像素字体（Win98 味）；缺少 zpix.ttf 时自动回退默认字体。"""
    global FONT, FONT_B
    of, ofb = FONT, FONT_B
    zp = os.path.join(_BASE, "zpix.ttf")
    if os.path.isfile(zp):
        FONT = zp
        FONT_B = zp
        _fonts.clear()
    try:
        img = render_board()
    finally:
        FONT, FONT_B = of, ofb
        _fonts.clear()
    return img

# ---------- 详情页（给 Kindle 上的 KOReader 插件用）----------
ZPIX = os.path.join(_BASE, "zpix.ttf")


def _zpix_ctx():
    """临时把默认字体换成 Zpix（若存在），返回还原函数。"""
    global FONT, FONT_B
    of, ofb = FONT, FONT_B
    if os.path.isfile(ZPIX):
        FONT = FONT_B = ZPIX
        _fonts.clear()

    def restore():
        global FONT, FONT_B
        FONT, FONT_B = of, ofb
        _fonts.clear()
    return restore


def _detail_frame(d, title, sub=""):
    d.text((24, 8), title, font=font(32, True), fill=BLACK)
    if sub:
        tw = d.textlength(title, font=font(32, True))
        d.text((24 + int(tw) + 18, 20), sub, font=font(18), fill=GRAY)
    d.line((24, 58, W - 24, 58), fill=LIGHT, width=1)


def render_detail_token():
    now = datetime.now()
    j = read_usage()
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    _detail_frame(d, "TOKEN · 近 7 天（元）", now.strftime("%Y-%m-%d %H:%M"))

    costs = daily_costs(j, 7)
    vals = [v for _, v in costs]
    labs = [l for l, _ in costs]
    x0, base, maxh = 60, 300, 170
    right = W - 60
    vmax = max(vals + [0.001])
    slot = (right - x0) / len(vals)
    bw = slot * 0.5
    d.line((x0, base, right, base), fill=LIGHT, width=2)
    for i, v in enumerate(vals):
        cx = x0 + slot * i + slot / 2
        bh = 0 if v <= 0 else max(3, int(maxh * v / vmax))
        d.rectangle((cx - bw / 2, base - bh, cx + bw / 2, base), fill=BLACK)
        lab = "%.2f" % v
        d.text((cx - d.textlength(lab, font=font(18)) / 2, base - bh - 26),
               lab, font=font(18), fill=BLACK)
        d.text((cx - d.textlength(labs[i], font=font(16)) / 2, base + 8),
               labs[i], font=font(16), fill=GRAY)

    bal, today = j.get("lastBalance"), j.get("todayUsage")
    su = session_usage(j)
    total = sum(vals)
    cells = [
        ("余额", "¥%.2f" % bal if bal is not None else "-"),
        ("今日", "¥%.2f" % today if today is not None else "-"),
        ("本对话", "¥%.2f" % su["cost"] if su else "-"),
        ("七天合计", "¥%.2f" % total),
        ("日均", "¥%.2f" % (total / 7)),
        ("本对话 token", fmt_tokens(su["tokens"]) if su else "-"),
    ]
    for k, (name, val) in enumerate(cells):
        x = 60 + (k % 3) * 240
        y = 326 + (k // 3) * 52
        d.text((x, y), name, font=font(17), fill=GRAY)
        d.text((x, y + 22), val, font=font(26, True), fill=BLACK)

    # 今天各小时的花费
    hbase, hmax = 512, 54
    hours = [0.0] * 24
    for ev in j.get("events", []):
        dt = _event_dt(ev)
        if dt is None:
            continue
        if dt.date() == now.date():
            hours[dt.hour] += float(ev.get("cost") or 0.0)
    hud = max(hours + [0.001])
    hx0, hx1 = 60, W - 60
    hstep = (hx1 - hx0) / 24.0
    d.text((60, 434), "今天各小时 · 元", font=font(17), fill=GRAY)
    for h, v in enumerate(hours):
        cx = hx0 + hstep * h + hstep / 2
        bh = 0 if v <= 0 else max(2, int(hmax * v / hud))
        d.rectangle((cx - hstep * 0.35, hbase - bh, cx + hstep * 0.35, hbase), fill=BLACK)
        if h % 4 == 0:
            d.text((cx - d.textlength("%d" % h, font=font(14)) / 2, hbase + 4),
                   "%d" % h, font=font(14), fill=GRAY)
    d.line((hx0, hbase, hx1, hbase), fill=LIGHT, width=1)

    mins = now.hour * 60 + now.minute
    low = 30 <= mins < 510
    d.text((60, 566), "当前%s价 · 到 08:30 半价 · %s" %
           ("谷" if low else "峰", now.strftime("%H:%M")), font=font(15), fill=GRAY)
    return img


def render_detail_perf():
    now = datetime.now()
    with _lock:
        ss = list(SAMPLES)
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    span = max(1, len(ss) // 2)
    _detail_frame(d, "性能 · 近 %d 分钟" % span, now.strftime("%H:%M:%S"))

    cpu = [s[1] / 100.0 for s in ss] or [0.0, 0.0]
    mem = [s[2] / 100.0 for s in ss] or [0.0, 0.0]
    cur_cpu = ss[-1][1] if ss else 0.0
    cur_mem = ss[-1][2] if ss else 0.0

    d.text((60, 78), "CPU", font=font(22, True), fill=BLACK)
    d.text((60 + 66, 78), "%.0f%%" % cur_cpu, font=font(22, True), fill=BLACK)
    lines_chart(d, 100, 106, 610, 140, [(cpu, False)], ("100%", "50%", "0%"))

    d.text((60, 258), "MEM", font=font(22, True), fill=BLACK)
    d.text((60 + 66, 258), "%.0f%%" % cur_mem, font=font(22, True), fill=BLACK)
    lines_chart(d, 100, 286, 610, 140, [(mem, True)], ("100%", "50%", "0%"))

    down = up = 0.0
    if ss:
        down = sum(x[3] for x in ss) / len(ss)
        up = sum(x[4] for x in ss) / len(ss)

    d.line((60, 438, W - 60, 438), fill=LIGHT, width=1)
    try:
        vm = psutil.virtual_memory()
        d.text((60, 452), "内存  %.1f / %.1f GB" %
               (vm.used / 1073741824.0, vm.total / 1073741824.0),
               font=font(19), fill=BLACK)
    except Exception:
        pass
    try:
        du = psutil.disk_usage("C:\\")
        d.text((60, 480), "C 盘  %.1f / %.1f GB" %
               (du.used / 1073741824.0, du.total / 1073741824.0),
               font=font(19), fill=BLACK)
        bx0, bx1 = 300, W - 60
        d.rectangle((bx0, 486, bx1, 502), fill=LIGHT)
        fw = int((bx1 - bx0) * (du.used / float(du.total)))
        if fw > 0:
            d.rectangle((bx0, 486, bx0 + fw, 502), fill=BLACK)
    except Exception:
        pass
    d.text((60, 512), "网速  ↓ %.2f MB/s   ↑ %.2f MB/s" % (down, up),
           font=font(19), fill=BLACK)
    try:
        up_s = int((datetime.now() - datetime.fromtimestamp(psutil.boot_time())).total_seconds())
        d.text((60, 540), "开机 %d 小时 %d 分" % (up_s // 3600, (up_s % 3600) // 60),
               font=font(18), fill=GRAY)
    except Exception:
        pass
    d.text((60, 566), "采样点 %d · 每 30 秒一次 · %s" % (len(ss), now.strftime("%H:%M:%S")),
           font=font(15), fill=GRAY)
    return img


def render_detail_weather():
    now = datetime.now()
    wx = weather()
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    city = load_config().get("city") or "本地"
    _detail_frame(d, "天气 · " + city, now.strftime("%Y-%m-%d %H:%M"))
    if not wx:
        d.text((60, 200), "暂未获取到天气数据，请稍后重试。", font=font(24), fill=GRAY)
        return img

    t = wx.get("temp")
    temp_txt = "--"
    if isinstance(t, (int, float)):
        temp_txt = "%.0f°" % t if abs(t - round(t)) < 0.15 else "%.1f°" % t
    d.text((50, 66), temp_txt, font=font(108, True), fill=BLACK)
    tw = d.textlength(temp_txt, font=font(108, True))
    d.text((56 + tw - 28, 126), wx["type"], font=font(34, True), fill=BLACK)
    d.text((60, 200), "%.0f° ~ %.0f°    湿度 %d%%" % (wx["low"], wx["high"], wx["humidity"]),
           font=font(22), fill=GRAY)

    hours = wx.get("hourly") or []
    x0, x1 = 60, W - 60
    if hours:
        temps = [h[1] for h in hours]
        lo, hi = min(temps), max(temps)
        span = max(0.5, hi - lo)
        top, bot = 272, 372
        step = (x1 - x0) / max(1, len(hours) - 1)
        d.text((60, 244), "未来 24 小时温度  %.0f° ~ %.0f°" % (lo, hi),
               font=font(18), fill=BLACK)
        d.line((x0, bot, x1, bot), fill=LIGHT, width=1)
        pts = []
        for i, h in enumerate(hours):
            x = x0 + step * i
            y = bot - int((h[1] - lo) / span * (bot - top))
            pts.append((x, y))
        if len(pts) > 1:
            d.line(pts, fill=BLACK, width=2)
        for i, h in enumerate(hours):
            if i % 4 == 0:
                x, y = pts[i]
                d.ellipse((x - 3, y - 3, x + 3, y + 3), fill=BLACK)
                d.text((x - 18, bot + 6), h[0], font=font(13), fill=GRAY)

        d.text((60, 404), "降水概率", font=font(18), fill=BLACK)
        ptop, pbot = 424, 500
        for i, h in enumerate(hours):
            if h[2] <= 0:
                continue
            x = x0 + step * i
            bh = max(2, int((pbot - ptop) * h[2] / 100.0))
            d.rectangle((x - 5, pbot - bh, x + 5, pbot), fill=GRAY)
        d.line((x0, pbot, x1, pbot), fill=LIGHT, width=1)
    else:
        d.text((60, 300), wx.get("rain") or "六小时内没有雨", font=font(22), fill=GRAY)

    days = wx.get("days") or []
    labels = ["今天", "明天", "后天"]
    y = 516
    for i, dy in enumerate(days[:3]):
        try:
            d.text((x0, y), "%s  %.0f° ~ %.0f°   降水 %d%%" %
                   (labels[i], dy["low"], dy["high"], dy["pop"]),
                   font=font(19), fill=BLACK)
        except Exception:
            pass
        y += 26

    try:
        sr = datetime.strptime(wx["sunrise"], "%Y-%m-%dT%H:%M")
        ss2 = datetime.strptime(wx["sunset"], "%Y-%m-%dT%H:%M")
        d.text((420, 516), "日出 %s" % sr.strftime("%H:%M"), font=font(19), fill=GRAY)
        d.text((420, 542), "日落 %s" % ss2.strftime("%H:%M"), font=font(19), fill=GRAY)
    except Exception:
        pass
    return img


def render_detail_note():
    note, note_at = read_note()
    now = datetime.now()
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    _detail_frame(d, "大肥鱼想说")
    fn = font(26)
    yy = 92
    for ln in wrap_text(d, note, fn, 700):
        if yy > 500:
            break
        d.text((50, yy), ln, font=fn, fill=BLACK)
        yy += 40
    if note_at:
        d.text((50, 540), "写于 " + note_at.strftime("%Y-%m-%d %H:%M"), font=font(17), fill=GRAY)
    d.text((50, 566), "点首页右下角的头像，我就换一句新的话。", font=font(16), fill=GRAY)
    ph = photo()
    if ph is not None:
        d.rectangle((600, 74, 770, 244), outline=LIGHT, width=1)
        img.paste(ph.resize((160, 160), Image.LANCZOS), (605, 79))
    return img


SCHEDULE_ICS = _local("schedule.ics", os.path.join(_BASE, "schedule.ics"))
_sched_cache = {"mtime": None, "events": []}


def _ics_val(e, name):
    for k in e:
        if k == name or k.startswith(name + ";"):
            return e[k]
    return ""


def _ics_dt(s):
    s = (s or "").strip().replace("Z", "")
    if len(s) < 15:
        return None
    try:
        return datetime.strptime(s[:15], "%Y%m%dT%H%M%S")
    except Exception:
        return None


def _load_schedule():
    try:
        mt = os.path.getmtime(SCHEDULE_ICS)
    except Exception:
        return []
    if _sched_cache["mtime"] == mt:
        return _sched_cache["events"]
    try:
        raw = open(SCHEDULE_ICS, encoding="utf-8-sig").read().replace("\r\n", "\n")
    except Exception:
        return []
    lines = []
    for ln in raw.split("\n"):
        if ln[:1] in (" ", "\t") and lines:
            lines[-1] += ln[1:]
        else:
            lines.append(ln)
    events, cur = [], None
    for ln in lines:
        if ln == "BEGIN:VEVENT":
            cur = {}
        elif ln == "END:VEVENT":
            if cur:
                events.append(cur)
            cur = None
        elif cur is not None and ":" in ln:
            k, v = ln.split(":", 1)
            cur.setdefault(k, v)
    _sched_cache["mtime"] = mt
    _sched_cache["events"] = events
    return events


def _term_monday():
    ds = [_ics_dt(_ics_val(e, "DTSTART")) for e in _load_schedule()]
    ds = [x for x in ds if x]
    if not ds:
        return None
    d0 = min(ds)
    return (d0 - timedelta(days=d0.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)


def schedule_week(day=None):
    """本周（周一起）的课：[((开始, 时长, 名称, 地点, 节次段))]"""
    day = day or datetime.now()
    mon = (day - timedelta(days=day.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    nxt = mon + timedelta(days=7)
    rows = []
    for e in _load_schedule():
        name = _ics_val(e, "SUMMARY")
        d0 = _ics_dt(_ics_val(e, "DTSTART"))
        d1 = _ics_dt(_ics_val(e, "DTEND"))
        if not d0 or not d1 or not name:
            continue
        until = None
        rr = _ics_val(e, "RRULE")
        if "UNTIL=" in rr:
            until = _ics_dt(rr.split("UNTIL=", 1)[1].split(";")[0].rstrip("Z"))
            if until:
                until = until + timedelta(hours=8)  # UNTIL 是 UTC
        loc = _ics_val(e, "LOCATION")
        jie = _ics_val(e, "DESCRIPTION").replace("\\n", "|").split("|")[0].strip()
        cur, guard = d0, 0
        while cur < nxt and guard < 40:
            if until and cur > until:
                break
            if cur >= mon:
                rows.append((cur, d1 - d0, name, loc, jie))
            cur = cur + timedelta(days=7)
            guard += 1
    rows.sort(key=lambda r: r[0])
    return rows


def schedule_status():
    """给网页控制台看的课表状态。"""
    evs = _load_schedule()
    names = []
    for e in evs:
        nm = _ics_val(e, "SUMMARY")
        if nm and nm not in names:
            names.append(nm)
    tm = _term_monday()
    week_no = None
    if tm:
        week_no = (datetime.now() - tm).days // 7 + 1
    try:
        this_week = len(schedule_week())
    except Exception:
        this_week = 0
    return {"ok": True, "file": SCHEDULE_ICS, "exists": os.path.exists(SCHEDULE_ICS),
            "events": len(evs), "courses": names, "week_no": week_no,
            "this_week": this_week}


def save_schedule_ics(text):
    """接收上传的 ics：校验、备份旧文件、原子替换并清缓存。"""
    text = (text or "").lstrip("\ufeff").replace("\r\n", "\n")
    if "BEGIN:VCALENDAR" not in text or "BEGIN:VEVENT" not in text:
        raise ValueError("这不是 WakeUp 导出的日历文件（缺 BEGIN:VCALENDAR / VEVENT）")
    data = text.encode("utf-8")
    if len(data) > 3 * 1024 * 1024:
        raise ValueError("文件太大了，正常课表 ics 不到 200KB")
    try:
        if os.path.exists(SCHEDULE_ICS):
            with open(SCHEDULE_ICS, "rb") as fh:
                old = fh.read()
            with open(SCHEDULE_ICS + ".bak", "wb") as fh:
                fh.write(old)
    except OSError:
        pass
    tmp = SCHEDULE_ICS + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, SCHEDULE_ICS)
    _sched_cache["mtime"] = None
    _sched_cache["events"] = []
    return schedule_status()


def render_detail_schedule():
    now = datetime.now()
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    mon = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    sun = mon + timedelta(days=6)
    rows = schedule_week(now)
    byday = {}
    for r in rows:
        byday.setdefault(r[0].date(), []).append(r)

    tm = _term_monday()
    sub = "%s ~ %s" % (mon.strftime("%m-%d"), sun.strftime("%m-%d"))
    if tm and mon >= tm:
        sub += " · 第 %d 周" % ((mon - tm).days // 7 + 1)
    _detail_frame(d, "本周课表", sub)

    lines = []
    for i in range(7):
        day = mon + timedelta(days=i)
        lines.append(("day", day, None))
        cs = byday.get(day.date(), [])
        if not cs:
            lines.append(("none", day, None))
        for r in cs:
            lines.append(("cls", day, r))

    top, bot = 76, 546
    lh = int((bot - top) / max(1, len(lines)))
    lh = max(20, min(34, lh))
    y, today = top, now.date()
    for kind, day, r in lines:
        if y + lh > bot + 6:
            d.text((40, bot + 10), "还有课放不下，点开细看吧", font=font(15), fill=GRAY)
            break
        if kind == "day":
            d.rectangle((32, y - 3, W - 32, y + lh - 8), fill=(226, 226, 226))
            txt = "%s 周%s" % (day.strftime("%m-%d"), "一二三四五六日"[day.weekday()])
            d.text((40, y), txt, font=font(19, True), fill=BLACK)
            if day.date() == today:
                tw = d.textlength(txt, font=font(19, True))
                d.text((40 + int(tw) + 10, y + 3), "今天", font=font(15), fill=GRAY)
            d.line((40, y + lh - 7, W - 40, y + lh - 7), fill=LIGHT, width=1)
        elif kind == "none":
            d.text((76, y), "没课", font=font(17), fill=GRAY)
        else:
            st, dur, name, loc, jie = r
            d.text((76, y), st.strftime("%H:%M") + "-" + (st + dur).strftime("%H:%M"),
                   font=font(17), fill=BLACK)
            d.text((218, y + 2), jie, font=font(15), fill=GRAY)
            d.text((304, y), name, font=font(18, True), fill=BLACK)
            if loc:
                lf = font(14)
                lw = int(d.textlength(loc, font=lf))
                limit = W - 40 - 474
                while lw > limit and len(loc) > 3:
                    loc = loc[:-1]
                    lw = int(d.textlength(loc, font=lf))
                if lw > limit:
                    loc = "…"
                    lw = int(d.textlength(loc, font=lf))
                d.text((W - 40 - lw, y + 3), loc, font=lf, fill=GRAY)
        y += lh
    d.text((40, 566), "点任意处回到首页", font=font(15), fill=GRAY)
    return img


STOCK_CACHE = {"at": 0, "data": {}}
STOCK_TTL = 60


def _fnum(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def _stock_quote(codes):
    """腾讯行情：返回 {code: {name, price, prev, change, pct}}，60 秒缓存。"""
    now_ts = time.time()
    if now_ts - STOCK_CACHE["at"] < STOCK_TTL and STOCK_CACHE["data"]:
        return STOCK_CACHE["data"]
    out = {}
    if codes:
        try:
            url = "http://qt.gtimg.cn/q=" + ",".join(codes)
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            raw = urllib.request.urlopen(req, timeout=6).read().decode("gbk", "replace")
            for line in raw.split(";"):
                line = line.strip()
                if not line.startswith("v_") or "=" not in line:
                    continue
                code = line[2:line.index("=")]
                body = line[line.index('"') + 1:line.rindex('"')] if '"' in line else ""
                f = body.split("~")
                if len(f) < 33:
                    continue
                out[code] = {
                    "name": f[1],
                    "price": _fnum(f[3]),
                    "prev": _fnum(f[4]),
                    "open": _fnum(f[5]),
                    "change": _fnum(f[31]),
                    "pct": _fnum(f[32]),
                    "high": _fnum(f[33]) if len(f) > 33 else 0,
                    "low": _fnum(f[34]) if len(f) > 34 else 0,
                }
        except Exception as exc:
            print("stock fetch failed: %r" % exc)
    STOCK_CACHE["at"] = now_ts
    STOCK_CACHE["data"] = out
    return out


def schedule_on(day):
    """某一天的课：[{start, end, name, place, jie}]"""
    day = day or datetime.now()
    d0 = datetime(day.year, day.month, day.day)
    d1 = d0 + timedelta(days=1)
    out = []
    for start, dur, name, loc, jie in schedule_week(day):
        if d0 <= start < d1:
            out.append({"start": start, "end": start + dur, "name": name,
                        "place": loc, "jie": jie})
    return out


def _mod_stock(d, img, box, cfg):
    x, y, x1, y1 = box
    codes = (cfg.get("stock") or {}).get("codes") or []
    section(d, x + 20, y + 8, "股票 · 行情", gap=44, tsize=20)
    if not codes:
        d.text((x + 20, y + 58), "还没选股票，点我去设置。", font=font(19), fill=GRAY)
        return
    q = _stock_quote(codes)
    if not q:
        d.text((x + 20, y + 58), "行情没取到，等会儿再看。", font=font(19), fill=GRAY)
        return
    rowh = min(36, max(26, (y1 - y - 62) // max(1, len(codes))))
    for i, code in enumerate(codes):
        ry = y + 58 + i * rowh
        item = q.get(code)
        if not item:
            d.text((x + 20, ry), code, font=font(17), fill=GRAY)
            continue
        d.text((x + 20, ry), item["name"][:8], font=font(19), fill=BLACK)
        d.text((x + 200, ry), "%.2f" % item["price"], font=font(19, True), fill=BLACK)
        arrow = "▲" if item["pct"] > 0 else ("▼" if item["pct"] < 0 else "─")
        d.text((x + 292, ry), "%s %+.2f%%" % (arrow, item["pct"]), font=font(17), fill=BLACK)


def _home_courses():
    """首页要显示的课：今天的还没上完就显示今天剩下的，上完/没课才看明天。"""
    now = datetime.now()
    today = schedule_on(now)
    if today and now < max(c["end"] for c in today):
        return now, [c for c in today if c["end"] > now], "今天"
    tom = now + timedelta(days=1)
    return tom, schedule_on(tom), "明天"


def _mod_nextclass(d, img, box, cfg):
    x, y, x1, y1 = box
    section(d, x + 20, y + 8, "课程显示", gap=44, tsize=20)
    day, courses, which = _home_courses()
    d.text((x + 20, y + 56), "%s · %d-%02d-%02d 周%s" %
           (which, day.year, day.month, day.day, "一二三四五六日"[day.weekday()]),
           font=font(16), fill=GRAY)
    if not courses:
        tip = "今天没课啦，明天也没有～" if which == "明天" else "今天的课上完啦～"
        d.text((x + 20, y + 84), tip, font=font(19), fill=BLACK)
        return
    for i, c in enumerate(courses[:3]):
        ry = y + 82 + i * 34
        d.text((x + 20, ry), c["start"].strftime("%H:%M"), font=font(17), fill=GRAY)
        d.text((x + 92, ry - 2), c["name"][:16], font=font(19, True), fill=BLACK)
    if len(courses) > 3:
        d.text((x + 20, y + 82 + 3 * 34), "还有 %d 节" % (len(courses) - 3),
               font=font(16), fill=GRAY)


def _mod_todo(d, img, box, cfg):
    x, y, x1, y1 = box
    items = _normalize_todos(cfg.get("todo"))
    section(d, x + 22, y + 14, "日程 · 待办", gap=0, tsize=24)
    if not items:
        d.text((x + 22, y + 58), "暂无日程，在手机 App 添加。", font=font(24), fill=GRAY)
        return
    # 未完成优先，按截止日从近到远排
    ranked = sorted(
        items,
        key=lambda it: (1 if it["done"] else 0, _due_badge(it["due"])[1]),
    )
    for i, it in enumerate(ranked[:3]):
        ry = y + 54 + i * 40
        cb = (x + 22, ry + 4, x + 38, ry + 20)
        d.rectangle(cb, outline=BLACK, width=2, fill=BLACK if it["done"] else WHITE)
        badge, _w = _due_badge(it["due"])
        right_w = 0
        if badge and not it["done"]:
            bw = int(d.textlength(badge, font=font(24)))
            bx = x1 - bw - 14
            d.text((bx, ry), badge, font=font(24, True), fill=BLACK if _w <= 1 else GRAY)
            right_w = bw + 26
        max_title_w = max(120, (x1 - (x + 48)) - right_w - 8)
        title = it["title"]
        while len(title) > 1 and d.textlength(title, font=font(24)) > max_title_w:
            title = title[:-1]
        if title != it["title"]:
            title = title[:-1] + "…"
        d.text((x + 48, ry), title, font=font(24), fill=GRAY if it["done"] else BLACK)


def _mod_sticky(d, img, box, cfg):
    x, y, x1, y1 = box
    txt = (cfg.get("sticky") or "").strip()
    section(d, x + 20, y + 8, "便签", gap=44, tsize=20)
    if not txt:
        d.text((x + 20, y + 58), "点我写点什么。", font=font(19), fill=GRAY)
        return
    yy = y + 58
    for ln in wrap_text(d, txt, font(20), x1 - x - 40)[:4]:
        d.text((x + 20, yy), ln, font=font(20), fill=BLACK)
        yy += 26


# ---------- v1.7 新增个性模块：倒数日 / 正在播放 / 科技简讯 / 墨水屏相框 ----------
_media_cache = {"at": 0.0, "data": None}
_news_cache = {}
_frame_cache = {"key": None, "img": None}


def _mod_countdown(d, img, box, cfg):
    x, y, x1, y1 = box
    cd = cfg.get("countdown") if isinstance(cfg.get("countdown"), dict) else {}
    title = str(cd.get("title") or "目标倒数").strip()
    date_s = str(cd.get("date") or "").strip()
    section(d, x + 22, y + 14, "倒数日 · " + title[:12], gap=0, tsize=24)
    if not date_s:
        d.text((x + 22, y + 66), "未设置目标日期", font=font(24), fill=GRAY)
        return
    try:
        target = datetime.strptime(date_s[:10], "%Y-%m-%d").date()
        diff = (target - datetime.now().date()).days
    except ValueError:
        d.text((x + 22, y + 66), "日期格式应为 YYYY-MM-DD", font=font(24), fill=GRAY)
        return
    big = "TODAY" if diff == 0 else ("D-%d" % diff if diff > 0 else "+%dd" % (-diff))
    d.text((x + 22, y + 52), big, font=font(72, True), fill=BLACK)
    bw = int(d.textlength(big, font=font(72, True)))
    sub_x = min(x + 22 + bw + 18, x1 - 160)
    d.text((sub_x, y + 72), date_s[:10], font=font(24), fill=GRAY)
    hint = "就是今天！" if diff == 0 else ("还有 %d 天" % diff if diff > 0 else "已过去 %d 天" % (-diff))
    d.text((sub_x, y + 104), hint, font=font(24), fill=BLACK)


def get_media_info(force=False):
    now = time.time()
    if not force and _media_cache["data"] is not None and (now - _media_cache["at"]) < 6.0:
        return _media_cache["data"]
    info = {"title": "", "artist": "", "status": "Stopped"}
    if os.name == "nt":
        import subprocess
        ps = (
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime;"
            "$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0];"
            "$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime];"
            "$op = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync();"
            "$t = $asTask.MakeGenericMethod([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]).Invoke($null, @($op));"
            "$t.Wait(1500) | Out-Null;"
            "$s = $t.Result.GetCurrentSession();"
            "if ($s) {"
            "  $pb = $s.GetPlaybackInfo().PlaybackStatus.ToString();"
            "  $op2 = $s.TryGetMediaPropertiesAsync();"
            "  $t2 = $asTask.MakeGenericMethod([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties]).Invoke($null, @($op2));"
            "  $t2.Wait(1500) | Out-Null;"
            "  @{title=$t2.Result.Title;artist=$t2.Result.Artist;status=$pb} | ConvertTo-Json -Compress"
            "}"
        )
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True, text=True, timeout=4,
                creationflags=0x08000000, encoding="utf-8", errors="replace",
            )
            out = (r.stdout or "").strip()
            if out.startswith("{"):
                parsed = json.loads(out)
                info["title"] = str(parsed.get("title") or "").strip()
                info["artist"] = str(parsed.get("artist") or "").strip()
                info["status"] = str(parsed.get("status") or "Stopped").strip()
        except Exception:
            pass
    _media_cache["at"] = now
    _media_cache["data"] = info
    return info


def toggle_media_play_pause():
    if os.name == "nt":
        try:
            import ctypes
            VK_MEDIA_PLAY_PAUSE = 0xB3
            ctypes.windll.user32.keybd_event(VK_MEDIA_PLAY_PAUSE, 0, 0, 0)
            ctypes.windll.user32.keybd_event(VK_MEDIA_PLAY_PAUSE, 0, 2, 0)
            _media_cache["at"] = 0.0
            return True
        except Exception:
            return False
    return False


def _mod_music(d, img, box, cfg):
    x, y, x1, y1 = box
    m = get_media_info()
    st = m.get("status") or "Stopped"
    title = m.get("title") or ""
    artist = m.get("artist") or ""
    badge = "PLAYING" if st == "Playing" else ("PAUSED" if st == "Paused" else "IDLE")
    section(d, x + 22, y + 14, "正在播放 · " + badge, gap=0, tsize=24)

    # 复古像素唱片图标
    cx, cy, r_out, r_in = x + 52, y + 96, 28, 8
    d.ellipse((cx - r_out, cy - r_out, cx + r_out, cy + r_out), outline=BLACK, width=3,
              fill=BLACK if st == "Playing" else WHITE)
    d.ellipse((cx - r_in, cy - r_in, cx + r_in, cy + r_in), outline=BLACK, width=2, fill=WHITE)

    tx = x + 96
    max_w = max(140, x1 - tx - 14)
    if not title:
        d.text((tx, y + 72), "当前无播放", font=font(24), fill=GRAY)
        d.text((tx, y + 108), "点击可触发媒体播放键", font=font(12), fill=GRAY)
        return
    t_show = title
    while len(t_show) > 1 and d.textlength(t_show, font=font(24)) > max_w:
        t_show = t_show[:-1]
    if t_show != title:
        t_show = t_show[:-1] + "…"
    d.text((tx, y + 62), t_show, font=font(24, True), fill=BLACK)
    if artist:
        a_show = artist
        while len(a_show) > 1 and d.textlength(a_show, font=font(24)) > max_w:
            a_show = a_show[:-1]
        if a_show != artist:
            a_show = a_show[:-1] + "…"
        d.text((tx, y + 98), a_show, font=font(24), fill=GRAY)
    d.text((tx, y1 - 24), "点击切换 播放 / 暂停", font=font(12), fill=GRAY)


def fetch_news(source="tech"):
    import re
    import xml.etree.ElementTree as ET
    src = "github" if source == "github" else "tech"
    now = time.time()
    cached = _news_cache.get(src)
    if cached and (now - cached["at"]) < 1800 and cached["items"]:
        return cached["items"]
    items = []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    if src == "github":
        try:
            req = urllib.request.Request("https://github.com/trending?since=daily", headers=headers)
            html = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", "replace")
            repos = re.findall(r'<h2[^>]*class="h3 lh-condensed"[^>]*>.*?href="/([^"]+)"', html, re.S)
            for rp in repos[:8]:
                items.append({"title": rp.strip(), "source": "GitHub"})
        except Exception:
            pass
    else:
        for url, label in (("https://www.ithome.com/rss/", "IT之家"), ("https://sspai.com/feed", "少数派")):
            try:
                req = urllib.request.Request(url, headers=headers)
                raw = urllib.request.urlopen(req, timeout=6).read()
                root = ET.fromstring(raw)
                for el in root.findall(".//item/title")[:8]:
                    if el.text and el.text.strip():
                        items.append({"title": el.text.strip(), "source": label})
                if items:
                    break
            except Exception:
                continue
    if items:
        _news_cache[src] = {"at": now, "items": items}
    return items or (cached["items"] if cached else [])


def _mod_news(d, img, box, cfg):
    x, y, x1, y1 = box
    ncfg = cfg.get("news") if isinstance(cfg.get("news"), dict) else {}
    src = ncfg.get("source") or "tech"
    items = fetch_news(src)
    head = "GitHub Trending" if src == "github" else "科技简讯 · IT之家"
    section(d, x + 22, y + 14, head, gap=0, tsize=24)
    if not items:
        d.text((x + 22, y + 60), "暂未获取到资讯", font=font(24), fill=GRAY)
        return
    max_w = max(160, x1 - x - 44)
    for i, it in enumerate(items[:3]):
        ry = y + 52 + i * 38
        t = "%d. %s" % (i + 1, it["title"])
        while len(t) > 3 and d.textlength(t, font=font(24)) > max_w:
            t = t[:-1]
        if t != "%d. %s" % (i + 1, it["title"]):
            t = t[:-1] + "…"
        d.text((x + 22, ry), t, font=font(24), fill=BLACK)


def render_detail_news():
    cfg = load_config()
    ncfg = cfg.get("news") if isinstance(cfg.get("news"), dict) else {}
    src = ncfg.get("source") or "tech"
    items = fetch_news(src)
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    title = "GitHub Trending" if src == "github" else "科技简讯"
    _detail_frame(d, title, datetime.now().strftime("%Y-%m-%d %H:%M"))
    if not items:
        d.text((40, 120), "暂未获取到资讯，请检查网络连接。", font=font(24), fill=GRAY)
        return img
    yy = 92
    for i, it in enumerate(items[:6]):
        lines = wrap_text(d, "%d. %s" % (i + 1, it["title"]), font(24), W - 80)[:2]
        for ln in lines:
            d.text((40, yy), ln, font=font(24), fill=BLACK)
            yy += 30
        yy += 16
        if yy > H - 60:
            break
    return img


def _resolve_frame_path():
    for name in ("frame.png", "frame.jpg", "frame.jpeg", "frame.webp"):
        p = os.path.join(_BASE, name)
        if os.path.isfile(p):
            return p
    return _resolve_photo_path()


def _load_frame_image(tw, th):
    p = _resolve_frame_path()
    if not p:
        return None
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return None
    key = (p, mt, tw, th)
    if _frame_cache.get("key") == key and _frame_cache.get("img") is not None:
        return _frame_cache["img"]
    try:
        raw = Image.open(p).convert("RGBA")
        bg = Image.new("RGB", raw.size, (255, 255, 255))
        bg.paste(raw, mask=raw.split()[3])
        w, h = bg.size
        target_ratio = tw / float(th)
        cur_ratio = w / float(h)
        if cur_ratio > target_ratio:
            nw = int(h * target_ratio)
            left = (w - nw) // 2
            bg = bg.crop((left, 0, left + nw, h))
        else:
            nh = int(w / target_ratio)
            top = (h - nh) // 2
            bg = bg.crop((0, top, w, top + nh))
        bg = bg.resize((tw, th), Image.LANCZOS)
        # Floyd-Steinberg 1-bit 黑白抖动，专为电子墨水屏优化质感
        dithered = bg.convert("1", dither=Image.Dither.FLOYDSTEINBERG).convert("RGB")
        _frame_cache["key"] = key
        _frame_cache["img"] = dithered
        return dithered
    except Exception:
        return None


def _mod_frame(d, img, box, cfg):
    x, y, x1, y1 = box
    pad_x, pad_y = 22, 14
    fw = max(100, (x1 - x) - pad_x - 10)
    fh = max(80, (y1 - y) - pad_y * 2)
    pic = _load_frame_image(fw, fh)
    if pic is None:
        section(d, x + 22, y + 14, "电子墨水屏相框", gap=0, tsize=24)
        d.text((x + 22, y + 60), "在手机 App 上传照片即可显示", font=font(24), fill=GRAY)
        return
    img.paste(pic, (x + pad_x, y + pad_y))
    d.rectangle((x + pad_x, y + pad_y, x + pad_x + fw - 1, y + pad_y + fh - 1), outline=BLACK, width=2)


def render_detail_calendar():
    now = datetime.now()
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    _detail_frame(d, "%d 年 %d 月" % (now.year, now.month), "日历 · 今天 %d 号" % now.day)
    first = datetime(now.year, now.month, 1)
    lead = first.weekday()
    days_in = ((first + timedelta(days=32)).replace(day=1) - first).days
    # 横图 x 是竖图纵向（第几周），横图 y 是竖图横向（星期几，周日在左）
    x0, y0 = 150, 560
    rowh, colw = 92, 74
    for c in range(7):
        d.text((x0 - 44, y0 - c * colw - 8), "一二三四五六日"[c], font=font(16), fill=GRAY)
    marks = {}
    for start, dur, name, loc, jie in schedule_week(now):
        if start.month == now.month and start.year == now.year:
            marks.setdefault(start.day, []).append(name)
    for i in range(lead + days_in):
        daynum = i - lead + 1
        if daynum < 1:
            continue
        row, col = i // 7, i % 7
        x = x0 + row * rowh
        y = y0 - col * colw
        is_today = daynum == now.day
        if is_today:
            d.rectangle((x - 6, y - 34, x + rowh - 12, y + 26), fill=(226, 226, 226))
        d.text((x, y - 14), str(daynum), font=font(22, is_today), fill=BLACK)
        if daynum in marks:
            d.text((x + 40, y - 10), "%d节" % len(marks[daynum]), font=font(12), fill=GRAY)
    d.text((40, 566), "点任意处回到首页", font=font(16), fill=GRAY)
    return img
def render_detail_stock():
    cfg = load_config()
    codes = (cfg.get("stock") or {}).get("codes") or []
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    _detail_frame(d, "股票 · 行情", "腾讯行情 · 60 秒刷新")
    if not codes:
        d.text((60, 100), "还没选股票，在配置程序里勾几支吧。", font=font(24), fill=GRAY)
        d.text((40, 566), "点任意处回到首页", font=font(16), fill=GRAY)
        return img
    q = _stock_quote(codes)
    y = 90
    for code in codes:
        item = q.get(code)
        if item:
            d.text((60, y), item["name"][:10], font=font(24, True), fill=BLACK)
            arrow = "▲" if item["pct"] > 0 else ("▼" if item["pct"] < 0 else "─")
            d.text((60, y + 44), "%s %+.2f  (%+.2f%%)" % (arrow, item["change"], item["pct"]),
                   font=font(17), fill=GRAY)
            d.text((420, y + 4), "%.2f" % item["price"], font=font(26, True), fill=BLACK)
            d.text((420, y + 46), "昨收 %.2f 高 %.2f 低 %.2f" %
                   (item["prev"], item["high"], item["low"]), font=font(13), fill=GRAY)
        else:
            d.text((60, y), "%s 没取到" % code, font=font(20), fill=GRAY)
        y += 110
        if y > 500:
            break
    d.text((40, 566), "点任意处回到首页", font=font(16), fill=GRAY)
    return img
def render_detail_nextclass():
    now = datetime.now()
    mon = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    sun = mon + timedelta(days=6)
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    _detail_frame(d, "课程显示 · 本周课表", "%d-%02d-%02d ~ %d-%02d-%02d" %
                  (mon.year, mon.month, mon.day, sun.year, sun.month, sun.day))
    y = 86
    for i in range(7):
        day = mon + timedelta(days=i)
        courses = schedule_on(day)
        today = i == now.weekday()
        label = "周" + "一二三四五六日"[i]
        if today:
            d.rectangle((34, y - 8, 772, y + 48), outline=LIGHT, width=2)
        d.text((44, y - 2), label, font=font(22, True), fill=BLACK if today else GRAY)
        if not courses:
            d.text((142, y + 1), "今天没课" if today else "—", font=font(17), fill=GRAY)
        else:
            text = "    ".join("%s %s" % (c["start"].strftime("%H:%M"), c["name"][:14])
                               for c in courses)
            for j, ln in enumerate(wrap_text(d, text, font(17), 606)[:3]):
                d.text((142, y - 2 + j * 20), ln, font=font(17),
                       fill=BLACK if today else GRAY)
        y += 62
    d.text((40, 566), "点任意处回到首页", font=font(16), fill=GRAY)
    return img
def render_detail_todo():
    cfg = load_config()
    items = [str(t) for t in (cfg.get("todo") or []) if str(t).strip()]
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    _detail_frame(d, "日程 · 待办", "共 %d 条" % len(items))
    if not items:
        d.text((60, 100), "还空着，去配置程序里加几条吧。", font=font(26), fill=GRAY)
    else:
        y = 90
        for it in items[:7]:
            d.rectangle((80, y, 104, y + 24), outline=BLACK, width=2)
            d.text((120, y + 1), it, font=font(22), fill=BLACK)
            y += 72
    d.text((40, 566), "点任意处回到首页", font=font(16), fill=GRAY)
    return img
def render_detail_sticky():
    cfg = load_config()
    txt = (cfg.get("sticky") or "").strip()
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    _detail_frame(d, "便签", "在配置程序里改")
    if not txt:
        d.text((60, 100), "还空着，写点什么都行。", font=font(26), fill=GRAY)
    else:
        y = 96
        for ln in wrap_text(d, txt, font(26), 480):
            if y > 500:
                break
            d.text((70, y), ln, font=font(26), fill=BLACK)
            y += 56
    d.text((40, 566), "点任意处回到首页", font=font(16), fill=GRAY)
    return img
def render_offline(server="192.168.1.100:8088"):
    """连不上服务器时 Kindle 上显示的离线提示（600x800 竖图，不旋转）。"""
    W6, H6 = 600, 800
    img = Image.new("RGB", (W6, H6), WHITE)
    d = ImageDraw.Draw(img)
    d.text((40, 46), "连不上看板", font=font(40, True), fill=BLACK)
    d.line((40, 118, W6 - 40, 118), fill=BLACK, width=2)

    d.text((40, 148), "服务器", font=font(19), fill=GRAY)
    d.text((40, 176), "http://" + server, font=font(22), fill=BLACK)

    d.text((40, 250), "可能是这些原因", font=font(22, True), fill=BLACK)
    yy = 292
    for s in ["电脑关机了，或者睡着了",
              "Kindle 和电脑不在同一个 WiFi",
              "电脑上的看板程序没在跑"]:
        d.text((52, yy), "·", font=font(19), fill=BLACK)
        d.text((72, yy), s, font=font(19), fill=BLACK)
        yy += 34

    d.text((40, 406), "怎么连上", font=font(22, True), fill=BLACK)
    yy = 448
    for s in ["1. 看看电脑是不是开着",
              "2. Kindle 连回宿舍那个 WiFi",
              "3. 电脑上双击下面这个文件"]:
        d.text((52, yy), s, font=font(19), fill=BLACK)
        yy += 34
    d.text((72, yy), "start-board.vbs / start-board.bat", font=font(15), fill=GRAY)
    d.text((72, yy + 24), "开机一般会自动跑，不用动它", font=font(16), fill=GRAY)

    d.line((40, 632, W6 - 40, 632), fill=LIGHT, width=1)
    d.text((40, 648), "连上以后这页会自己换成看板，", font=font(18), fill=BLACK)
    d.text((40, 678), "不用做别的。", font=font(18), fill=BLACK)
    d.text((40, 744), "长按右上角可以退出看板", font=font(15), fill=GRAY)
    return img


def slots_of(cfg=None):
    """当前布局的槽位：[{id, box, module, detail}]。"""
    cfg = cfg if cfg is not None else load_config()
    left = cfg.get("left") or {}
    out = []
    for rid, key, box in (("s_top", "top", SLOT_TOP), ("s_bottom", "bottom", SLOT_BOTTOM)):
        slot = left.get(key) or {}
        mid = slot.get("module") or ""
        out.append({"id": rid, "box": box, "module": mid,
                    "detail": slot.get("detail") or mid})
    for i, box in enumerate(SLOT_RIGHT):
        slot = cfg["right"][i] or {}
        mid = slot.get("module") or ""
        out.append({"id": "r%d" % (i + 1), "box": box, "module": mid,
                    "detail": slot.get("detail") or mid})
    return out


# 详情页渲染器：key 是 detail 名（没写进去的模块就没有详情页）
DETAIL_RENDER = {}


def detail_for(rid):
    for s in slots_of():
        if s["id"] == rid:
            return DETAIL_RENDER.get(s["detail"]) or DETAIL_RENDER.get(s["module"])
    return None


def render_layout(cfg=None):
    cfg = cfg if cfg is not None else load_config()
    regions, details = [], {}
    for s in slots_of(cfg):
        if not s["module"]:
            continue
        regions.append({"id": s["id"], "rect": _slot_to_region(s["box"])})
        if (DETAIL_RENDER.get(s["detail"]) or DETAIL_RENDER.get(s["module"])) is not None:
            details[s["id"]] = "/d/%s.png" % s["id"]
        if s["module"] == "music":
            regions[-1]["action"] = "media_toggle"
        if s["module"] == "note":
            bx = s["box"]
            # 文字区单独当详情入口，头像那一块单独做成「换一句」，
            # 两块不能重叠，不然 Kindle 点上去会被详情区先吃掉。
            regions[-1]["rect"] = _slot_to_region((bx[0], bx[1], bx[0] + 268, bx[3]))
            photo_box = (bx[0] + 268, bx[1], W, H)
            regions.append({"id": "avatar", "rect": _slot_to_region(photo_box),
                            "action": "refresh_note"})
    return {
        "screen": [600, 800],
        "home": "/p1.png",
        "regions": regions,
        "details": details,
        "idle_seconds": 60,
        "refresh_seconds": 30,
    }


def mono(size, bold=False):
    path = r"C:\Windows\Fonts\consolab.ttf" if bold else r"C:\Windows\Fonts\consola.ttf"
    return ImageFont.truetype(path, size)


def render_board_mono():
    """600x800，仿 Kindle 上 fbink 那版：等宽字体、左对齐、细线分栏。"""
    now = datetime.now()
    j = read_usage()
    with _lock:
        ss = list(SAMPLES)
    wx = weather()
    note, _ = read_note()

    W6, H6 = 600, 800
    img = Image.new("RGB", (W6, H6), WHITE)
    d = ImageDraw.Draw(img)

    clock = now.strftime("%H:%M")
    fbig = mono(88, True)
    d.text(((W6 - d.textlength(clock, font=fbig)) / 2, 4), clock, font=fbig, fill=BLACK)

    d.text((22, 112), now.strftime("%Y-%m-%d  ") + "一二三四五六日"[now.weekday()], font=mono(20), fill=GRAY)
    d.text((22, 138), "FUZHOU MINHOU", font=mono(20), fill=GRAY)
    if wx:
        t = wx.get("temp")
        temp_txt = "--"
        if isinstance(t, (int, float)):
            temp_txt = "%.0fC" % t if abs(t - round(t)) < 0.15 else "%.1fC" % t
        x = 22
        d.text((x, 162), temp_txt, font=mono(22, True), fill=BLACK)
        x += int(d.textlength(temp_txt, font=mono(22, True))) + 16
        d.text((x, 164), wx["type"], font=font(20), fill=BLACK)
        x += int(d.textlength(wx["type"], font=font(20))) + 16
        d.text((x, 162), "HUM %d%%" % wx["humidity"], font=mono(20), fill=GRAY)
        rng = "%.0f~%.0fC" % (wx["low"], wx["high"])
        d.text((22, 190), rng, font=mono(18), fill=GRAY)
        if wx.get("rain"):
            d.text((22 + int(d.textlength(rng, font=mono(18))) + 16, 190), wx["rain"], font=font(18), fill=GRAY)
    d.text((22, 228), "BAIFAN  7 DAYS (CNY)", font=mono(22, True), fill=BLACK)

    costs = daily_costs(j, 7)
    vals = [c for _, c in costs]
    labs = [l for l, _ in costs]
    base, maxh, x0, right = 356, 82, 34, 566
    d.line((x0, base, right, base), fill=LIGHT, width=2)
    vmax = max(vals + [0.001])
    n = len(vals)
    slot = (right - x0) / n if n else 1
    bw = slot * 0.44
    for i, v in enumerate(vals):
        cx = x0 + slot * i + slot / 2
        bh = 0 if v <= 0 else max(2, int(maxh * v / vmax))
        d.rectangle((cx - bw / 2, base - bh, cx + bw / 2, base), fill=BLACK)
        lab = "%.1f" % v
        d.text((cx - d.textlength(lab, font=mono(14)) / 2, base - bh - 20), lab, font=mono(14), fill=GRAY)
        d.text((cx - d.textlength(labs[i], font=mono(13)) / 2, base + 6), labs[i], font=mono(13), fill=GRAY)

    bal, today = j.get("lastBalance"), j.get("todayUsage")
    d.text((22, 390), "bal %s  today %s  7d %s" % (
        "%.2f" % bal if bal is not None else "-",
        "%.2f" % today if today is not None else "-",
        "%.2f" % sum(vals)), font=mono(19), fill=BLACK)

    mins = now.hour * 60 + now.minute
    low = 30 <= mins < 510
    x = 22
    d.text((x, 416), "PEAK  now ", font=mono(17), fill=GRAY)
    x += int(d.textlength("PEAK  now ", font=mono(17)))
    d.text((x, 414), "谷价" if low else "峰价", font=font(17, True), fill=BLACK)
    x += int(d.textlength("谷价" if low else "峰价", font=font(17, True))) + 10
    d.text((x, 416), "00:30-08:30  chat 50%OFF", font=mono(15), fill=GRAY)

    d.line((20, 448, 580, 448), fill=LIGHT, width=2)
    d.text((22, 458), "PERF", font=mono(22, True), fill=BLACK)
    cur_cpu = ss[-1][1] if ss else 0.0
    cur_mem = ss[-1][2] if ss else 0.0
    d.text((22, 490), "CPU %2.0f%%" % cur_cpu, font=mono(20), fill=BLACK)
    d.text((300, 490), "MEM %2.0f%%" % cur_mem, font=mono(20), fill=BLACK)
    d.rectangle((22, 522, 578, 538), fill=(232, 232, 232))
    d.rectangle((22, 522, 22 + int(556 * cur_cpu / 100.0), 538), fill=BLACK)
    d.rectangle((22, 546, 578, 562), fill=(232, 232, 232))
    d.rectangle((22, 546, 22 + int(556 * cur_mem / 100.0), 562), fill=BLACK)

    d.line((20, 580, 580, 580), fill=LIGHT, width=2)
    d.text((22, 590), "大肥鱼想说", font=font(20, True), fill=BLACK)
    fn = font(19)
    yy = 622
    for ln in wrap_text(d, note, fn, 552)[:3]:
        d.text((22, yy), ln, font=fn, fill=BLACK)
        yy += 28
    d.text((22, 772), "KINDLE DASH  updated " + now.strftime("%H:%M"), font=mono(15), fill=GRAY)
    return img


def render_board600():
    """600x800 竖屏预览：和 Kindle 上 fbink 版式一一对应，用来看效果。"""
    now = datetime.now()
    j = read_usage()
    with _lock:
        ss = list(SAMPLES)

    W6, H6 = 600, 800
    img = Image.new("RGB", (W6, H6), WHITE)
    d = ImageDraw.Draw(img)

    clock = now.strftime("%H:%M")
    fb = font(100, True)
    d.text(((W6 - d.textlength(clock, font=fb)) / 2, 2), clock, font=fb, fill=BLACK)
    date = "%s  星期%s" % (now.strftime("%Y-%m-%d"), "一二三四五六日"[now.weekday()])
    f20 = font(20)
    d.text(((W6 - d.textlength(date, font=f20)) / 2, 124), date, font=f20, fill=GRAY)
    d.line((20, 156, 580, 156), fill=LIGHT, width=2)

    wx = weather()
    city = load_config().get("city") or "本地"
    d.text((22, 166), "天气 · " + city, font=font(20, True), fill=BLACK)
    if wx:
        t = wx.get("temp")
        temp_txt = "--"
        if isinstance(t, (int, float)):
            temp_txt = "%.0f°" % t if abs(t - round(t)) < 0.15 else "%.1f°" % t
        ft = font(64, True)
        d.text((24, 200), temp_txt, font=ft, fill=BLACK)
        tx = 24 + int(d.textlength(temp_txt, font=ft)) + 14
        d.text((tx, 218), wx["type"], font=font(26, True), fill=BLACK)
        d.text((tx, 254), "%.0f° ~ %.0f°   湿度 %d%%" % (wx["low"], wx["high"], wx["humidity"]),
               font=font(19), fill=GRAY)
        if wx.get("rain"):
            d.text((24, 286), wx["rain"], font=font(19, True), fill=BLACK)
        try:
            sr = datetime.strptime(wx["sunrise"], "%Y-%m-%dT%H:%M")
            ss2 = datetime.strptime(wx["sunset"], "%Y-%m-%dT%H:%M")
            d.text((24, 314), "日出 %s   日落 %s" % (sr.strftime("%H:%M"), ss2.strftime("%H:%M")),
                   font=font(18), fill=GRAY)
            target, label = (sr, "日出") if now < sr else (ss2, "日落")
            if now > ss2:
                target, label = sr + timedelta(days=1), "日出"
            d.text((24, 338), "%s还有 %s" % (label, _fmt_hours((target - now).total_seconds())),
                   font=font(18), fill=GRAY)
        except Exception:
            pass
    d.line((20, 364, 580, 364), fill=LIGHT, width=2)

    d.text((22, 374), "TOKEN · 近 7 天（元）", font=font(20, True), fill=BLACK)
    costs = daily_costs(j, 7)
    vals = [c for _, c in costs]
    labs = [l for l, _ in costs]
    bars(d, 40, 412, 520, 84, vals, labs)
    bal, today = j.get("lastBalance"), j.get("todayUsage")
    d.text((40, 522), "余额 %s   今日 %s   七天 %s" % (
        "¥%.2f" % bal if bal is not None else "-",
        "¥%.2f" % today if today is not None else "-",
        "¥%.2f" % sum(vals)), font=font(19), fill=BLACK)
    d.line((20, 552, 580, 552), fill=LIGHT, width=2)

    d.text((22, 562), "性能", font=font(20, True), fill=BLACK)
    cur_cpu = ss[-1][1] if ss else 0.0
    cur_mem = ss[-1][2] if ss else 0.0
    d.text((24, 594), "CPU %.0f%%      内存 %.0f%%" % (cur_cpu, cur_mem), font=font(20), fill=BLACK)
    d.text((24, 624), "CPU", font=font(14), fill=GRAY)
    d.rectangle((70, 624, 560, 636), fill=(232, 232, 232))
    d.rectangle((70, 624, 70 + int(490 * cur_cpu / 100.0), 636), fill=BLACK)
    d.text((24, 648), "MEM", font=font(14), fill=GRAY)
    d.rectangle((70, 648, 560, 660), fill=(232, 232, 232))
    d.rectangle((70, 648, 70 + int(490 * cur_mem / 100.0), 660), fill=BLACK)
    d.line((20, 672, 580, 672), fill=LIGHT, width=2)

    d.text((22, 680), "大肥鱼想说", font=font(20, True), fill=BLACK)
    note, _ = read_note()
    fn = font(18)
    yy = 712
    for ln in wrap_text(d, note, fn, 552)[:3]:
        d.text((24, yy), ln, font=fn, fill=BLACK)
        yy += 28
    d.text((22, 778), "KINDLE DASH  updated " + now.strftime("%H:%M"), font=font(15), fill=GRAY)
    return img.resize((W6 // 2, H6 // 2), Image.NEAREST).resize((W6, H6), Image.NEAREST)


def _sh_quote(s):
    s = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in s)
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"').replace('$', '\\$') + '"'


def _sh_raw(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$") + '"'


def _md_escape(s):
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("*", "\\*").replace("_", "\\_")


def _wrap_cjk(text, n):
    lines, cur = [], ""
    for ch in text.replace("\r", ""):
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        cur += ch
        if len(cur) >= n:
            lines.append(cur)
            cur = ""
    if cur:
        lines.append(cur)
    return [ln for ln in lines if ln]


def render_script():
    """给 Kindle 的 fbink 生成一屏 600x800 的绘制脚本（纯文字+矩形，不用图片）。"""
    now = datetime.now()
    j = read_usage()
    costs = daily_costs(j, 7)
    vals = [v for _, v in costs]
    labs = [l[3:] for l, _ in costs]
    wx = weather()
    with _lock:
        ss = list(SAMPLES)

    out = []
    add = out.append
    add("#!/bin/sh")
    add("FB=/mnt/us/koreader/fbink")
    add('T="timeout 10"')
    add('command -v timeout >/dev/null 2>&1 || T=""')
    add("ls -1 /usr/java/lib/fonts/ /mnt/us/koreader/fonts/ >> /mnt/us/fonts.txt 2>/dev/null")
    add("$FB -q -k")

    add('$FB -q -y 0 -S 5 -m %s' % _sh_quote(now.strftime("%H:%M")))
    add('$FB -q -y 6 -x 1 %s' % _sh_quote(now.strftime("%Y-%m-%d") + "  " +
                                          "MON TUE WED THU FRI SAT SUN".split()[now.weekday()]))
    add('$FB -q -y 8 -x 1 %s' % _sh_quote("FUZHOU MINHOU"))
    if wx:
        t = wx.get("temp")
        temp = "%.1fC" % t if isinstance(t, (int, float)) else "--"
        add('$FB -q -y 10 -x 1 -S 2 %s' % _sh_quote(temp))
        add('$FB -q -y 10 -x 9 %s' % _sh_quote("HUM %d%%" % int(wx.get("humidity") or 0)))
        try:
            add('$FB -q -y 12 -x 1 %s' % _sh_quote("%.0f~%.0fC" % (wx["low"], wx["high"])))
        except Exception:
            pass
    add("$FB -q -k top=228,left=0,width=600,height=3 -B GRAY5")

    add('$FB -q -y 15 -x 1 %s' % _sh_quote("BAIFAN  7 DAYS (CNY)"))
    base, bh_max = 360, 80
    vmax = max(vals + [0.001])
    slot = 540 / 7.0
    for i, v in enumerate(vals):
        bh = 0 if v <= 0 else max(2, int(bh_max * v / vmax))
        left = int(30 + slot * i + slot / 2 - 18)
        add("$FB -q -k top=%d,left=%d,width=36,height=%d -B BLACK" % (base - bh, left, max(1, bh)))
        row = max(1, int((base - bh - 20) / 16))
        add('$FB -q -y %d -X %d %s' % (row, left + 4, _sh_quote("%.1f" % v)))
    add("$FB -q -k top=%d,left=30,width=540,height=3 -B GRAY7" % base)
    add('$FB -q -y 23 -x 5 %s' % _sh_quote(" ".join(labs)))
    bal, today = j.get("lastBalance"), j.get("todayUsage")
    add('$FB -q -y 25 -x 1 %s' % _sh_quote("bal %s  today %s  7d %.2f" % (
        "%.2f" % bal if bal is not None else "-",
        "%.2f" % today if today is not None else "-", sum(vals))))
    add("$FB -q -k top=430,left=0,width=600,height=3 -B GRAY5")

    add('$FB -q -y 28 -x 1 %s' % _sh_quote("PERF"))
    cur_cpu = ss[-1][1] if ss else 0.0
    cur_mem = ss[-1][2] if ss else 0.0
    add('$FB -q -y 29 -x 1 %s' % _sh_quote("CPU %.0f%%   MEM %.0f%%" % (cur_cpu, cur_mem)))
    for i, pct in enumerate((cur_cpu, cur_mem)):
        y0 = 500 + i * 24
        add("$FB -q -k top=%d,left=30,width=540,height=14 -B GRAY8" % y0)
        w = int(540 * max(0.0, min(100.0, pct)) / 100.0)
        if w > 0:
            add("$FB -q -k top=%d,left=30,width=%d,height=14 -B BLACK" % (y0, w))
    add("$FB -q -k top=560,left=0,width=600,height=3 -B GRAY5")

    add('$FB -q -y 48 -x 1 %s' % _sh_quote("KINDLE DASH  updated " + now.strftime("%H:%M")))
    j = read_note()
    if j[0]:
        add('$FB -q -t regular=/mnt/us/fonts/simhei.ttf,size=20,top=560,bottom=210,left=18,right=18,format %s'
            % _sh_raw("大肥鱼想说"))
        for i, ln in enumerate(_wrap_cjk(j[0], 26)[:4]):
            top = 594 + i * 32
            add('$FB -q -t regular=/mnt/us/fonts/simhei.ttf,size=20,top=%d,bottom=%d,left=18,right=18,format %s'
                % (top, 800 - top - 30, _sh_raw(ln)))
    return "\n".join(["#!/bin/sh"] + [ln.replace("$FB ", "$T $FB ") if ln.startswith("$FB ") else ln
                                    for ln in out[1:]]) + "\n"


# ---------- 网页控制台 ----------
_PAGE_TMPL = """<!DOCTYPE html><html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
body{margin:0;font:15px/1.65 -apple-system,"Microsoft YaHei UI","Segoe UI",sans-serif;background:#f4f4f4;color:#222}
main{max-width:760px;margin:0 auto;padding:18px 16px 48px}
h1{font-size:22px;margin:4px 0 2px}
.sub{color:#777;font-size:13px}
nav a{color:#0a66c2;text-decoration:none;margin-right:14px;font-size:14px}
.card{background:#fff;border:1px solid #e2e2e2;border-radius:12px;padding:16px;margin:14px 0}
.card h2{font-size:16px;margin:0 0 8px}
.card p{margin:6px 0}
.btn{display:inline-block;background:#111;color:#fff;border:0;border-radius:9px;padding:9px 16px;font-size:15px;cursor:pointer}
.btn:disabled{opacity:.5;cursor:default}
.btn.light{background:#eef0f2;color:#222}
input[type=file]{width:100%;padding:10px;border:1px dashed #bbb;border-radius:9px;background:#fafafa}
input[type=text],textarea{width:100%;box-sizing:border-box;padding:9px 10px;border:1px solid #d5d5d5;border-radius:9px;font:inherit;background:#fff}
textarea{resize:vertical}
code{background:#eef0f2;border-radius:5px;padding:1px 5px;font-size:13px}
.ok{color:#0a7a33}.err{color:#b42318}
.muted{color:#777;font-size:13px}
ol{padding-left:20px}li{margin:7px 0}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.tag{display:inline-block;background:#eef7ee;color:#0a7a33;border-radius:20px;padding:1px 9px;font-size:12px;margin-left:6px}
</style></head><body><main>__BODY__</main></body></html>"""


def _page(title, body):
    return _PAGE_TMPL.replace("__TITLE__", title).replace("__BODY__", body)


def _setup_page():
    body = """
<h1>看板控制台</h1>
<p class="sub">上传课表、改便签待办、查看刷机引导，都在这里，不用自己找文件。</p>
<nav><a href="/board">看板首页</a><a href="/setup">控制台</a><a href="/flash">一键刷机</a><a href="/guide">刷机引导</a></nav>

<div class="card">
<h2>课程表</h2>
<p id="schedstatus" class="muted">正在读取…</p>
<p class="muted">在 WakeUp 里点右上角「⋯」→ 转发 → 导出为日历文件，再把那个 .ics 选进来，程序会自己解析。</p>
<input type="file" id="ics" accept=".ics,text/calendar">
<div class="row" style="margin-top:10px">
  <button class="btn" id="up">上传并导入</button>
  <span id="upmsg" class="muted">支持 WakeUp 导出的 .ics</span>
</div>
</div>

<div class="card">
<h2>便签 / 待办 / 股票</h2>
<p class="muted">改完点保存，Kindle 30 秒内自己刷新。</p>
<p class="muted">便签</p>
<textarea id="sticky" rows="3" placeholder="想写什么写什么"></textarea>
<p class="muted">待办（每行一条）</p>
<textarea id="todo" rows="4" placeholder="一行一条"></textarea>
<p class="muted">股票代码（逗号或换行分隔，如 sh600519）</p>
<input type="text" id="stock" placeholder="sh000001, sz399001">
<div class="row" style="margin-top:10px">
  <button class="btn" id="savecfg">保存设置</button>
  <span id="cfgmsg" class="muted"></span>
</div>
</div>

<div class="card">
<h2>刷机引导</h2>
<p>第一次给 Kindle 越狱、装 KOReader、连看板，照 <a href="/guide">刷机引导</a> 一步步来。</p>
</div>

<script>
async function loadStatus(){
  var el = document.getElementById('schedstatus');
  try{
    var r = await fetch('/api/schedule.json');
    var j = await r.json();
    if(!j.ok){ el.textContent = '读取失败'; return; }
    if(!j.exists){ el.textContent = '还没有课表文件，先上传一个 .ics。'; return; }
    el.innerHTML = '已载入 <b>' + j.events + '</b> 条事件 · <b>' + j.courses.length + '</b> 门课 · 本周 <b>' + j.this_week + '</b> 节' + (j.week_no ? ' · 第 ' + j.week_no + ' 周' : '');
  }catch(e){ el.textContent = '读取失败：' + e; }
}
async function loadConfig(){
  try{
    var r = await fetch('/api/config.json'); var j = await r.json();
    document.getElementById('sticky').value = j.sticky || '';
    document.getElementById('todo').value = (j.todo || []).join('\\n');
    document.getElementById('stock').value = (j.stock_codes || []).join(', ');
  }catch(e){}
}
document.getElementById('up').addEventListener('click', async function(){
  var f = document.getElementById('ics').files[0];
  var msg = document.getElementById('upmsg');
  if(!f){ msg.className='err'; msg.textContent='先选一个 .ics 文件'; return; }
  msg.className='muted'; msg.textContent='上传中…';
  try{
    var r = await fetch('/api/upload/ics?name=' + encodeURIComponent(f.name),
      {method:'POST', headers:{'Content-Type':'application/octet-stream'}, body:f});
    var j = await r.json();
    if(j.ok){ msg.className='ok'; msg.textContent='导入成功：' + j.events + ' 条事件、' + j.courses.length + ' 门课'; loadStatus(); }
    else { msg.className='err'; msg.textContent='导入失败：' + (j.error || '未知错误'); }
  }catch(e){ msg.className='err'; msg.textContent='上传失败：' + e; }
});
document.getElementById('savecfg').addEventListener('click', async function(){
  var msg = document.getElementById('cfgmsg');
  msg.className='muted'; msg.textContent='保存中…';
  var todo = document.getElementById('todo').value.split('\\n').map(function(s){return s.trim();}).filter(Boolean);
  var stock = document.getElementById('stock').value.split(/[,\\n]+/).map(function(s){return s.trim();}).filter(Boolean);
  try{
    var r = await fetch('/api/config', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({sticky:document.getElementById('sticky').value, todo:todo, stock_codes:stock})});
    var j = await r.json();
    if(j.ok){ msg.className='ok'; msg.textContent='已保存，Kindle 30 秒内刷新'; }
    else { msg.className='err'; msg.textContent='保存失败：' + (j.error || '未知错误'); }
  }catch(e){ msg.className='err'; msg.textContent='保存失败：' + e; }
});
loadStatus(); loadConfig();
</script>"""
    return _page("看板控制台", body)


def _guide_page():
    body = """
<h1>Kindle 刷机引导</h1>
<p class="sub">适合 KT4 / J9G29R（Kindle Basic 3）。写完看板、越狱、装 KOReader 一条龙，照着做就行。</p>
<nav><a href="/board">看板首页</a><a href="/setup">控制台</a><a href="/flash">一键刷机</a><a href="/guide">刷机引导</a></nav>

<div class="card">
<h2>0. 先确认</h2>
<ol>
<li>型号是 <code>J9G29R</code>（KT4），固件 <code>5.18.1</code>；别的固件步骤会不一样。</li>
<li>电量 50% 以上，别在刷机中途拔线。</li>
<li>越狱只做一次，做完就别再升级官方固件，不然会掉。</li>
</ol>
</div>

<div class="card">
<h2>1. 越狱（已做过可跳过）</h2>
<ol>
<li>打开 <code>kindlemodding.org</code>，选自己的固件型号，按 Jaeger on Rex 流程走。</li>
<li>网站被墙就下离线包：把 azw3 内嵌的 JS 地址指到 <code>/mnt/us/jb.so</code>，再把 jb.so 里的 <code>curl</code> 等长替换成 <code>cat /mnt/us/jb.sh</code>。</li>
<li>跑完看到越狱成功的提示就好，后面不用再动。</li>
</ol>
<p class="muted">这一步风险最高，刷之前把 Kindle 里的书备份一份。</p>
</div>

<div class="card">
<h2>2. 装 KOReader</h2>
<ol>
<li>下载 <code>koreader-kindlehf-v2026.07.1.zip</code>。</li>
<li>解压到 Kindle 根目录，保持 <code>koreader/</code> 和 <code>documents/</code> 两个文件夹不动。</li>
<li>拔线，书架上会出现 <code>KOReader</code> 图标（就是个 <code>documents/KOReader.sh</code>），点开就能用。</li>
</ol>
</div>

<div class="card">
<h2>3. 连上看板</h2>
<ol>
<li>电脑上把这个程序跑起来（8088 端口），Kindle 和电脑连同一个 WiFi。</li>
<li>Kindle 浏览器打开 <code id="host">http://电脑IP:8088/p1</code>（横屏就自动转好）。</li>
<li>把这一页加进书签，以后点开就是看板。</li>
<li>课表在这里传：<a href="/setup">控制台</a>，WakeUp 导出 <code>.ics</code> 丢进去就行。</li>
</ol>
</div>

<div class="card">
<h2>4. 常见问题</h2>
<ol>
<li>白屏 / 连不上：检查是不是同一个局域网，Windows 防火墙放行 8088。</li>
<li>Kindle 浏览器排版乱：看板页已经按 600 宽写了 viewport，用自带浏览器就行。</li>
<li>想看横屏的另一种方向：把地址里的 <code>/p1</code> 换成 <code>/p2</code>。</li>
<li>KOReader 图标没了：重新把 <code>documents/KOReader.sh</code> 放进 Kindle。</li>
</ol>
</div>

<script>
document.getElementById('host').textContent = 'http://' + location.hostname + ':8088/p1';
</script>"""
    return _page("Kindle 刷机引导", body)


# ---------- HTTP ----------
def _flash_key():
    """别人打开 /flash 用的口令；第一次自动生成，存在 kindle 目录。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "flash_key.txt")
    try:
        with open(path, "r", encoding="utf-8") as f:
            key = f.read().strip()
        if len(key) >= 4:
            return key
    except OSError:
        pass
    import secrets
    import string
    key = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(6))
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(key + "\n")
    except OSError:
        pass
    return key


def _flash_login_page():
    key_hint = _flash_key()
    return """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kindle 一键刷机 · 需要口令</title>
<style>
body{font-family:system-ui,'Microsoft YaHei',sans-serif;background:#f5f6f8;margin:0;padding:36px 16px;color:#222}
.card{max-width:460px;margin:0 auto;background:#fff;border-radius:14px;padding:26px 24px;box-shadow:0 2px 10px rgba(0,0,0,.06)}
h1{font-size:22px;margin:0 0 10px}
p{color:#666;font-size:14px;line-height:1.7;margin:0 0 16px}
input{width:100%%;box-sizing:border-box;font-size:18px;padding:10px 12px;border:1px solid #d5d9e0;border-radius:9px;outline:none}
input:focus{border-color:#3478f6}
button{margin-top:14px;width:100%%;font-size:16px;padding:11px;border:0;border-radius:9px;background:#3478f6;color:#fff;cursor:pointer}
.hint{color:#999;font-size:12px;margin-top:14px}
</style></head><body><div class="card">
<h1>Kindle 一键刷机</h1>
<p>这个页面会操作电脑上的 Kindle 磁盘，所以只给知道口令的人用。请向主人要一下口令，输进来就能打开。</p>
<form method="get" action="/flash">
<input name="k" placeholder="输入口令" autofocus autocomplete="off">
<button type="submit">打开</button>
</form>
<div class="hint">口令错误会停在这一页。主人本人的电脑不需要口令。</div>
</div></body></html>""" % locals()


_REQ_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "req.log")
_req_lock = threading.Lock()


def _req_record(addr, path, status, size):
    """记一笔请求，排查 Kindle 侧取图失败用；超过 512KB 自动截断。"""
    try:
        with _req_lock:
            if os.path.exists(_REQ_LOG) and os.path.getsize(_REQ_LOG) > 512 * 1024:
                os.replace(_REQ_LOG, _REQ_LOG + ".old")
            line = "%s %-15s %-3s %7d %s\n" % (
                datetime.now().strftime("%H:%M:%S"), addr or "-", status, size, path)
            with open(_REQ_LOG, "a", encoding="utf-8") as f:
                f.write(line)
    except OSError:
        pass


class Handler(BaseHTTPRequestHandler):
    def _send(self, body, ctype, extra_headers=None):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (extra_headers or []):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)
        _req_record(self.client_address[0] if self.client_address else "", self.path, 200, len(body))

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
        _req_record(self.client_address[0] if self.client_address else "", self.path, code, len(body))

    def _is_local(self):
        addr = (self.client_address or ("",))[0]
        return addr in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def _flash_token(self):
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == "flash_key":
                return value
        if "?" in self.path:
            from urllib.parse import parse_qs
            return (parse_qs(self.path.split("?", 1)[1]).get("k") or [""])[0]
        return ""

    def _flash_authorized(self):
        if self._is_local():
            return True
        return self._flash_token() == _flash_key()

    def _deny_remote(self):
        self._json({"ok": False, "error": "需要口令：先在浏览器打开 /flash?k=口令"}, 403)

    def _read_body(self, limit=4 * 1024 * 1024):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if n <= 0 or n > limit:
            return None
        return self.rfile.read(n)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        _req_record(self.client_address[0] if self.client_address else "", "GET " + path, 0, 0)
        if path in ("/setup", "/admin"):
            self._send(_setup_page().encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/guide":
            self._send(_guide_page().encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/flash":
            if not self._flash_authorized():
                self._send(_flash_login_page().encode("utf-8"), "text/html; charset=utf-8")
                return
            try:
                import flash_core
                cookie = [] if self._is_local() else [
                    ("Set-Cookie", "flash_key=%s; Path=/; Max-Age=2592000" % _flash_key())]
                self._send(flash_core.page().encode("utf-8"), "text/html; charset=utf-8", cookie)
            except Exception as exc:  # noqa: BLE001
                self._send(("<pre style='color:#b00'>刷机程序加载失败：%s</pre>" % exc).encode("utf-8"),
                           "text/html; charset=utf-8")
            return
        if path == "/api/flash/status":
            if not self._flash_authorized():
                self._deny_remote()
                return
            try:
                import flash_core
                self._json(flash_core.status())
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": str(exc)}, 500)
            return
        if path == "/api/schedule.json":
            self._json(schedule_status())
            return
        if path == "/api/config.json":
            cfg = load_config()
            stock = cfg.get("stock") or {}
            self._json({"ok": True, "sticky": cfg.get("sticky") or "",
                        "todo": cfg.get("todo") or [],
                        "stock_codes": stock.get("codes") or []})
            return
        if self.path.startswith("/dash.sh"):
            try:
                with open(os.path.join(_BASE, "req.log"), "a", encoding="utf-8") as f:
                    f.write("%s %s\n" % (datetime.now().strftime("%H:%M:%S"), self.client_address[0]))
            except Exception:
                pass
            self._send(render_script().encode("utf-8"), "text/plain; charset=utf-8")
        elif self.path.startswith("/p1.png") or self.path.startswith("/p2.png"):
            img = render_board_98()
            img = img.rotate(-90, expand=True) if self.path.startswith("/p1") else img.rotate(90, expand=True)
            buf = io.BytesIO()
            img.save(buf, "PNG", optimize=True)
            self._send(buf.getvalue(), "image/png")
        elif self.path.startswith("/p1") or self.path.startswith("/p2"):
            which = "p1" if self.path.startswith("/p1") else "p2"
            hits = ""
            if which == "p1":
                try:
                    lay = render_layout()
                except Exception:
                    lay = {"regions": [], "details": {}}
                for r in lay.get("regions") or []:
                    rid = r.get("id") or ""
                    href = (lay.get("details") or {}).get(rid)
                    if not rid or not href or r.get("action"):
                        continue
                    rx, ry, rw, rh = r["rect"]
                    hits += ('<a class="hit" style="left:%.2f%%;top:%.2f%%;'
                             'width:%.2f%%;height:%.2f%%" href="/v/%s"></a>'
                             % (rx / 6.0, ry / 8.0, rw / 6.0, rh / 8.0, rid))
            html = """<!DOCTYPE html><html><head>
<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
<meta http-equiv="refresh" content="20">
<title>看板</title>
<style>html,body{margin:0;padding:0;width:100%;overflow:hidden;background:#fff;}
.wrap{position:relative;width:600px;height:670px;margin:0 auto;}
.wrap img{position:absolute;left:0;top:0;display:block;width:600px;height:670px;}
a.hit{position:absolute;display:block;}</style>
</head><body><div class="wrap"><img src="/WHICH.png?t=TSVAL">HITS</div></body></html>"""
            html = (html.replace("WHICH", which).replace("TSVAL", str(int(time.time())))
                    .replace("HITS", hits))
            self._send(html.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path.startswith("/v/"):
            rid = self.path[3:].split("?")[0].strip("/")
            if detail_for(rid) is None:
                self._send(b"not found", "text/plain")
            else:
                html = """<!DOCTYPE html><html><head>
<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
<title>看板 · 详情</title>
<style>html,body{margin:0;padding:0;background:#fff;}a{display:block;}img{display:block;width:600px;height:670px;margin:0 auto;}</style>
</head><body><a href="/p1"><img src="/d/RID.png"></a></body></html>""".replace("RID", rid)
                self._send(html.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path.startswith("/api/layout.json"):
            self._send(json.dumps(render_layout(), ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")
        elif self.path.startswith("/api/refresh_note"):
            txt = refresh_note()
            self._send(json.dumps({"ok": bool(txt), "note": txt or ""},
                                  ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")
        elif self.path.startswith("/offline.png"):
            restore = _zpix_ctx()
            try:
                img = render_offline()
            finally:
                restore()
            buf = io.BytesIO()
            img.save(buf, "PNG", optimize=True)
            self._send(buf.getvalue(), "image/png")
        elif self.path.startswith("/d/") and self.path.endswith(".png"):
            name = self.path[3:-4]
            fn = detail_for(name)
            if fn is None:
                self._send(b"not found", "text/plain")
            else:
                restore = _zpix_ctx()
                try:
                    img = fn().rotate(-90, expand=True)
                finally:
                    restore()
                buf = io.BytesIO()
                img.save(buf, "PNG", optimize=True)
                self._send(buf.getvalue(), "image/png")
        elif self.path.startswith("/api/media/toggle"):
            ok = toggle_media_play_pause()
            self._json({"ok": ok, "media": get_media_info(force=True)})
        elif self.path.startswith("/api/state"):
            cfg = load_config()
            note_txt, note_at = read_note()
            has_custom_photo = any(
                os.path.isfile(os.path.join(_BASE, n))
                for n in ("photo.png", "photo.jpg", "photo.jpeg", "photo.webp")
            )
            has_custom_frame = any(
                os.path.isfile(os.path.join(_BASE, n))
                for n in ("frame.png", "frame.jpg", "frame.jpeg", "frame.webp")
            )
            self._json({
                "ok": True,
                "config": cfg,
                "todos": _normalize_todos(cfg.get("todo")),
                "note": note_txt,
                "note_at": note_at.strftime("%Y-%m-%d %H:%M") if note_at else "",
                "schedule": schedule_status(),
                "has_custom_photo": has_custom_photo,
                "has_custom_frame": has_custom_frame,
            })
        elif self.path.startswith("/board.png"):
            buf = io.BytesIO()
            render_board_98().save(buf, "PNG", optimize=True)
            self._send(buf.getvalue(), "image/png")
        elif self.path.startswith("/v600.png"):
            buf = io.BytesIO()
            render_board600().save(buf, "PNG", optimize=True)
            self._send(buf.getvalue(), "image/png")
        elif self.path.startswith("/v600"):
            html = """<!DOCTYPE html><html><head>
<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<meta http-equiv="refresh" content="20">
<title>看板竖屏预览</title>
<style>html,body{margin:0;padding:0;height:100%;overflow:hidden;background:#fff;}IMGSTYLE</style>
</head><body><img src="/v600.png?t=TSVAL"></body></html>""".replace("TSVAL", str(int(time.time()))).replace("IMGSTYLE", "img{display:block;width:100%;height:99%;margin:0;}")
            self._send(html.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path.startswith("/land1.png") or self.path.startswith("/land2.png"):
            img = render_board_98() if "mono=1" in self.path else render_board()
            img = img.rotate(-90, expand=True) if self.path.startswith("/land1") else img.rotate(90, expand=True)
            buf = io.BytesIO()
            img.save(buf, "PNG", optimize=True)
            self._send(buf.getvalue(), "image/png")
        elif self.path.startswith("/land1") or self.path.startswith("/land2"):
            which = "land1" if self.path.startswith("/land1") else "land2"
            html = """<!DOCTYPE html><html><head>
<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<meta http-equiv="refresh" content="20">
<title>看板横屏</title>
<style>html,body{margin:0;padding:0;height:100%;overflow:hidden;background:#fff;}IMGSTYLE</style>
</head><body><img src="/WHICH.png?t=TSVAL&mono=Q"></body></html>""".replace("WHICH", which).replace("TSVAL", str(int(time.time()))).replace("Q", ("1" if "mono" in self.path else "0")).replace("IMGSTYLE", ("img{display:block;width:100%;height:auto;margin:0;}" if "mono" in self.path else "img{display:block;width:100%;height:99%;margin:0;}"))
            self._send(html.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path.startswith("/wide"):
            html = """<!DOCTYPE html><html><head>
<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<meta http-equiv="refresh" content="20">
<title>看板横屏预览</title>
<style>html,body{margin:0;padding:0;height:100%;overflow:hidden;background:#fff;}IMGSTYLE</style>
</head><body><img src="/board.png?t=TSVAL"></body></html>""".replace("TSVAL", str(int(time.time()))).replace("IMGSTYLE", "img{display:block;width:100%;height:auto;margin:0;}")
            self._send(html.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path.startswith("/board") or self.path == "/":
            html = """<!DOCTYPE html><html><head>
<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<meta http-equiv="refresh" content="120">
<title>看板</title>
<style>body{margin:0;padding:0;background:#fff;}img{display:block;width:800px;height:600px;margin:0 auto;}nav{text-align:center;font:14px -apple-system,"Microsoft YaHei UI",sans-serif;padding:12px 0 20px}nav a{color:#0a66c2;text-decoration:none;margin:0 10px}</style>
</head><body><img src="/board.png?t=%d" width="800" height="600"><nav><a href="/setup">⚙ 控制台 · 上传课表</a><a href="/flash">一键刷机</a><a href="/guide">刷机引导</a></nav></body></html>""" % int(time.time())
            self._send(html.encode("utf-8"), "text/html; charset=utf-8")
        else:
            self._send(b"not found", "text/plain")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path.startswith("/api/flash/"):
            if not self._flash_authorized():
                self._deny_remote()
                return
            payload = {}
            try:
                raw = self._read_body(1024 * 1024)
                parsed = json.loads((raw or b"{}").decode("utf-8") or "{}")
                if isinstance(parsed, dict):
                    payload = parsed
            except Exception:
                payload = {}
            try:
                import flash_core
                self._json(flash_core.action(path.rsplit("/", 1)[-1], payload))
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": str(exc)}, 500)
            return
        if path == "/api/upload/ics":
            body = self._read_body()
            if not body:
                self._json({"ok": False, "error": "没有收到文件"}, 400)
                return
            try:
                stats = save_schedule_ics(body.decode("utf-8-sig", "replace"))
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            stats["saved"] = os.path.basename(SCHEDULE_ICS)
            self._json(stats)
            return
        if path == "/api/note":
            body = self._read_body(256 * 1024)
            try:
                data = json.loads((body or b"{}").decode("utf-8"))
                txt = str(data.get("text") or "").strip()
                if not txt:
                    raise ValueError("语录内容不能为空")
                with open(NOTE_FILE, "w", encoding="utf-8") as fh:
                    fh.write(txt)
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            self._json({"ok": True, "note": txt})
            return
        if path == "/api/photo":
            body = self._read_body(10 * 1024 * 1024)
            if not body:
                self._json({"ok": False, "error": "未收到图片数据"}, 400)
                return
            try:
                raw = Image.open(io.BytesIO(body)).convert("RGBA")
                im = Image.new("RGB", raw.size, (255, 255, 255))
                im.paste(raw, mask=raw.split()[3])
                w, h = im.size
                side = min(w, h)
                im = im.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
                im = im.resize((160, 160), Image.LANCZOS)
                dst = os.path.join(_BASE, "photo.png")
                im.save(dst, format="PNG", optimize=True)
                _photo_cache["key"] = None
                _photo_cache["img"] = None
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": "图片处理失败: %s" % exc}, 400)
                return
            self._json({"ok": True})
            return
        if path == "/api/photo/reset":
            for n in ("photo.png", "photo.jpg", "photo.jpeg", "photo.webp"):
                p = os.path.join(_BASE, n)
                if os.path.isfile(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            _photo_cache["key"] = None
            _photo_cache["img"] = None
            self._json({"ok": True})
            return
        if path == "/api/frame":
            body = self._read_body(10 * 1024 * 1024)
            if not body:
                self._json({"ok": False, "error": "未收到相框图片"}, 400)
                return
            try:
                raw = Image.open(io.BytesIO(body)).convert("RGBA")
                im = Image.new("RGB", raw.size, (255, 255, 255))
                im.paste(raw, mask=raw.split()[3])
                im.save(os.path.join(_BASE, "frame.png"), format="PNG", optimize=True)
                _frame_cache["key"] = None
                _frame_cache["img"] = None
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": "相框图片处理失败: %s" % exc}, 400)
                return
            self._json({"ok": True})
            return
        if path == "/api/frame/reset":
            for n in ("frame.png", "frame.jpg", "frame.jpeg", "frame.webp"):
                p = os.path.join(_BASE, n)
                if os.path.isfile(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            _frame_cache["key"] = None
            _frame_cache["img"] = None
            self._json({"ok": True})
            return
        if path == "/api/config":
            body = self._read_body(1024 * 1024)
            try:
                patch = json.loads((body or b"{}").decode("utf-8"))
                if not isinstance(patch, dict):
                    raise ValueError("格式不对")
                save_board_config(patch)
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            self._json({"ok": True})
            return
        self._json({"ok": False, "error": "not found"}, 404)

    def log_message(self, fmt, *args):
        pass


MODULES.update({
    "clock": {"name": "时钟", "draw": _mod_clock},
    "weather": {"name": "天气", "draw": _mod_weather},
    "token": {"name": "API 用量", "draw": _mod_token},
    "perf": {"name": "性能", "draw": _mod_perf},
    "note": {"name": "每日语录", "draw": _mod_note},
    "stock": {"name": "股票", "draw": _mod_stock},
    "nextclass": {"name": "课程显示", "draw": _mod_nextclass},
    "todo": {"name": "日程", "draw": _mod_todo},
    "sticky": {"name": "便利贴", "draw": _mod_sticky},
    "countdown": {"name": "倒数日", "draw": _mod_countdown},
    "music": {"name": "正在播放", "draw": _mod_music},
    "news": {"name": "科技简讯", "draw": _mod_news},
    "frame": {"name": "小相框", "draw": _mod_frame},
})

DETAIL_RENDER.update({
    "schedule": render_detail_schedule,
    "token": render_detail_token,
    "perf": render_detail_perf,
    "weather": render_detail_weather,
    "note": render_detail_note,
    "calendar": render_detail_calendar,
    "stock": render_detail_stock,
    "nextclass": render_detail_nextclass,
    "todo": render_detail_todo,
    "sticky": render_detail_sticky,
    "news": render_detail_news,
})


def _board_alive(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/layout.json" % port, timeout=1.5) as resp:
            return resp.status == 200 and b"regions" in resp.read(400)
    except Exception:  # noqa: BLE001
        return False


class BoardServer(ThreadingHTTPServer):
    # Windows 上 SO_REUSEADDR 允许重复绑同一端口，两个 board.py 会抢请求，
    # 改了配置却刷不出来多半就是踩到这个；用独占绑定让第二个实例直接失败。
    allow_reuse_address = False

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


DISCOVERY_PORT = 8089
DISCOVERY_MAGIC = b"KINDLEBOARD_DISCOVER"


def _discovery_responder(http_port, udp_port=DISCOVERY_PORT):
    """局域网 UDP 自动发现应答器：收到 Kindle 广播探测包后立刻回复服务端口与标识。

    Kindle 端直接从 UDP 回包来源地址取得宿主机真实可达 IP，避免多网卡/VPN 选错地址。
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("0.0.0.0", udp_port))
    except OSError as exc:
        print("discovery udp bind failed on %d: %s" % (udp_port, exc), flush=True)
        sock.close()
        return

    reply = json.dumps(
        {"service": "kindleboard", "port": int(http_port), "version": 1},
        ensure_ascii=False,
    ).encode("utf-8")
    print("discovery responder listening on udp://0.0.0.0:%d" % udp_port, flush=True)

    while True:
        try:
            data, addr = sock.recvfrom(512)
            if data and DISCOVERY_MAGIC in data:
                sock.sendto(reply, addr)
        except OSError:
            time.sleep(0.2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8088)
    ap.add_argument("--discovery-port", type=int, default=DISCOVERY_PORT)
    args = ap.parse_args()
    if _board_alive(args.port):
        print("board already running on port %d, exit" % args.port, flush=True)
        return
    sample_once()
    threading.Thread(target=sampler, daemon=True).start()
    threading.Thread(target=lambda: (time.sleep(20), sample_once()), daemon=True).start()
    threading.Thread(target=weather, daemon=True).start()
    threading.Thread(target=_note_slot_worker, daemon=True).start()
    threading.Thread(
        target=_discovery_responder,
        args=(args.port, args.discovery_port),
        daemon=True,
    ).start()
    try:
        srv = BoardServer(("0.0.0.0", args.port), Handler)
    except OSError as exc:
        print("board bind failed: %s" % exc, flush=True)
        return
    print("board on http://0.0.0.0:%d/board" % args.port, flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()

