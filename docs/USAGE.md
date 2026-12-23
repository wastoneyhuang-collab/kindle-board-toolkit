# 详细使用说明

> 适用设备：**仅在 Kindle 第 10 代青春版（带阅读灯，型号 `J9G29R` / `KT4`，固件 `5.18.1`）实测通过**；其他机型或固件版本未经验证，不保证可用，请勿盲目操作。

## 一、准备工作
1. Windows 10 / 11 电脑，已安装 Python 3.10+（勾选 `Add Python to PATH`）。
2. Kindle 电量保持在 50% 以上，准备一根支持数据传输的 USB 数据线。
3. 关闭可能占用 Kindle 磁盘的软件（网盘同步、资源管理器预览窗格等）。
4. 刷机期间保持 Kindle **关闭 Wi-Fi / 开启飞行模式**，防止官方自动升级固件。

## 二、越狱与安装 KOReader
1. 运行一键刷机工具（源码运行 `python flasher/flash_ui.py`，或使用打包后的 `KindleFlash.exe`）。
2. 用数据线将 Kindle 连接电脑，等待界面识别 Kindle 盘符与剩余空间。
3. 点击 **开始刷机（一键）**，等待越狱材料写入完成。
4. 界面提示拔线后，安全弹出并拔掉数据线。
5. 在 Kindle 书库首页点开越狱引导文档，等待自动运行并重启（期间请勿按电源键、插线或连 Wi-Fi）。
6. 重启完成后重新连接电脑，点击 **插回后验证结果**，确认显示越狱成功。
7. 点击 **安装 KOReader**，完成后书库首页会出现 KOReader 入口。

## 三、启动并连接电子墨水屏看板
看板服务端运行在 Windows 电脑上，Kindle 通过局域网拉取渲染好的 `800×600` PNG 画面。

1. 双击 `board/start-board.bat`（或运行 `python board/board.py`）启动服务端。
   - 在电脑浏览器打开 `http://127.0.0.1:8088/board` 可查看实时预览。
2. Kindle 插上电脑时，通过刷机工具点击 **安装看板入口**，将 `koplugin/board.koplugin` 与 `KindleBoard.sh` 写入 Kindle 并记录电脑局域网 IP。
3. 拔线后在 Kindle 书库点击 **Kindle Board** 进入全屏看板：
   - 点击模块可进入详情页；
   - 60 秒无操作自动返回首页；
   - 长按右上角退出看板。
4. 确保 Kindle 与电脑连接在同一局域网（校园网如有客户端隔离，建议使用电脑开启移动热点给 Kindle 连接），并允许 Windows 防火墙放行 `8088` 端口。

## 四、电脑 IP 变更后的地址同步
如果路由器重新分配了电脑 IP 导致 Kindle 无法连接：
1. 将 Kindle 退回原生书库并连接电脑（进入 USB 传输模式）。
2. 双击 `flasher/sync-address.bat`，脚本会自动识别电脑当前有效局域网地址并写入 Kindle 的 `kindleboard/server.txt`，同时更新离线提示图。

## 五、个性化配置
- **界面可视化配置**：运行 `python board/config_ui.py`（或打包后的 `KindleBoardConfig.exe`）。
- **自定义语录**：直接编辑 `board/note.txt` 保存即可，1 分钟内自动刷新。
- **自定义数据**：可将 `schedule.ics`（课表/日程）、`photo.png`、`usage.json` 放入 `board/` 目录，程序会优先读取同目录文件。
- **24 小时常亮（禁用自动息屏）**：可在 `Kindle Flasher` 维护区点击 **24h 亮屏脚本**，在书库生成 `KeepAwake.sh`（禁用息屏）与 `RestoreSleep.sh`（恢复自动息屏），拔线后在书库点击即可切换（建议插电使用）。
- **开机自启**：按 `Win + R` 输入 `shell:startup`，将 `board/start-board.bat` 的快捷方式放入启动文件夹即可。
