# Kindle Board Toolkit（Kindle 一键部署与电子墨水屏看板套件）

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Lua](https://img.shields.io/badge/Lua-KOReader%20Plugin-2C2D72)
![Android](https://img.shields.io/badge/Android-Companion%20App%20(32KB)-3DDC84)
![License](https://img.shields.io/badge/License-MIT-green)
![Status](https://img.shields.io/badge/Version-v1.7.1%20%E5%B7%B2%E7%9C%9F%E6%9C%BA%E9%AA%8C%E8%AF%81-brightgreen)

> **版本状态说明**：
> - **v1.0 – v1.7 全套功能已在本机与 Kindle 真机实测验证**：涵盖 Kindle 第 10 代青春版（KT4 / `J9G29R`，固件 `5.18.1`）越狱部署、167 PPI 墨水屏高对比网格排版、11 个模块化卡片（倒数日、音乐播放控制、科技简讯、黑白抖动小相框、倒计时 DDL 等）、Windows 统一控制台、36.5 KB 原生 Android 伴侣 App、KOReader Lua 触摸插件与 3D 打印固定插槽。

将闲置的 **Kindle 第 10 代青春版（带阅读灯，型号 `J9G29R` / 代号 `KT4`，固件 `5.18.1`）** 改造为桌面低功耗电子墨水屏信息看板的一站式工具集。

> **机型兼容性说明**：本项目**仅在 Kindle 第 10 代青春版（中国大陆 2019/2020 年发售、带阅读灯版本，`J9G29R` / `KT4`，固件 `5.18.1`）上实测通过**，其他 Kindle 机型或固件版本未经测试，**不保证可用**（尤其是刷机/越狱流程，请勿在其他型号上盲目尝试）。

项目整合了 **Windows 图形化一键刷机与部署工具**、**Python 服务端 800×600 墨水屏渲染引擎**、**可视化布局配置器** 以及 **KOReader Lua 触摸交互插件**，实现从环境部署、局域网地址自动同步到桌面常亮看板展示的完整闭环。

| 真机实拍（含 3D 打印左右固定插槽） | 800×600 渲染效果图 |
| :---: | :---: |
| ![Kindle 真机实拍](docs/real-device-photo.jpg) | ![Kindle 看板效果示意](docs/board-preview.png) |

---

## 系统架构

```mermaid
flowchart LR
    subgraph PC["Windows 宿主机"]
        UI["config_ui.py<br/>可视化布局配置 GUI"] --> CFG["board.config.json<br/>note.txt / schedule.ics / usage.json"]
        CFG --> SRV["board.py<br/>HTTP 服务 + Pillow 800x600 渲染"]
        SYNC["flasher/sync-address.ps1<br/>局域网 IP 识别与同步"]
    end

    subgraph Kindle["Kindle 设备 (KOReader)"]
        ENTRY["KindleBoard.sh<br/>书库一键启动入口"] --> PLUGIN["board.koplugin (Lua)<br/>全屏显示 / 触摸详情 / 自动回首页"]
    end

    SRV -- "LAN HTTP (:8088)<br/>PNG 画面与详情页" --> PLUGIN
    PLUGIN -. "UDP :8089 广播发现<br/>IP 变更自动重连" .-> SRV
    SYNC -. "USB 写入 server.txt<br/>(首次或备用同步)" .-> Kindle
```

---

## 核心特性

- **电子墨水屏看板引擎（`board/board.py`）**
  - 基于 Python + Pillow 服务端实时渲染 `800×600` 高对比度黑白/灰度 PNG（Zpix 12px 整数倍像素对齐 + 2px 纯黑极简网格）。
  - 模块化双栏布局：左侧固定时钟/日历与天气，右侧支持自由组合 **系统性能监控**、**课程表（`.ics`）**、**带倒计时日程 DDL**、**重要倒数日**、**正在播放音乐（Windows SMTC，点按切换播放/暂停）**、**科技简讯（IT之家 / 少数派 / GitHub Trending）**、**黑白像素抖动小相框**、**股票行情**、**便签/每日语录** 与 **API / Token 用量** 等 11 个模块。
  - 支持触摸分区进入详情页，60 秒无操作自动返回首页。
- **统一桌面控制台（`board/config_ui.py` + `board/kindle_sync.py`）**
  - 一个窗口集成 **看板服务一键启停**、**实时状态与局域网地址显示**、**一键同步地址到 Kindle**、**浏览器预览** 与 **可视化模块配置**，无需再到处找零散 `.bat` 脚本。
  - 内置 `API / Token 用量` 数据源状态提示，以及 **每日语录独立管理**（支持手动编辑、本地语录池轮换、兼容外部 `dsh` 写入，或直接配置 DeepSeek / OpenAI 兼容 API Key 自动生成）。
- **KOReader 原生交互插件（`koplugin/board.koplugin`）**
  - 基于 Lua 开发的 KOReader 插件，支持从 Kindle 书库通过 `KindleBoard.sh` 一键全屏进入看板，支持点按进入详情页、右上角长按退出及断网离线说明图提示。
  - **局域网 UDP 自动发现（v1.3）**：当电脑局域网 IP 变化导致旧地址连接失败时，Kindle 自动向局域网广播 `UDP :8089` 探测包，收到宿主机应答后自动从回包来源解析新 IP、写回 `server.txt` 并无缝重连，告别反复插线同步。
- **Android 手机伴侣 App（`android/`，v1.6，纯原生 ~32 KB APK）**
  - Material Design 极简风格，打开即通过 **`UDP :8089` 自动发现局域网电脑**（亦支持手动填 IP）；
  - **日程 / DDL 管理**：系统日期选择器设定截止日期，看板自动按紧急度排序并显示 `今天 / 明天 / D-N / 逾期` 倒计时；
  - **看板编辑与课表导入**：手机端查看 800×600 实时预览、切换右侧三格模块、改城市/便签，并支持直接选择手机里的 WakeUp `.ics` 文件上传导入课表；
  - **语录与配图管理**：随时修改/切换每日语录、从手机相册选图一键上传更换右下角配图或恢复默认。
- **3D 打印固定插槽（`hardware/`，SolidWorks 建模）**
  - 左右分体式两片结构（[kindle-slot-left.stl](hardware/kindle-slot-left.stl) / [kindle-slot-right.stl](hardware/kindle-slot-right.stl)，支持 GitHub 网页直接 3D 预览），右侧预留 USB 数据线插口。
  - **仅支持 Kindle 横放**，通过双面胶固定，适用于**左右两侧均有固定面**的场景（详见 [hardware/README.md](hardware/README.md)）。
- **一键刷机部署与 IP 自动同步（`flasher/`）**
  - `flash_ui.py` + `flash_core.py`：封装 Kindle 识别、越狱材料写入、填盘防官方更新、越狱结果校验、KOReader 安装、重复入口修复、看板入口安装以及 **一键写入 24h 常亮 / 恢复息屏脚本（`KeepAwake.sh` / `RestoreSleep.sh`）**。
  - `sync-address.ps1`：自动识别宿主机有效物理网卡局域网 IP（过滤虚拟网卡），同步写入 Kindle 的 `kindleboard/server.txt`，并按当前 IP 重新渲染离线提示图。

---

## 项目结构

```text
kindle-board-toolkit/
├── board/                         # 看板服务端与统一桌面控制台
│   ├── board.py                   # 800x600 服务端渲染引擎、HTTP 服务与可选 AI 语录生成
│   ├── config_ui.py               # 统一控制台 GUI（服务启停 / 地址同步 / 布局与语录配置）
│   ├── kindle_sync.py             # 局域网 IP 识别、Kindle 盘符检测与服务生命周期管理
│   ├── board.config.example.json  # 布局与可选 AI 语录配置示例
│   ├── note.txt                   # 每日语录示例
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
├── hardware/                      # SolidWorks 3D 打印结构件（支持网页 3D 预览）
│   ├── README.md                  # 安装条件与使用说明
│   ├── kindle-slot-left.stl       # 左侧插槽
│   └── kindle-slot-right.stl      # 右侧插槽（带数据线插口）
├── requirements.txt               # Python 依赖
├── DISCLAIMER.md                  # 免责声明
└── LICENSE                        # 开源协议
```

---

## 快速开始

### 1. 环境准备
- Windows 10 / 11
- Python 3.10+（安装时勾选 `Add Python to PATH`）

```bash
pip install -r requirements.txt
```

### 2. 启动统一控制台（推荐）
直接运行统一控制台，一个界面即可完成 **启动服务、预览画面、配置模块、同步地址到 Kindle**：

```bash
python board/config_ui.py
```

### 3. 命令行单独启动看板服务端
```bash
cd board
copy board.config.example.json board.config.json
python board.py
```

或直接双击 `board/start-board.bat`（自动检测并安装 `Pillow` 与 `psutil` 后后台运行）。启动后访问 `http://127.0.0.1:8088/board` 即可预览看板画面。

### 4. 部署到 Kindle 与地址同步
- 详细刷机、安装 KOReader、安装看板插件与排障步骤请查看 [详细使用说明](docs/USAGE.md)。
- 电脑局域网 IP 变化导致 Kindle 连不上时，插上 Kindle 后在控制台点击 **「同步地址到 Kindle」**（或双击 `flasher/sync-address.bat`）即可自动同步最新地址。

---

## 数据源与外部工具联动说明

看板各模块均支持独立运行，部分扩展模块需要对应的本地数据文件（放入 `board/` 目录即可自动读取）：

| 模块 | 依赖文件（位于 `board/`） | 说明 |
| --- | --- | --- |
| **每日语录（`note`）** | `note.txt` / `note_pool.json` / `ai_note` | 开箱即用（内置本地语录池），支持在控制台手动编辑、配合外部 `dsh` 写入，或配置 DeepSeek / OpenAI 兼容 API Key 自动生成 |
| **API / Token 用量（`token`）** | `usage.json` | 需配合外部客户端/助手（如 `dsh`）导出的用量 JSON 文件；未提供时自动优雅降级显示引导提示，不影响其他模块运行 |
| **课程表 / 日程（`nextclass`）** | `schedule.ics` | 标准 iCalendar (`.ics`) 文件，放入后自动解析下一节课程与周视图 |
| **右下角配图** | `photo.png` | 可选，放入后自动裁剪并二值化/灰度化适配墨水屏显示 |

---

## 版本演进（Changelog）

- [x] **v1.1 统一控制面板**：将“启停服务、布局配置、一键地址同步”整合进单一桌面控制台，减少零散脚本入口
- [x] **v1.2 内置可选 AI 语录生成与优雅降级**：支持在本地配置 DeepSeek / OpenAI 兼容 API Key 自动生成每日语录，内置默认语录池及 `token` 数据源引导提示，解除对外部工具的强依赖
- [x] **v1.3 局域网自动发现**：增加 `UDP :8089` 广播发现与应答机制，电脑 IP 变更后 Kindle 自动解析新地址、自愈 `server.txt` 并重连
- [x] **v1.4 一键 24h 常亮脚本**：在 `Kindle Flasher` 维护区新增一键写入 `KeepAwake.sh` / `RestoreSleep.sh`（基于 `lipc-set-prop com.lab126.powerd preventScreenSaver`），支持在 Kindle 书库一键切换 24 小时常亮与恢复自动息屏
- [x] **v1.5 167 PPI 墨水屏深度可读性优化**：极简 2px 纯黑高对比网格、Zpix 12px 整数倍像素对齐、108px 主时间/温度、24px 天气细节与 `MON–SUN` 大写星期柱状图（平方根自适应防压扁）、内置默认配图与自定义图片免重启热替换
- [x] **v1.6 Android 伴侣 App 与倒计时日程**：新增纯原生 Android 客户端（~36 KB APK），支持 `UDP :8089` 自动发现与局域网扫描、带日期倒计时的 DDL 管理、实时预览与布局编辑、`.ics` 课表上传以及手机相册换配图
- [x] **v1.7 个性化与实用模块扩展**：新增 **重要倒数日（`countdown`）**、**正在播放音乐（`music`，Windows SMTC + 点按切换播放/暂停）**、**科技简讯（`news`，可切 IT之家/少数派 RSS 与 GitHub Trending）** 与 **1-bit 黑白像素抖动小相框（`frame`）**，并全部同步接入电脑控制台与 Android 伴侣 App
- [x] **v1.7.1 断联自愈与开机自动重连修复**：修复 `boardwidget.lua` 存在旧缓存时吞掉断联状态导致跳过 `UDP :8089` 自动发现的问题；新增静默 Wi-Fi 自愈（`NetworkMgr:restoreWifiAsync`）、`NetworkConnected` / `Resume` 事件即时重连，以及离线页单击重试（右上角长按退出）

---

## 致谢与开源说明

> **说明**：项目需求、真机调试及 `hardware/` 中的 3D 结构件均为本人使用 SolidWorks 独立完成，部分软件代码与脚本在 AI 辅助下编写。

本项目源码仓库仅包含本人编写的脚本、服务端渲染引擎、GUI 配置工具及 KOReader Lua 插件，**不包含第三方闭源固件或大体积二进制安装包**。

本工具的部署流程依赖并致谢以下优秀的开源社区与项目：
- **Kindle 越狱社区材料**：来自 [kindlemodding.org](https://kindlemodding.org/) 等公开社区项目，版权归各自原作者所有。
- **KOReader**：[koreader/koreader](https://github.com/koreader/koreader)（采用 **GPLv3** 开源协议）。

使用前请务必阅读 [免责声明（DISCLAIMER.md）](DISCLAIMER.md)。本项目仅用于个人合法拥有设备的学习与研究，操作风险由使用者自行承担。

## License

本项目原创代码部分采用 [MIT License](LICENSE) 开源；涉及的第三方项目遵循其各自原有开源协议。
