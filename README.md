# Kindle Board Toolkit（Kindle 一键部署与电子墨水屏看板套件）

将闲置的 **Kindle（已验证 KT4 / J9G29R，固件 5.18.1）** 改造为桌面低功耗电子墨水屏信息看板的一站式工具集。

项目整合了 **Windows 图形化一键刷机与部署工具**、**Python 服务端 800×600 墨水屏渲染引擎**、**可视化布局配置器** 以及 **KOReader Lua 触摸交互插件**，实现从环境部署、局域网地址自动同步到桌面常亮看板展示的完整闭环。

![Kindle 看板效果示意](docs/board-preview.png)

---

## 核心特性

- **电子墨水屏看板引擎（`board/board.py`）**
  - 基于 Python + Pillow 服务端实时渲染 `800×600` 高对比度黑白/灰度 PNG，专为电子墨水屏优化排版与刷新体验。
  - 模块化双栏布局：左侧固定时钟/日历与天气，右侧支持自由组合 **系统性能监控（CPU/内存/网速）**、**课程表/日程（`.ics`）**、**股票行情**、**待办清单**、**便签/语录**、**API 用量统计** 等模块。
  - 支持触摸分区进入详情页，60 秒无操作自动返回首页。
- **可视化布局配置工具（`board/config_ui.py`）**
  - 提供 Windows 桌面 GUI，无需手改 JSON 即可调整城市、右侧功能模块组合、股票代码与待办事项，并实时预览效果。
- **KOReader 原生交互插件（`koplugin/board.koplugin`）**
  - 基于 Lua 开发的 KOReader 插件，支持从 Kindle 书库通过 `KindleBoard.sh` 一键全屏进入看板，支持点按进入详情页、右上角长按退出及断网离线说明图提示。
- **一键刷机部署与 IP 自动同步（`flasher/`）**
  - `flash_ui.py` + `flash_core.py`：封装 Kindle 识别、越狱材料写入、填盘防官方更新、越狱结果校验、KOReader 安装、重复入口修复及看板入口安装流程。
  - `sync-address.ps1`：自动识别宿主机有效物理网卡局域网 IP（过滤虚拟网卡），同步写入 Kindle 的 `kindleboard/server.txt`，并按当前 IP 重新渲染离线提示图。

---

## 项目结构

```text
kindle-board-toolkit/
├── board/                         # 看板服务端与可视化配置工具
│   ├── board.py                   # 800x600 服务端渲染与 HTTP 服务
│   ├── config_ui.py               # 布局可视化配置 GUI
│   ├── board.config.example.json  # 布局配置示例
│   ├── note.txt                   # 语录示例
│   ├── start-board.bat            # Windows 一键启动（自动安装依赖）
│   ├── start-board.vbs            # 后台静默启动脚本
│   └── KindleBoardConfig.spec     # PyInstaller 打包配置
├── koplugin/                      # Kindle 端 KOReader 插件
│   ├── KindleBoard.sh             # Kindle 书库一键启动入口
│   └── board.koplugin/            # Lua 插件源码与离线提示图
├── flasher/                       # 一键刷机部署与地址同步工具
│   ├── flash_core.py              # 核心部署与校验逻辑
│   ├── flash_ui.py                # Windows GUI 界面
│   ├── sync-address.ps1           # 局域网 IP 自动同步脚本
│   ├── sync-address.bat           # 同步脚本双击入口
│   ├── render_poster.py           # 动态生成离线提示图
│   └── KindleFlash.spec           # PyInstaller 打包配置
├── docs/
│   ├── board-preview.png          # 看板效果示意图
│   └── USAGE.md                   # 详细操作与排障指南
├── requirements.txt               # Python 依赖
├── DISCLAIMER.md                  # 免责声明
└── LICENSE                        # 开源协议
```

---

## 快速开始

### 1. 环境准备
- Windows 10 / 11
- Python 3.10+（安装时勾选 `Add Python to PATH`）

安装依赖：

```bash
pip install -r requirements.txt
```

### 2. 启动看板服务端
复制示例配置并启动服务：

```bash
cd board
copy board.config.example.json board.config.json
python board.py
```

或直接双击 `board/start-board.bat`（自动检测并安装 `Pillow` 与 `psutil` 后后台运行）。

启动后，在电脑浏览器访问 `http://127.0.0.1:8088/board` 即可预览看板画面。

### 3. 启动可视化配置器
```bash
python board/config_ui.py
```

### 4. 部署到 Kindle 与地址同步
- 详细刷机、安装 KOReader、安装看板插件与排障步骤请查看 [详细使用说明](docs/USAGE.md)。
- 电脑局域网 IP 变化导致 Kindle 连不上时，插上 Kindle 后双击 `flasher/sync-address.bat` 即可自动同步最新地址。

---

## 致谢与开源说明

本项目源码仓库仅包含本人编写的脚本、服务端渲染引擎、GUI 配置工具及 KOReader Lua 插件，**不包含第三方闭源固件或大体积二进制安装包**。

本工具的部署流程依赖并致谢以下优秀的开源社区与项目：
- **Kindle 越狱社区材料**：来自 [kindlemodding.org](https://kindlemodding.org/) 等公开社区项目，版权归各自原作者所有。
- **KOReader**：[koreader/koreader](https://github.com/koreader/koreader)（采用 **GPLv3** 开源协议）。

使用前请务必阅读 [免责声明（DISCLAIMER.md）](DISCLAIMER.md)。本项目仅用于个人合法拥有设备的学习与研究，操作风险由使用者自行承担。

## License

本项目原创代码部分采用 [MIT License](LICENSE) 开源；涉及的第三方项目遵循其各自原有开源协议。
