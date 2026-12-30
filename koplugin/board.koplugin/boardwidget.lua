--[[--
KindleBoard：把 PC 上的看板图片全屏显示在 Kindle 上。
点首页分区进详情页，idle_seconds 秒没操作自动回首页，长按全屏退出。
--]]

local Device = require("device")
local ImageWidget = require("ui/widget/imagewidget")
local InfoMessage = require("ui/widget/infomessage")
local InputContainer = require("ui/widget/container/inputcontainer")
local PluginShare = require("pluginshare")
local UIManager = require("ui/uimanager")
local logger = require("logger")
local ltn12 = require("ltn12")
local _ = require("gettext")

local socket = require("socket")
local http = require("socket.http")
local json = require("json")
local has_nm, NetworkMgr = pcall(require, "ui/network/manager")

local Screen = Device.screen

local DEFAULT_SERVER = "http://192.168.1.100:8088"
local DISCOVERY_PORT = 8089
local DISCOVERY_MAGIC = "KINDLEBOARD_DISCOVER"
local CACHE_DIR = "/tmp/kindleboard"
local SERVER_DIR = "/mnt/us/kindleboard"
local SERVER_FILE = SERVER_DIR .. "/server.txt"
-- 连不上服务器时显示这张离线说明（随插件一起部署在插件目录里）
local OFFLINE_PATH = "/mnt/us/koreader/plugins/board.koplugin/offline.png"

-- 与 board.py 的 HOME_REGIONS 保持一致（竖图 600x800 像素坐标）
local DEFAULT_REGIONS = {
    { id = "time",    rect = { 349,  20, 250, 320 } },
    { id = "token",   rect = { 359, 366, 222, 380 } },
    { id = "perf",    rect = { 199, 366, 144, 380 } },
    { id = "weather", rect = {  39,  20, 294, 310 } },
    { id = "note",    rect = {  23, 332, 146, 278 } },
    { id = "avatar",  rect = {  19, 620, 140, 150 }, action = "refresh_note" },
}
local DEFAULT_DETAILS = {
    time = "/d/time.png",
    token = "/d/token.png",
    perf = "/d/perf.png",
    weather = "/d/weather.png",
    note = "/d/note.png",
}

local function read_server()
    local f = io.open(SERVER_FILE, "r")
    if f then
        local line = f:read("*l")
        f:close()
        if line then
            -- 去掉行尾的 \r、空格：脚本写文件时万一带了 CRLF 也不至于把地址弄坏
            line = line:gsub("^%s+", ""):gsub("%s+$", "")
        end
        if line and line ~= "" then
            return line
        end
    end
    return DEFAULT_SERVER
end

local function save_server(url)
    os.execute("mkdir -p " .. SERVER_DIR)
    local f = io.open(SERVER_FILE, "w")
    if f then
        f:write(url .. "\n")
        f:close()
    end
end

local function discover_server()
    local ok, found = pcall(function()
        local udp = socket.udp()
        if not udp then return nil end
        udp:setoption("broadcast", true)
        udp:settimeout(0.8)
        for _ = 1, 2 do
            udp:sendto(DISCOVERY_MAGIC, "255.255.255.255", DISCOVERY_PORT)
            local data, ip = udp:receivefrom()
            if data and ip then
                local jok, info = pcall(json.decode, data)
                if jok and type(info) == "table" and info.service == "kindleboard" then
                    local port = tonumber(info.port) or 8088
                    udp:close()
                    return "http://" .. ip .. ":" .. tostring(port)
                end
            end
        end
        udp:close()
        return nil
    end)
    if ok then return found end
    return nil
end

local function read_all(path)
    local f = io.open(path, "rb")
    if not f then return nil end
    local data = f:read("*a")
    f:close()
    return data
end

local function file_exists(path)
    local f = io.open(path, "rb")
    if f then
        f:close()
        return true
    end
    return false
end

local function same_file(a, b)
    local da, db = read_all(a), read_all(b)
    if not da or not db then return false end
    return da == db
end

local BoardWidget = InputContainer:extend{
    mode = "home",
    idle_seconds = 60,
    refresh_seconds = 30,
    offline_threshold = 3,
    home_path = "/p1.png",
    -- 看板是全屏独占的，吞掉所有没匹配到点击区的手势，
    -- 免得滑一下就被下层（书架/阅读器）的 multiswipe 接走。
    stop_events_propagation = true,
}

function BoardWidget:init()
    self.dimen = Screen:getSize()
    self.server = read_server()
    self._fail_count = 0
    self._closed = false
    os.execute("mkdir -p " .. CACHE_DIR)
    -- Kindle 系统层：不屏保、不息屏（插着电一直亮）
    os.execute("lipc-set-prop com.lab126.powerd preventScreenSaver 1")
    -- 顺便让 KOReader 自己的自动休眠别插手
    self._old_keepalive = PluginShare.keepalive
    self._old_pause_auto_suspend = PluginShare.pause_auto_suspend
    PluginShare.keepalive = true
    PluginShare.pause_auto_suspend = true
    self:_ensureWifi()
    self:_loadLayout()
    self:_registerZones()
    self:_showHome()
end

-- 静默检查并拉起 Kindle Wi-Fi（不弹窗、不阻塞 UI）
function BoardWidget:_ensureWifi(force)
    local is_on, is_conn = true, true
    if has_nm and NetworkMgr then
        local ok1, v1 = pcall(NetworkMgr.isWifiOn, NetworkMgr)
        if ok1 then is_on = v1 end
        local ok2, v2 = pcall(NetworkMgr.isConnected, NetworkMgr)
        if ok2 then is_conn = v2 end
    end
    if is_on and is_conn then
        return true
    end
    local now = os.time()
    if not force and self._last_wifi_restore and (now - self._last_wifi_restore) < 60 then
        return false
    end
    self._last_wifi_restore = now
    logger.info("KindleBoard: wifi not ready (on=", tostring(is_on), ", conn=", tostring(is_conn), "), restoring async")
    if has_nm and NetworkMgr and NetworkMgr.restoreWifiAsync then
        pcall(NetworkMgr.restoreWifiAsync, NetworkMgr)
    else
        os.execute("lipc-set-prop com.lab126.cmd wirelessEnable 1 2>/dev/null; lipc-set-prop com.lab126.wifid enable 1 2>/dev/null")
    end
    return false
end

function BoardWidget:_fetch(url, dest)
    local body = {}
    local old_timeout = http.TIMEOUT
    http.TIMEOUT = 3
    local pok, res, code = pcall(http.request, {
        url = url,
        sink = ltn12.sink.table(body),
        timeout = 3,
    })
    http.TIMEOUT = old_timeout
    if not pok or not res or (code and code ~= 200) then
        logger.warn("KindleBoard: fetch failed", url, tostring(code))
        return false
    end
    local payload = table.concat(body)
    if #payload < 64 then
        logger.warn("KindleBoard: short payload", url, #payload)
        return false
    end
    local f = io.open(dest, "wb")
    if not f then return false end
    f:write(payload)
    f:close()
    return true
end

function BoardWidget:_request(url)
    local old_timeout = http.TIMEOUT
    http.TIMEOUT = 3
    local ok = pcall(http.request, {
        url = url,
        sink = ltn12.sink.null(),
        timeout = 3,
    })
    http.TIMEOUT = old_timeout
    return ok
end

function BoardWidget:_tryDiscover()
    local now = os.time()
    if self._last_discover and (now - self._last_discover) < 15 then
        return false
    end
    self._last_discover = now
    local found = discover_server()
    if found and found ~= "" then
        logger.info("KindleBoard: auto-discovered server", found)
        self.server = found
        save_server(found)
        return true
    end
    return false
end

function BoardWidget:_loadLayout()
    self.regions = DEFAULT_REGIONS
    self.details = DEFAULT_DETAILS
    local tmp = CACHE_DIR .. "/layout.json"
    local fetched = self:_fetch(self.server .. "/api/layout.json", tmp)
    if not fetched and self:_tryDiscover() then
        fetched = self:_fetch(self.server .. "/api/layout.json", tmp)
    end
    if fetched then
        local txt = read_all(tmp)
        local ok, data = false, nil
        if txt then
            ok, data = pcall(json.decode, txt)
        end
        if ok and type(data) == "table" then
            self.regions = data.regions or self.regions
            self.details = data.details or self.details
            self.idle_seconds = tonumber(data.idle_seconds) or self.idle_seconds
            self.refresh_seconds = tonumber(data.refresh_seconds) or self.refresh_seconds
            if data.home then self.home_path = data.home end
            logger.info("KindleBoard: layout loaded,", #self.regions, "regions")
        end
    end
end

function BoardWidget:_registerZones()
    local zones = {}
    local w, h = self.dimen.w, self.dimen.h
    for _, r in ipairs(self.regions) do
        local rid = r.id
        local raction = r.action
        local rect = r.rect
        if rid and rect and #rect == 4 then
            zones[#zones + 1] = {
                id = "kb_" .. rid,
                ges = "tap",
                screen_zone = {
                    ratio_x = rect[1] / w,
                    ratio_y = rect[2] / h,
                    ratio_w = rect[3] / w,
                    ratio_h = rect[4] / h,
                },
                handler = function(ges)
                    if raction == "refresh_note" then
                        self:_refreshNote()
                    elseif raction == "media_toggle" then
                        self:_request(self.server .. "/api/media/toggle")
                        self:_showHome(true)
                    else
                        self:onRegionTap(rid)
                    end
                    return true
                end,
            }
        end
    end
    zones[#zones + 1] = {
        id = "kb_exit",
        ges = "hold",
        -- 只在右上角长按才退出：全屏 hold 会被"点得慢一点"误触，
        -- e-ink 上按一下常常就超过 1 秒，露出下面的阅读器。
        screen_zone = {
            ratio_x = 0.80,
            ratio_y = 0,
            ratio_w = 0.20,
            ratio_h = 0.15,
        },
        handler = function(ges)
            UIManager:close(self)
            return true
        end,
    }
    if self._offline then
        -- 离线时点击屏幕任意位置立即重试连接（右上角长按仍可退出进书架/USB 模式），
        -- 避免误触退出看板后定时轮询停止、电脑开机无法自动连回。
        zones[#zones + 1] = {
            id = "kb_retry_tap",
            ges = "tap",
            screen_zone = {
                ratio_x = 0,
                ratio_y = 0,
                ratio_w = 1,
                ratio_h = 1,
            },
            handler = function(ges)
                self._last_discover = nil
                self:_ensureWifi(true)
                self:_showHome(true)
                return true
            end,
        }
    end
    self:registerTouchZones(zones)
end

function BoardWidget:_setImage(path)
    local old = self[1]
    self[1] = ImageWidget:new{
        file = path,
        width = self.dimen.w,
        height = self.dimen.h,
        file_do_cache = false,
    }
    if old and old.free then
        pcall(old.free, old)
    end
    UIManager:setDirty(self, "full")
end

-- 下载 url 到 dest；内容没变就不重画（force=true 时即使没变也重画）。
-- 仅在本次实时拉取成功时返回 true，避免旧缓存掩盖断联导致跳过 UDP 自动发现。
function BoardWidget:_fetchAndShow(url, dest, force)
    local tmp = dest .. ".new"
    if self:_fetch(url, tmp) then
        local changed = not same_file(tmp, dest)
        if changed then
            os.rename(tmp, dest)
        else
            os.remove(tmp)
        end
        if changed or force then
            self:_setImage(dest)
        end
        return true
    end
    os.remove(tmp)
    return false
end

function BoardWidget:_showHome(force)
    if self._closed then return end
    local was_home = self.mode == "home"
    local was_offline = self._offline
    local cache_path = CACHE_DIR .. "/home.png"
    self.mode = "home"
    self._offline = false
    local discovered = false
    local ok = self:_fetchAndShow(self.server .. self.home_path, cache_path,
        force or not was_home or was_offline)
    if not ok then
        self:_ensureWifi()
        if self:_tryDiscover() then
            discovered = true
            self:_loadLayout()
            ok = self:_fetchAndShow(self.server .. self.home_path, cache_path, true)
        end
    end
    if ok then
        self._fail_count = 0
        self._warned = nil
        if was_offline then
            if not discovered then
                self:_loadLayout()
            end
            -- 恢复在线：去掉离线时的全屏重试区，恢复正常分区点击
            self:_registerZones()
        end
    else
        self._fail_count = (self._fail_count or 0) + 1
        local has_cache = file_exists(cache_path)
        if has_cache and not was_offline and self._fail_count < self.offline_threshold then
            -- 短暂网络抖动：先保留旧画面不闪屏，但继续走定时器重试与自动发现
            if force or not was_home then
                self:_setImage(cache_path)
            end
        else
            -- 连续多次连不上（或无缓存）时显示离线说明图，同时保持定时器继续轮询重连
            local showed = false
            if file_exists(OFFLINE_PATH) then
                if not was_offline then
                    self._offline = true
                    self:_setImage(OFFLINE_PATH)
                    self:_registerZones()
                else
                    self._offline = true
                end
                showed = true
            end
            if not showed and not self._warned then
                self._warned = true
                UIManager:show(InfoMessage:new{
                    text = _("连不上看板服务器：") .. self.server
                        .. "\n" .. _("确认电脑上的 board.py 已启动，Kindle 和电脑在同一个 WiFi。"),
                    timeout = 5,
                })
            end
        end
    end
    self:_resetTimer(self.refresh_seconds)
end

-- 点头像：让 PC 换一句语录，然后强制重画首页
function BoardWidget:_refreshNote()
    self:_request(self.server .. "/api/refresh_note")
    self:_showHome(true)
end

function BoardWidget:onRegionTap(id)
    if self.mode ~= "home" then
        -- 详情页里点任意处回首页
        self:_showHome()
        return
    end
    local rel = self.details and self.details[id]
    if not rel then return end
    self.mode = id
    local ok = self:_fetchAndShow(self.server .. rel, CACHE_DIR .. "/detail_" .. id .. ".png", true)
    if not ok then
        self.mode = "home"
        UIManager:show(InfoMessage:new{
            text = _("详情页没取到，等会儿再点一次。"),
            timeout = 3,
        })
    end
    self:_resetTimer(self.idle_seconds)
end

function BoardWidget:_resetTimer(seconds)
    if self.tick_action then
        UIManager:unschedule(self.tick_action)
        self.tick_action = nil
    end
    local action
    action = function()
        if self.tick_action == action then
            self.tick_action = nil
        end
        self:_showHome()
    end
    self.tick_action = action
    UIManager:scheduleIn(seconds, action)
end

function BoardWidget:onNetworkConnected()
    if self._closed then return end
    if self._offline or (self._fail_count or 0) > 0 then
        logger.info("KindleBoard: network connected, scheduling immediate reconnect")
        self._last_discover = nil
        UIManager:scheduleIn(1, function()
            if not self._closed then
                self:_showHome(true)
            end
        end)
    end
end

function BoardWidget:onResume()
    if self._closed then return end
    os.execute("lipc-set-prop com.lab126.powerd preventScreenSaver 1")
    self._last_discover = nil
    self:_ensureWifi(true)
    UIManager:scheduleIn(2, function()
        if not self._closed then
            self:_showHome(true)
        end
    end)
end

function BoardWidget:onCloseWidget()
    self._closed = true
    if self.tick_action then
        UIManager:unschedule(self.tick_action)
        self.tick_action = nil
    end
    os.execute("lipc-set-prop com.lab126.powerd preventScreenSaver 0")
    PluginShare.keepalive = self._old_keepalive
    PluginShare.pause_auto_suspend = self._old_pause_auto_suspend
    if self.on_close then
        self.on_close()
    end
end

return BoardWidget
