# =====================================================================
#  Kindle Board 地址同步
#  作用：找到插着的 Kindle，把电脑现在的局域网地址写进
#        Kindle 的 kindleboard\server.txt，看板就能重新连上。
#  其他：顺手确认看板在跑；顺手把新的「连不上看板」说明图换成最新的。
#  用法：双击同目录的「地址同步.bat」，或者右键用 PowerShell 跑本文件。
# =====================================================================

$ErrorActionPreference = 'Stop'
chcp 65001 > $null
$OutputEncoding = [System.Text.Encoding]::UTF8
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

function Say($text, $color = 'Gray') {
    Write-Host $text -ForegroundColor $color
}
function Ok($text)   { Write-Host "  [OK] $text"     -ForegroundColor Green }
function Warn($text) { Write-Host "  [!]  $text"     -ForegroundColor Yellow }
function Bad($text)  { Write-Host "  [X]  $text"     -ForegroundColor Red }

Say ""
Say "==============================================" 'White'
Say "  Kindle 看板 · 地址同步" 'White'
Say "==============================================" 'White'
Say ""

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

# ---------------------------------------------------------------- 1. 找 Kindle
Say "1) 找 Kindle ..." 'White'
$kindle = $null
$kindleRoot = $null
$letters = @()
foreach ($d in [System.IO.DriveInfo]::GetDrives()) {
    if (-not $d.IsReady) { continue }
    if ($d.DriveType -ne 'Removable' -and $d.DriveType -ne 'Fixed') { continue }
    if ($d.Name.StartsWith('C:')) { continue }
    $letters += $d.Name.Substring(0, 2)
    foreach ($probe in @('kindleboard', 'koreader', 'documents', 'system')) {
        $p = Join-Path $d.Name $probe
        if (Test-Path -LiteralPath $p) {
            $kindleRoot = $d.Name
            break
        }
    }
    if ($kindleRoot) { break }
}

if ($kindleRoot) {
    $kindle = $kindleRoot
    Ok ("找到 Kindle：" + $kindle)
    $verFile = Join-Path $kindle 'system\version.txt'
    if (Test-Path -LiteralPath $verFile) {
        $ver = (Select-String -LiteralPath $verFile -Pattern 'Version' -SimpleMatch | Select-Object -First 1).Line
        if ($ver) { Say ("     固件：" + $ver.Trim()) }
    }
} else {
    Bad "没找到 Kindle 盘。"
    if ($letters.Count -gt 0) { Say ("     看到这些盘：" + ($letters -join ' ')) }

    # Kindle 插着，但没出盘符：多半停在 KOReader/看板界面，没进入"传文件"模式
    $usbKindle = $null
    try {
        $usbKindle = Get-Disk -ErrorAction SilentlyContinue |
                     Where-Object { $_.BusType -eq 'USB' -and $_.FriendlyName -match 'Kindle' } |
                     Select-Object -First 1
    } catch {}
    if ($usbKindle) {
        Warn "Kindle 是插着的（电脑认到「Kindle Internal Storage」），但没出盘符。"
        Say "     说明它还停在看书/看板界面，没进「传文件」模式。这样弄："
        Say "       1. 在 Kindle 上按返回键 / 点左上角，退出 Kindle Board 或 KOReader，回到书库"
        Say "       2. 拔下数据线，等两秒，再插回去"
        Say "       3. 屏幕上出现「USB 大容量存储」之类的提示后，重新双击本程序"
    } else {
        Say "     处理办法：解锁 Kindle 屏幕 -> 换一根能传数据的线 -> 换个 USB 口再插一次，"
        Say "     等「此电脑」里出现 Kindle 盘以后，重新双击本程序（下面照样会先把电脑地址查出来）。"
    }
}

# ---------------------------------------------------------------- 2. 查地址
Say ""
Say "2) 查电脑现在的局域网地址 ..." 'White'

$virtualPat = 'VMware|VirtualBox|vEthernet|Hyper-V|Loopback|Tailscale|ZeroTier|WSL|Npcap|TAP|Bluetooth|蓝牙|NPF'
$wirelessPat = 'WLAN|Wi-Fi|WiFi|无线|Wireless'

$routes = @()
try {
    $routes = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |
              Where-Object { $_.NextHop -ne '0.0.0.0' }
} catch {}

$cands = @()
try {
    $addrs = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
             Where-Object {
                 $_.IPAddress -notlike '127.*' -and
                 $_.IPAddress -notlike '169.254.*' -and
                 $_.PrefixOrigin -ne 'WellKnown'
             }
} catch { $addrs = @() }

foreach ($a in $addrs) {
    $adapter = $null
    try { $adapter = Get-NetAdapter -InterfaceIndex $a.InterfaceIndex -ErrorAction SilentlyContinue } catch {}
    $alias = if ($adapter) { $adapter.InterfaceDescription + ' ' + $adapter.InterfaceAlias } else { '' }
    if ($alias -match $virtualPat) { continue }
    if ($adapter -and $adapter.Status -ne 'Up') { continue }

    $hasGw = $false
    foreach ($r in $routes) { if ($r.InterfaceIndex -eq $a.InterfaceIndex) { $hasGw = $true; break } }
    $isWifi = $alias -match $wirelessPat

    $score = 0
    if ($hasGw)        { $score += 100 }   # 有默认网关的最像"真"上网的那张
    if (-not $isWifi)  { $score += 40 }    # 有线更稳，优先
    if ($adapter)      { $score += 10 }

    $cands += [pscustomobject]@{
        IP    = $a.IPAddress
        Alias = if ($adapter) { $adapter.InterfaceAlias } else { '未知网卡' }
        Gw    = $hasGw
        Score = $score
    }
}

if ($cands.Count -eq 0) {
    Bad "没查到可用的局域网地址（网线/WiFi 都没连？）"
    Say "     插好网线或连上 WiFi 再来一次。"
    Say ""
    exit 1
}

$sorted = $cands | Sort-Object -Property Score -Descending
$best = $sorted[0]
Say ("     候选地址：" ) 
foreach ($c in $sorted) {
    $mark = if ($c -eq $best) { '  <- 用这个' } else { '' }
    $gw   = if ($c.Gw) { '有网关' } else { '无网关' }
    Say ("       " + $c.IP.PadRight(16) + $c.Alias.PadRight(22) + $gw + $mark)
}
Say ""
Say ("     选中的地址：" + $best.IP) 'White'

# Kindle 的 server.txt 只需要地址，不带端口以外的路径
$url = "http://" + $best.IP + ":8088"

# ---------------------------------------------------------------- 3. 写进 Kindle
Say ""
Say "3) 把地址写进 Kindle ..." 'White'

if (-not $kindle) {
    Warn "Kindle 没插着，这一步跳过。"
    Say ("     现在这个地址是：" + $url)
    Say "     等 Kindle 插上以后，再双击一次本程序就行。"
} else {
    $kbDir  = Join-Path $kindle 'kindleboard'
    $srvTxt = Join-Path $kbDir 'server.txt'
    try {
        if (-not (Test-Path -LiteralPath $kbDir)) { New-Item -ItemType Directory -Path $kbDir | Out-Null }
        [System.IO.File]::WriteAllText($srvTxt, $url + "`n", (New-Object System.Text.UTF8Encoding($false)))
        Ok ("写入 " + $srvTxt)
        Say ("     内容：" + $url)
    } catch {
        Bad ("写不进去：" + $_.Exception.Message)
        Say "     可能 Kindle 被别的程序占着（资源管理器预览、网盘同步），关掉再试。"
    }

    # 先用电脑现在的 IP 重画说明图（有 py -3 + Pillow 才做，画不出就用现成那张）
    $renderer = Join-Path $scriptDir 'render_poster.py'
    $posterPath = Join-Path $scriptDir 'jailbreak\board.koplugin\offline.png'
    if ((Test-Path -LiteralPath $renderer) -and (Test-Path -LiteralPath $posterPath)) {
        try {
            $pilOk = (& py -3 -c "import PIL; print('ok')" 2>$null) -join ''
            if ($pilOk -match 'ok') {
                Push-Location $scriptDir
                $null = & py -3 $renderer $best.IP $posterPath
                Pop-Location
                Ok ("说明图已按当前地址重画：" + $url)
            }
        } catch {
            Warn ("说明图没重画成，用现成那张：" + $_.Exception.Message)
        }
    }
    # 顺手把「连不上看板」说明图换成最新的（带地址同步提示的那张）
    $newPoster = Join-Path $scriptDir 'jailbreak\board.koplugin\offline.png'
    $dstPoster = Join-Path $kindle 'koreader\plugins\board.koplugin\offline.png'
    if ((Test-Path -LiteralPath $newPoster) -and (Test-Path -LiteralPath $dstPoster)) {
        try {
            Copy-Item -LiteralPath $newPoster -Destination $dstPoster -Force
            Ok "更新了 Kindle 上的「连不上看板」说明图"
        } catch {
            Warn ("说明图没换成：" + $_.Exception.Message)
        }
    }

    # 插件里的默认地址也更新一下（server.txt 丢了的时候兜底）
    $luaOnKindle = Join-Path $kindle 'koreader\plugins\board.koplugin\boardwidget.lua'
    if (Test-Path -LiteralPath $luaOnKindle) {
        try {
            $lua = [System.IO.File]::ReadAllText($luaOnKindle)
            $lua2 = [regex]::Replace($lua, 'local DEFAULT_SERVER = "http://[^"]+"', ('local DEFAULT_SERVER = "' + $url + '"'))
            if ($lua2 -ne $lua) {
                [System.IO.File]::WriteAllText($luaOnKindle, $lua2, (New-Object System.Text.UTF8Encoding($false)))
                Ok "插件里的默认地址也一起更新了"
            }
        } catch {
            Warn ("默认地址没换成：" + $_.Exception.Message)
        }
    }
}

# ---------------------------------------------------------------- 4. 看板在跑吗
Say ""
Say "4) 看板程序在跑吗 ..." 'White'
$running = $false
try {
    $conn = Get-NetTCPConnection -LocalPort 8088 -State Listen -ErrorAction SilentlyContinue
    if ($conn) { $running = $true }
} catch {}

if ($running) {
    Ok "8088 正在监听，看板已经在跑了"
    try {
        $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8088/board' -UseBasicParsing -TimeoutSec 5
        Ok ("本机预览正常（HTTP " + [int]$r.StatusCode + "）")
    } catch {
        Warn ("端口在监听，但本机预览取不到：" + $_.Exception.Message)
    }
} else {
    Warn "8088 没在监听，看板没跑"
    $vbs = Join-Path $scriptDir '看板\start-board.vbs'
    if (-not (Test-Path -LiteralPath $vbs)) { $vbs = Join-Path $scriptDir 'start-board.vbs' }
    if (Test-Path -LiteralPath $vbs) {
        Say "     现在帮你启动它 ..."
        Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + $vbs + '"') -WindowStyle Hidden
        Start-Sleep -Seconds 4
        $conn2 = Get-NetTCPConnection -LocalPort 8088 -State Listen -ErrorAction SilentlyContinue
        if ($conn2) { Ok "看板已启动" } else { Warn "还没起来，双击「看板\启动看板.bat」看看它报什么错" }
    } else {
        Say "     没找到 start-board.vbs，手动双击「看板\启动看板.bat」。"
    }
}

# ---------------------------------------------------------------- 5. 收尾
Say ""
Say "----------------------------------------------" 'DarkGray'
if ($kindle) {
    Say "搞定。先在右下角「安全弹出」Kindle，再拔线，然后 Kindle 上点一次 Kindle Board。" 'White'
} else {
    Say "地址查好了，等 Kindle 插上再双击一次本程序。" 'White'
}
Say ("电脑地址： " + $url) 'White'
Say "如果还连不上：确认 Kindle 连的是同一个 WiFi（宿舍路由），电脑别睡眠。" 'Gray'
Say "校园网/要网页认证的网络通常互相访问不了，最稳是电脑开热点给 Kindle 连。" 'Gray'
Say ""
Read-Host "按回车关闭"
