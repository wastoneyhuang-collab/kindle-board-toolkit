--[[--
Kindle 看板插件的入口：在「更多工具」菜单里开看板，
如果是从 KindleBoard.sh 启动（带 /mnt/us/.kb_autostart 标记），则自动进入看板。
--]]

local UIManager = require("ui/uimanager")
local WidgetContainer = require("ui/widget/container/widgetcontainer")
local _ = require("gettext")

local Board = WidgetContainer:extend{
    name = "board",
    is_doc_only = false,
}

local AUTOSTART_FLAG = "/mnt/us/.kb_autostart"

function Board:init()
    self.ui.menu:registerToMainMenu(self)
    local f = io.open(AUTOSTART_FLAG, "r")
    if f then
        f:close()
        os.remove(AUTOSTART_FLAG)
        UIManager:scheduleIn(0.8, function()
            if not self.board then
                self:startBoard()
            end
        end)
    end
end

function Board:addToMainMenu(menu_items)
    menu_items.kindle_board = {
        text = _("Kindle 看板"),
        sorting_hint = "more_tools",
        callback = function()
            self:startBoard()
        end,
    }
end

function Board:startBoard()
    if self.board then return end
    local BoardWidget = require("boardwidget")
    self.board = BoardWidget:new{
        on_close = function()
            self.board = nil
        end,
    }
    UIManager:show(self.board)
end

return Board
