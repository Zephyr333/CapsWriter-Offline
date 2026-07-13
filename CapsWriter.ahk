#Requires AutoHotkey v2.0
;@Ahk2Exe-SetName CapsWriter Offline Launcher
;@Ahk2Exe-SetDescription CapsWriter Offline 本地启动与更新管理器
;@Ahk2Exe-SetVersion 2.6.0.0
;@Ahk2Exe-SetProductVersion 2.6.0.0
;@Ahk2Exe-SetCompanyName CapsWriter Offline
;@Ahk2Exe-SetCopyright HaujetZhao and local contributors
#SingleInstance Force
Persistent()
DetectHiddenWindows(true)

EnsureAdmin()

SplitPath(A_ScriptFullPath, , , , &scriptName)

global serverExe := A_ScriptDir "\start_server.exe"
global clientExe := A_ScriptDir "\start_client.exe"
global serverName := "start_server.exe"
global clientName := "start_client.exe"
global serverHost := "127.0.0.1"
global serverPort := 0
global serverPid := 0
global clientPid := 0

global serverHidden := true
global clientHidden := true
global startupHideCount := 0
global serverReadyNotified := false
global serverRetryCount := 0
global maxServerRetry := 1
global serverStartupTick := 0
global clientRetryCount := 0
global maxClientRetry := 2
global clientStartupTick := 0
global serverStartupTimeout := 120000
global clientStartupTimeout := 30000
global menuOnly := HasCommandLineArg("--menu-only")
global serverLogCursor := 0
global clientLogCursor := 0
global systemMenu := ""
global windowMenuRef := ""
global textMenuRef := ""
global fileMenuRef := ""
global modeMenu := ""
global modeStatePath := A_ScriptDir "\mode.ini"
global currentMode := "compatibility"

global configServerPath := A_ScriptDir "\config_server.py"
global configClientPath := A_ScriptDir "\config_client.py"
global hotFilePath := A_ScriptDir "\hot.txt"

OnMessage(0x404, TrayIcon_Click)
BuildTrayMenu()
if menuOnly
  SetTimer(ShowTrayMenu, -600)
InitializeModeState()
RefreshShortcutChecks()

if IsValidPath()
{
  TraySetIcon(A_ScriptDir "\CapsWriter.ico")
  if !menuOnly
    RunBoth()
}
else
{
  TraySetIcon(A_ScriptDir "\CapsWriter (inverse).ico")
}

EnsureAdmin()
{
  ; 自动化诊断可显式跳过提权；普通双击仍保持原有的管理员权限申请。
  for arg in A_Args
  {
    if (arg = "--no-admin")
      return
  }

  if A_IsAdmin
    return

  launched := false
  try
  {
    if A_IsCompiled
    {
      Run('*RunAs "' A_ScriptFullPath '"')
    }
    else
    {
      Run('*RunAs "' A_AhkPath '" "' A_ScriptFullPath '"')
    }
    launched := true
  }
  catch
  {
    MsgBox("未授予管理员权限，启动器将以普通权限继续运行。`n普通程序中语音输入仍可使用。", "权限提示", "Icon!")
  }
  if launched
    ExitApp()
}

BuildTrayMenu()
{
  global systemMenu, windowMenuRef, textMenuRef, fileMenuRef, modeMenu

  Tray := A_TrayMenu
  Tray.Delete()

  windowMenu := Menu()
  textMenu := Menu()
  fileMenu := Menu()
  updateMenu := Menu()
  systemMenu := Menu()
  modeMenu := Menu()

  windowMenuRef := windowMenu
  textMenuRef := textMenu
  fileMenuRef := fileMenu

  Tray.Add("▶ 启动软件", (*) => RunBoth())
  Tray.Add("■ 关闭软件", (*) => CloseBoth())
  Tray.Add("🔄 重启软件", (*) => RestartBoth())
  Tray.Add()

  windowMenu.Add("👁 显示/隐藏 Server 黑窗", (*) => ToggleServerWindow())
  windowMenu.Add("👁 显示/隐藏 Client 黑窗", (*) => ToggleClientWindow())
  windowMenu.Add("🙈 隐藏两个黑窗", (*) => HideAllWindows())
  windowMenu.Add("👀 显示两个黑窗", (*) => ShowAllWindows())
  Tray.Add("🪟 窗口控制", windowMenu)

  textMenu.Add("📋 复制最近识别结果", (*) => CopyLastResult())
  textMenu.Add("📝 编辑上下文", (*) => EditContext())
  textMenu.Add("✨ 添加热词", (*) => AddHotword())
  textMenu.Add("🛠 添加热词纠错", (*) => AddRectify())
  textMenu.Add("🧹 清除记忆", (*) => ClearMemoryByRestart())
  textMenu.Add("🔄 重启音频", (*) => RestartAudioByRestartClient())
  Tray.Add("🧠 文本工具", textMenu)

  modeMenu.Add("🛡 兼容模式", (*) => SwitchMode("compatibility"))
  modeMenu.Add("⚡ 高性能模式", (*) => SwitchMode("high_performance"))
  Tray.Add("🚀 模式切换", modeMenu)

  fileMenu.Add("📂 打开程序目录", (*) => Run(A_ScriptDir))
  fileMenu.Add("📂 打开日志目录", (*) => OpenLogDir())
  fileMenu.Add("📝 编辑服务端配置", (*) => EditFile("config_server.py"))
  fileMenu.Add("📝 编辑客户端配置", (*) => EditFile("config_client.py"))
  fileMenu.Add("📝 编辑热词文件", (*) => EditFile("hot.txt"))
  fileMenu.Add("📝 编辑规则文件", (*) => EditFile("hot-rule.txt"))
  Tray.Add("📁 文件与配置", fileMenu)

  updateMenu.Add("🔎 仅检查稳定版更新", (*) => RunUpdater("check"))
  updateMenu.Add("🆙 更新主程序（保留模型）", (*) => RunUpdater("runtime"))
  updateMenu.Add("📦 更新主程序和官方模型", (*) => RunUpdater("models"))
  Tray.Add("🆙 软件更新", updateMenu)

  systemMenu.Add("开机启动", Startup)
  systemMenu.Add("桌面快捷方式", ShortCut)
  systemMenu.Add("修复局域网防火墙权限", (*) => RunFirewallRepair())
  systemMenu.Add("暂停脚本", Stop)
  Tray.Add("⚙ 系统选项", systemMenu)

  Tray.Add()

  Tray.Add("❌ 退出并关闭软件", (*) => ExitAll())
  Tray.Add("❌ 仅退出管理器", (*) => ExitApp())
}

InitializeModeState()
{
  global modeStatePath, currentMode

  mode := ""
  if FileExist(modeStatePath)
  {
    try mode := IniRead(modeStatePath, "Mode", "Current", "")
  }

  if (mode != "compatibility" && mode != "high_performance")
  {
    mode := "compatibility"
    try IniWrite(mode, modeStatePath, "Mode", "Current")
  }

  currentMode := mode
  ApplyModeConfig(mode)
  RefreshModeMenuChecks()
}

RefreshModeMenuChecks()
{
  global modeMenu, currentMode
  if !IsObject(modeMenu)
    return

  modeMenu.Uncheck("🛡 兼容模式")
  modeMenu.Uncheck("⚡ 高性能模式")

  if (currentMode = "high_performance")
    modeMenu.Check("⚡ 高性能模式")
  else
    modeMenu.Check("🛡 兼容模式")
}

SwitchMode(mode)
{
  global currentMode, modeStatePath

  if (mode != "compatibility" && mode != "high_performance")
    return

  if (mode = currentMode)
  {
    RefreshModeMenuChecks()
    return
  }

  ok := ApplyModeConfig(mode)
  if !ok
  {
    MsgBox("切换模式失败，请检查 config_server.py 是否可写。", "错误", "Iconx")
    RefreshModeMenuChecks()
    return
  }

  currentMode := mode
  try IniWrite(mode, modeStatePath, "Mode", "Current")
  RefreshModeMenuChecks()

  if CheckIfRunning()
  {
    CloseBoth()
    Sleep(600)
    RunBoth()
  }
  else
  {
    RunBoth()
  }
}

ApplyModeConfig(mode)
{
  global configServerPath

  cfgText := SafeReadText(configServerPath)
  if (cfgText = "")
    return false

  gpuValue := (mode = "high_performance") ? "True" : "False"
  updated := UpdateClassBool(cfgText, "Qwen3ASRGGUFArgs", "llm_use_gpu", gpuValue, &qwenCount)
  updated := UpdateClassBool(updated, "FunASRNanoGGUFArgs", "llm_use_gpu", gpuValue, &funCount)
  if (qwenCount = 0 || funCount = 0)
    return false

  if !AtomicWriteText(configServerPath, updated)
    return false

  return true
}

HasCommandLineArg(expected)
{
  for arg in A_Args
  {
    if (arg = expected)
      return true
  }
  return false
}

ShowTrayMenu()
{
  A_TrayMenu.Show()
}

UpdateClassBool(text, className, key, value, &count)
{
  pattern := "ms)(class\s+" className "\s*:.*?^\s*" key "\s*=\s*)(True|False)"
  return RegExReplace(text, pattern, "$1" value, &count, 1)
}

LoadConnectionConfig()
{
  global configServerPath, configClientPath, serverHost, serverPort

  serverValue := ReadClassStringValue(configServerPath, "ServerConfig", "port")
  clientValue := ReadClassStringValue(configClientPath, "ClientConfig", "port")
  hostValue := ReadClassStringValue(configClientPath, "ClientConfig", "addr")

  if !RegExMatch(serverValue, "^\d{1,5}$")
  {
    MsgBox("无法从 config_server.py 读取 ServerConfig.port。", "配置错误", "Iconx")
    return false
  }

  port := serverValue + 0
  if (port < 1 || port > 65535)
  {
    MsgBox("config_server.py 中的端口超出有效范围。", "配置错误", "Iconx")
    return false
  }

  if (clientValue != serverValue)
  {
    if !UpdateConfigPort(configClientPath, "ClientConfig", port)
    {
      MsgBox("Server 与 Client 端口不一致，且无法自动修复 config_client.py。", "配置错误", "Iconx")
      return false
    }
  }

  serverPort := port
  serverHost := (hostValue != "") ? hostValue : "127.0.0.1"
  return true
}

EnsurePortUsable()
{
  global serverPort

  ; 已由本项目服务端占用时，说明可能是重复点击启动，直接复用。
  if ManagedProcessRunning("server")
    return true

  if TestTcpPortBindable(serverPort, &bindError)
    return true

  oldPort := serverPort
  Loop 83
  {
    candidate := 6016 + A_Index
    if (candidate = oldPort)
      continue

    if TestTcpPortBindable(candidate, &candidateError)
    {
      if !SetConfigPorts(candidate)
      {
        MsgBox("发现可用端口 " candidate "，但配置文件写入失败。", "端口修复失败", "Iconx")
        return false
      }
      serverPort := candidate
      MsgBox("端口 " oldPort " 当前不可用（Winsock 错误 " bindError "）。`n已自动切换 Server 与 Client 到 " candidate "。", "端口已自动修复", "Iconi")
      return true
    }
  }

  MsgBox("端口 " oldPort " 不可用，并且 6017–6099 内没有找到可用端口。", "启动失败", "Iconx")
  return false
}

SetConfigPorts(port)
{
  global configServerPath, configClientPath
  oldServer := ReadClassStringValue(configServerPath, "ServerConfig", "port")

  if !UpdateConfigPort(configServerPath, "ServerConfig", port)
    return false

  if !UpdateConfigPort(configClientPath, "ClientConfig", port)
  {
    if (oldServer != "")
      UpdateConfigPort(configServerPath, "ServerConfig", oldServer)
    return false
  }
  return true
}

ReadClassStringValue(filePath, className, key)
{
  text := SafeReadText(filePath)
  if (text = "")
    return ""

  pattern := "ms)class\s+" className "\s*:.*?^\s*" key "\s*=\s*'([^']+)'"
  if RegExMatch(text, pattern, &m)
    return m[1]
  return ""
}

UpdateConfigPort(filePath, className, port)
{
  text := SafeReadText(filePath)
  if (text = "")
    return false

  pattern := "ms)(class\s+" className "\s*:.*?^\s*port\s*=\s*)'[^']+'"
  replacement := "$1'" port "'"
  updated := RegExReplace(text, pattern, replacement, &count, 1)
  return (count = 1) && AtomicWriteText(filePath, updated)
}

TestTcpPortBindable(port, &errorCode)
{
  errorCode := 0
  wsaData := Buffer(408, 0)
  if DllCall("Ws2_32\WSAStartup", "UShort", 0x0202, "Ptr", wsaData.Ptr, "Int") != 0
  {
    errorCode := -1
    return false
  }

  sock := DllCall("Ws2_32\socket", "Int", 2, "Int", 1, "Int", 6, "Ptr")
  if (sock = -1)
  {
    errorCode := DllCall("Ws2_32\WSAGetLastError", "Int")
    DllCall("Ws2_32\WSACleanup")
    return false
  }

  sockaddr := Buffer(16, 0)
  NumPut("UShort", 2, sockaddr, 0)
  NumPut("UShort", DllCall("Ws2_32\htons", "UShort", port, "UShort"), sockaddr, 2)
  NumPut("UInt", 0, sockaddr, 4)

  result := DllCall("Ws2_32\bind", "Ptr", sock, "Ptr", sockaddr.Ptr, "Int", 16, "Int")
  if (result != 0)
    errorCode := DllCall("Ws2_32\WSAGetLastError", "Int")

  DllCall("Ws2_32\closesocket", "Ptr", sock)
  DllCall("Ws2_32\WSACleanup")
  return result = 0
}

IsTcpPortOpen(host, port)
{
  wsaData := Buffer(408, 0)
  if DllCall("Ws2_32\WSAStartup", "UShort", 0x0202, "Ptr", wsaData.Ptr, "Int") != 0
    return false

  sock := DllCall("Ws2_32\socket", "Int", 2, "Int", 1, "Int", 6, "Ptr")
  if (sock = -1)
  {
    DllCall("Ws2_32\WSACleanup")
    return false
  }

  addr := DllCall("Ws2_32\inet_addr", "AStr", host, "UInt")
  sockaddr := Buffer(16, 0)
  NumPut("UShort", 2, sockaddr, 0)
  NumPut("UShort", DllCall("Ws2_32\htons", "UShort", port, "UShort"), sockaddr, 2)
  NumPut("UInt", addr, sockaddr, 4)

  result := DllCall("Ws2_32\connect", "Ptr", sock, "Ptr", sockaddr.Ptr, "Int", 16, "Int")
  DllCall("Ws2_32\closesocket", "Ptr", sock)
  DllCall("Ws2_32\WSACleanup")
  return result = 0
}

EnsureSharedLlamaBinaries()
{
  centralBin := A_ScriptDir "\core\server\engines\llama\bin"
  if !FileExist(centralBin "\llama.dll")
  {
    MsgBox("缺少 llama.cpp 运行库：`n" centralBin "`n`n请运行一键更新程序修复运行时。", "运行库缺失", "Iconx")
    return false
  }

  sharedLinks := [
    A_ScriptDir "\core\server\engines\qwen_asr_gguf\inference\bin",
    A_ScriptDir "\core\server\engines\fun_asr_gguf\inference\bin",
    A_ScriptDir "\core\server\engines\force_aligner_gguf\inference\bin"
  ]

  for linkPath in sharedLinks
  {
    if FileExist(linkPath "\llama.dll")
      continue

    if DirExist(linkPath)
    {
      MsgBox("GGUF 运行库目录存在但不完整：`n" linkPath "`n`n请将该目录移走后重新启动，或运行一键更新程序。", "运行库异常", "Iconx")
      return false
    }

    cmd := A_ComSpec ' /d /c mklink /J "' linkPath '" "' centralBin '" >nul 2>&1'
    try exitCode := RunWait(cmd, A_ScriptDir, "Hide")
    catch
      exitCode := -1

    if (exitCode != 0 || !FileExist(linkPath "\llama.dll"))
    {
      MsgBox("无法创建 GGUF 共享运行库链接：`n" linkPath "`n`n错误码：" exitCode, "运行库修复失败", "Iconx")
      return false
    }
  }
  return true
}

RefreshShortcutChecks()
{
  global scriptName, systemMenu
  if !IsObject(systemMenu)
    return

  if FileExist(A_Startup "\\" scriptName ".lnk")
    systemMenu.Check("开机启动")
  if FileExist(A_Desktop "\\" scriptName ".lnk")
    systemMenu.Check("桌面快捷方式")
}

RunBoth()
{
  global serverName, clientName, startupHideCount
  global serverReadyNotified, serverRetryCount, serverStartupTick
  global clientRetryCount, clientStartupTick

  if !IsValidPath()
  {
    MsgBox("找不到 start_client.exe 或 start_server.exe。", "路径错误", "Icon!")
    return
  }

  if !EnsureSharedLlamaBinaries()
    return

  if !LoadConnectionConfig() || !EnsurePortUsable()
    return

  TraySetIcon(A_ScriptDir "\CapsWriter.ico")
  serverReadyNotified := false
  serverRetryCount := 0
  serverStartupTick := A_TickCount
  clientRetryCount := 0
  clientStartupTick := 0

  if !ManagedProcessRunning("server")
  {
    if !StartServer()
    {
      MsgBox("无法启动 Server，请检查 start_server.exe 是否被安全软件拦截。", "启动失败", "Iconx")
      return
    }
  }

  startupHideCount := 0
  SetTimer(HideStartupWindows, 300)
  SetTimer(EnsureServerReadyAndStartClient, 800)
}

StartServer()
{
  global serverExe, serverPid, serverStartupTick, serverLogCursor
  serverLogCursor := CaptureLogCursor("server")
  try Run('"' serverExe '"', A_ScriptDir, "Hide", &serverPid)
  catch
  {
    serverPid := 0
    return false
  }
  serverStartupTick := A_TickCount
  return true
}

StartClient()
{
  global clientExe, clientPid, clientStartupTick, clientLogCursor
  clientLogCursor := CaptureLogCursor("client")
  try Run('"' clientExe '"', A_ScriptDir, "Hide", &clientPid)
  catch
  {
    clientPid := 0
    return false
  }
  clientStartupTick := A_TickCount
  return true
}

EnsureServerReadyAndStartClient()
{
  global serverRetryCount, maxServerRetry, serverStartupTick, serverReadyNotified
  global clientRetryCount, maxClientRetry, clientStartupTick
  global serverStartupTimeout, clientStartupTimeout

  if !ManagedProcessRunning("server")
  {
    serverRetryCount += 1
    if (serverRetryCount > maxServerRetry)
    {
      SetTimer(EnsureServerReadyAndStartClient, 0)
      MsgBox(BuildStartupError("Server 连续启动失败，无法开始语音识别。", "server"), "启动失败", "Iconx")
      return
    }
    StartServer()
    return
  }

  status := GetServerStartupStatus()

  if (status = "failed")
  {
    ForceKillProcess("server")
    serverRetryCount += 1
    if (serverRetryCount > maxServerRetry)
    {
      SetTimer(EnsureServerReadyAndStartClient, 0)
      MsgBox(BuildStartupError("Server 启动失败且重试超限。", "server"), "启动失败", "Iconx")
      return
    }
    StartServer()
    return
  }

  if (status != "ready")
  {
    if (A_TickCount - serverStartupTick > serverStartupTimeout)
    {
      ForceKillProcess("server")
      serverRetryCount += 1
      if (serverRetryCount > maxServerRetry)
      {
        SetTimer(EnsureServerReadyAndStartClient, 0)
        MsgBox(BuildStartupError("Server 启动超时且重试失败，无法开始语音识别。", "server"), "启动失败", "Iconx")
        return
      }
      StartServer()
    }
    return
  }

  if !ManagedProcessRunning("client")
  {
    if !StartClient()
    {
      clientRetryCount += 1
      if (clientRetryCount > maxClientRetry)
      {
        SetTimer(EnsureServerReadyAndStartClient, 0)
        MsgBox(BuildStartupError("Server 已就绪，但 Client 连续启动失败。", "client"), "启动失败", "Iconx")
      }
      return
    }
    return
  }

  cstatus := GetClientStartupStatus()
  if (cstatus = "failed")
  {
    ForceKillProcess("client")
    clientRetryCount += 1
    if (clientRetryCount > maxClientRetry)
    {
      SetTimer(EnsureServerReadyAndStartClient, 0)
      MsgBox(BuildStartupError("Client 启动失败且重试超限。", "client"), "启动失败", "Iconx")
      return
    }
    StartClient()
    return
  }

  if (cstatus != "ready")
  {
    if (clientStartupTick > 0 && A_TickCount - clientStartupTick > clientStartupTimeout)
    {
      ForceKillProcess("client")
      clientRetryCount += 1
      if (clientRetryCount > maxClientRetry)
      {
        SetTimer(EnsureServerReadyAndStartClient, 0)
        MsgBox(BuildStartupError("Client 启动超时且重试失败。", "client"), "启动失败", "Iconx")
        return
      }
      StartClient()
    }
    return
  }

  SetTimer(EnsureServerReadyAndStartClient, 0)

  if !serverReadyNotified
  {
    serverReadyNotified := true
    NotifyServiceStarted()
  }
}

IsServerReady()
{
  return GetServerStartupStatus() = "ready"
}

GetServerStartupStatus()
{
  global serverHost, serverPort, serverLogCursor

  segment := GetRecentLogSegment("server", serverLogCursor)
  if (segment != "" && (InStr(segment, "识别子进程意外退出") || InStr(segment, "ExitCode:") || InStr(segment, "模型加载失败") || InStr(segment, "Loader 加载失败") || InStr(segment, "端口冲突：") || InStr(segment, "Traceback (most recent call last)") || InStr(segment, "OSError 错误") || InStr(segment, "访问冲突") || InStr(segment, "access violation")))
    return "failed"

  ; 新版服务端在模型加载完成后才绑定端口，因此端口连通才是真正就绪。
  if (serverPort > 0 && IsTcpPortOpen(serverHost, serverPort))
    return "ready"

  return "pending"
}

GetClientStartupStatus()
{
  global clientLogCursor
  segment := GetRecentLogSegment("client", clientLogCursor)
  if (segment = "")
    return "pending"

  ; 对语音转文字而言，以 websocket 连接成功作为真正可用信号
  if InStr(segment, "WebSocket 建立成功") || InStr(segment, "WebSocket 连接成功")
    return "ready"

  ; 暂时的连接拒绝由新版客户端自动重试，不应判定为永久失败。
  if InStr(segment, "Traceback (most recent call last)") || InStr(segment, "运行时错误") || InStr(segment, "音频设备初始化失败") || InStr(segment, "快捷键初始化失败")
    return "failed"

  return "pending"
}

HideStartupWindows()
{
  global startupHideCount, serverName, clientName, serverHidden, clientHidden
  startupHideCount += 1

  HideExeWindows(serverName)
  HideExeWindows(clientName)
  serverHidden := true
  clientHidden := true

  if (startupHideCount >= 20)
    SetTimer(HideStartupWindows, 0)
}

CloseBoth()
{
  global serverReadyNotified, serverPid, clientPid
  global clientRetryCount

  SetTimer(EnsureServerReadyAndStartClient, 0)
  SetTimer(HideStartupWindows, 0)

  GracefulClose("client")
  GracefulClose("server")

  if !WaitForBothProcessesExit(5000)
  {
    ForceKillProcess("client")
    ForceKillProcess("server")
  }
  serverReadyNotified := false
  clientRetryCount := 0
  serverPid := 0
  clientPid := 0

  TraySetIcon(A_ScriptDir "\CapsWriter (inverse).ico")
  if WaitForBothProcessesExit(2000)
    NotifyServiceClosed()
}

RestartBoth()
{
  CloseBothSilent()
  Sleep(900)
  RunBoth()
}

CloseBothSilent()
{
  global serverReadyNotified, serverPid, clientPid
  global clientRetryCount

  SetTimer(EnsureServerReadyAndStartClient, 0)
  SetTimer(HideStartupWindows, 0)

  GracefulClose("client")
  GracefulClose("server")

  if !WaitForBothProcessesExit(5000)
  {
    ForceKillProcess("client")
    ForceKillProcess("server")
  }
  serverReadyNotified := false
  clientRetryCount := 0
  serverPid := 0
  clientPid := 0

  TraySetIcon(A_ScriptDir "\CapsWriter (inverse).ico")
}

RestartClientOnly()
{
  global startupHideCount, clientRetryCount, clientStartupTick, clientPid
  GracefulClose("client")
  if !WaitForManagedProcessExit("client", 3000)
    ForceKillProcess("client")
  clientPid := 0
  Sleep(300)
  StartClient()
  clientRetryCount := 0
  clientStartupTick := A_TickCount

  startupHideCount := 0
  SetTimer(HideStartupWindows, 300)
}

GracefulClose(kind)
{
  pid := ResolveManagedPid(kind)
  if !pid
    return

  wins := WinGetList("ahk_pid " pid)
  for hwnd in wins
  {
    try PostMessage(0x0010, 0, 0, , "ahk_id " hwnd)
  }
}

ForceKillProcess(kind)
{
  pid := ResolveManagedPid(kind)
  if !pid
    return

  cmd := A_ComSpec ' /c taskkill /pid ' pid ' /f /t >nul 2>&1'
  try RunWait(cmd, , "Hide")
}

ResolveManagedPid(kind)
{
  global serverPid, clientPid, serverName, clientName, serverExe, clientExe

  trackedPid := (kind = "server") ? serverPid : clientPid
  exeName := (kind = "server") ? serverName : clientName
  expectedPath := (kind = "server") ? serverExe : clientExe

  if (trackedPid && ProcessExist(trackedPid))
    return trackedPid

  pid := ProcessExist(exeName)
  if !pid
    return 0

  try
  {
    actualPath := ProcessGetPath(pid)
    if (StrLower(actualPath) = StrLower(expectedPath))
    {
      if (kind = "server")
        serverPid := pid
      else
        clientPid := pid
      return pid
    }
  }
  return 0
}

ManagedProcessRunning(kind)
{
  return ResolveManagedPid(kind) != 0
}

WaitForManagedProcessExit(kind, timeoutMs)
{
  startTick := A_TickCount
  while (A_TickCount - startTick < timeoutMs)
  {
    if !ManagedProcessRunning(kind)
      return true
    Sleep(80)
  }
  return !ManagedProcessRunning(kind)
}

WaitForBothProcessesExit(timeoutMs := 5000)
{
  startTick := A_TickCount
  while (A_TickCount - startTick < timeoutMs)
  {
    if !ManagedProcessRunning("server") && !ManagedProcessRunning("client")
      return true
    Sleep(80)
  }

  return (!ManagedProcessRunning("server") && !ManagedProcessRunning("client"))
}

ToggleServerWindow()
{
  global serverName, serverHidden
  ToggleExeWindow(serverName, &serverHidden)
}

ToggleClientWindow()
{
  global clientName, clientHidden
  ToggleExeWindow(clientName, &clientHidden)
}

ToggleExeWindow(exeName, &hiddenFlag)
{
  if !ProcessExist(exeName)
    return

  wins := WinGetList("ahk_exe " exeName)
  if (wins.Length = 0)
    return

  hasVisible := false
  for hwnd in wins
  {
    if DllCall("IsWindowVisible", "Ptr", hwnd, "Int")
    {
      hasVisible := true
      break
    }
  }

  for hwnd in wins
  {
    if hasVisible
    {
      DllCall("ShowWindow", "Ptr", hwnd, "Int", 0)
      hiddenFlag := true
    }
    else
    {
      DllCall("ShowWindow", "Ptr", hwnd, "Int", 9)
      DllCall("SetForegroundWindow", "Ptr", hwnd)
      hiddenFlag := false
    }
  }
}

HideAllWindows()
{
  global serverName, clientName, serverHidden, clientHidden
  HideExeWindows(serverName)
  HideExeWindows(clientName)
  serverHidden := true
  clientHidden := true
}

ShowAllWindows()
{
  global serverName, clientName, serverHidden, clientHidden
  ShowExeWindows(serverName)
  ShowExeWindows(clientName)
  serverHidden := false
  clientHidden := false
}

HideExeWindows(exeName)
{
  wins := WinGetList("ahk_exe " exeName)
  for hwnd in wins
  {
    DllCall("ShowWindow", "Ptr", hwnd, "Int", 0)
  }
}

ShowExeWindows(exeName)
{
  wins := WinGetList("ahk_exe " exeName)
  for hwnd in wins
  {
    DllCall("ShowWindow", "Ptr", hwnd, "Int", 9)
    DllCall("SetForegroundWindow", "Ptr", hwnd)
  }
}

CopyLastResult()
{
  text := GetLastRecognitionTextFromLog()
  if (text = "")
  {
    MsgBox("未找到最近识别结果（请先说一句话）。", "提示", "Icon!")
    return
  }

  A_Clipboard := text
}

EditContext()
{
  global configClientPath
  current := ReadCurrentContext()
  ib := InputBox("请输入新的上下文（写入 config_client.py 的 context）", "编辑上下文", "w600 h180", current)
  if (ib.Result != "OK")
    return

  value := Trim(ib.Value)
  ok := UpdateConfigStringValue(configClientPath, "context", value)
  if ok
    return
  else
    MsgBox("更新 context 失败，请手动编辑 config_client.py", "错误", "Iconx")
}

AddHotword()
{
  global hotFilePath

  content := ShowMultilineEditor("添加热词", "请输入热词（支持多行，一行一个）", "")
  if !content.Has("ok") || !content["ok"]
    return

  text := Trim(content["text"])
  if (text = "")
    return

  lines := StrSplit(text, "`n", "`r")
  toWrite := ""
  for line in lines
  {
    clean := Trim(line)
    if (clean != "")
      toWrite .= clean "`n"
  }

  if (toWrite = "")
    return

  try
  {
    if FileExist(hotFilePath)
    {
      old := SafeReadText(hotFilePath)
      if (old != "" && SubStr(old, -1) != "`n")
        toWrite := "`n" toWrite
    }
    FileAppend(toWrite, hotFilePath, "UTF-8")
  }
  catch
  {
    MsgBox("写入 hot.txt 失败", "错误", "Iconx")
  }
}

ShowMultilineEditor(title, labelText, defaultText := "")
{
  result := Map("ok", false, "text", "")

  dlg := Gui("+AlwaysOnTop", title)
  dlg.SetFont("s10", "Microsoft YaHei UI")

  dlg.AddText("w600", labelText)
  edit := dlg.AddEdit("w600 h140", defaultText)

  btnOk := dlg.AddButton("xm y+12 w120", "确定")
  btnCancel := dlg.AddButton("x+12 w120", "取消")

  onOk(*)
  {
    result["ok"] := true
    result["text"] := edit.Value
    dlg.Destroy()
  }

  onCancel(*)
  {
    dlg.Destroy()
  }

  btnOk.OnEvent("Click", onOk)
  btnCancel.OnEvent("Click", onCancel)
  dlg.OnEvent("Escape", onCancel)
  dlg.OnEvent("Close", onCancel)

  dlg.Show("AutoSize Center")
  WinWaitClose("ahk_id " dlg.Hwnd)

  return result
}

AddRectify()
{
  global hotFilePath

  src := GetLastRecognitionTextFromLog()
  result := ShowRectifyEditor(src)
  if !result.Has("ok") || !result["ok"]
    return

  original := Trim(result["original"])
  corrected := Trim(result["corrected"])

  if (original = "")
  {
    MsgBox("原始文本不能为空", "提示", "Icon!")
    return
  }

  if (corrected = "")
  {
    MsgBox("修正文本不能为空", "提示", "Icon!")
    return
  }

  original := RegExReplace(original, "[\r\n]+", " ")
  corrected := RegExReplace(corrected, "[\r\n]+", " ")
  original := StrReplace(original, "|", "｜")
  corrected := StrReplace(corrected, "|", "｜")
  entry := corrected " | " original

  existing := SafeReadText(hotFilePath)
  if InStr("`n" existing "`n", "`n" entry "`n")
  {
    MsgBox("这条纠错已存在。", "提示", "Iconi")
    return
  }

  try
  {
    FileAppend("`n" entry, hotFilePath, "UTF-8")
    TrayTip("已写入热词别名", "CapsWriter")
  }
  catch
  {
    MsgBox("写入 hot.txt 失败", "错误", "Iconx")
  }
}

ShowRectifyEditor(defaultOriginal := "")
{
  result := Map("ok", false, "original", "", "corrected", "")

  dlg := Gui("+AlwaysOnTop", "添加纠错")
  dlg.SetFont("s10", "Microsoft YaHei UI")

  dlg.AddText("w600", "原始识别文本")
  originalEdit := dlg.AddEdit("w600 h90", defaultOriginal)

  dlg.AddText("w600 y+10", "修正文本")
  correctedEdit := dlg.AddEdit("w600 h90")

  btnOk := dlg.AddButton("xm y+12 w120", "确定")
  btnCancel := dlg.AddButton("x+12 w120", "取消")

  onOk(*)
  {
    result["ok"] := true
    result["original"] := originalEdit.Value
    result["corrected"] := correctedEdit.Value
    dlg.Destroy()
  }

  onCancel(*)
  {
    dlg.Destroy()
  }

  btnOk.OnEvent("Click", onOk)
  btnCancel.OnEvent("Click", onCancel)
  dlg.OnEvent("Escape", onCancel)
  dlg.OnEvent("Close", onCancel)

  dlg.Show("AutoSize Center")
  WinWaitClose("ahk_id " dlg.Hwnd)

  return result
}

ClearMemoryByRestart()
{
  if !ManagedProcessRunning("client")
  {
    MsgBox("Client 未运行。", "提示", "Icon!")
    return
  }

  ; 目前跨版本且仅靠 AHK 无法直接调用进程内 clear_llm_history，
  ; 使用重启 Client 的方式可稳定清空内存中的会话历史。
  RestartClientOnly()
}

RestartAudioByRestartClient()
{
  if !ManagedProcessRunning("client")
  {
    MsgBox("Client 未运行。", "提示", "Icon!")
    return
  }

  ; 目前跨版本且仅靠 AHK 无统一 IPC 调用音频重开接口，
  ; 使用重启 Client 的方式重建音频流。
  RestartClientOnly()
}

NotifyServiceStarted()
{
  TrayTip("服务已启动", "CapsWriter")
}

NotifyServiceClosed()
{
  TrayTip("服务已关闭", "CapsWriter")
}

ReadCurrentContext()
{
  global configClientPath
  content := SafeReadText(configClientPath)
  if (content = "")
    return ""

  if RegExMatch(content, "m)^\s*context\s*=\s*'((?:\\'|[^'])*)'", &m)
    return StrReplace(m[1], "\\'", "'")

  return ""
}

UpdateConfigStringValue(filePath, key, newValue)
{
  content := SafeReadText(filePath)
  if (content = "")
    return false

  escaped := EscapePySingleQuoted(newValue)
  pattern := "m)^(\s*" key "\s*=\s*).*$"
  replaced := RegExReplace(content, pattern, "$1'" escaped "'", &count)

  if (count = 0)
    return false

  return AtomicWriteText(filePath, replaced)
}

AtomicWriteText(filePath, text)
{
  tempPath := filePath ".tmp-" DllCall("GetCurrentProcessId") "-" A_TickCount
  try
  {
    FileAppend(text, tempPath, "UTF-8-RAW")
    FileMove(tempPath, filePath, 1)
    return true
  }
  catch
  {
    try FileDelete(tempPath)
    return false
  }
}

EscapePySingleQuoted(text)
{
  t := StrReplace(text, "\\", "\\\\")
  t := StrReplace(t, "'", "\\'")
  t := StrReplace(t, "`r`n", "\\n")
  t := StrReplace(t, "`n", "\\n")
  return t
}

GetLastRecognitionTextFromLog()
{
  logFile := GetLatestLogFile("client")
  if !logFile
    return ""

  content := SafeReadText(logFile)
  if (content = "")
    return ""

  lines := StrSplit(content, "`n", "`r")
  idx := lines.Length

  while (idx >= 1)
  {
    line := Trim(lines[idx])

    if RegExMatch(line, "收到最终识别结果:\s*(.*),\s*时延:\s*[-\d.]+s", &m)
      return Trim(m[1])

    idx -= 1
  }

  return ""
}

GetLatestLogFile(prefix)
{
  logDir := A_ScriptDir "\logs"
  if !DirExist(logDir)
    return ""

  currentLog := logDir "\" prefix "_latest.log"
  if FileExist(currentLog)
    return currentLog

  latestPath := ""
  latestTime := 0

  Loop Files, logDir "\" prefix "_*.log", "F"
  {
    if (A_LoopFileTimeModified > latestTime)
    {
      latestTime := A_LoopFileTimeModified
      latestPath := A_LoopFileFullPath
    }
  }

  return latestPath
}

CaptureLogCursor(prefix)
{
  logFile := GetLatestLogFile(prefix)
  if !logFile
    return 0
  return StrLen(SafeReadText(logFile))
}

GetRecentLogSegment(prefix, cursor)
{
  logFile := GetLatestLogFile(prefix)
  if !logFile
    return ""

  content := SafeReadText(logFile)
  if (content = "")
    return ""

  ; 日志超过上限会被截断，此时从新文件开头读取。
  if (cursor > 0 && StrLen(content) >= cursor)
    return SubStr(content, cursor + 1)
  return content
}

GetLastLogError(prefix)
{
  global serverLogCursor, clientLogCursor
  cursor := (prefix = "server") ? serverLogCursor : clientLogCursor
  segment := GetRecentLogSegment(prefix, cursor)
  if (segment = "")
    return ""

  lines := StrSplit(segment, "`n", "`r")
  idx := lines.Length
  while (idx >= 1)
  {
    line := Trim(lines[idx])
    if (line != "" && (InStr(line, "ERROR") || InStr(line, "CRITICAL") || InStr(line, "Traceback") || InStr(line, "失败") || InStr(line, "冲突")))
      return line
    idx -= 1
  }
  return ""
}

BuildStartupError(message, prefix)
{
  detail := GetLastLogError(prefix)
  logFile := GetLatestLogFile(prefix)
  result := message
  if (detail != "")
    result .= "`n`n最近错误：`n" detail
  if (logFile != "")
    result .= "`n`n日志：" logFile
  return result
}

SafeReadText(path)
{
  if !FileExist(path)
    return ""

  try return FileRead(path, "UTF-8")
  catch
  {
    try return FileRead(path)
    catch
    {
      return ""
    }
  }
}

OpenLogDir()
{
  logDir := A_ScriptDir "\logs"
  if DirExist(logDir)
    Run(logDir)
  else
    Run(A_ScriptDir)
}

RunUpdater(action)
{
  updaterPath := A_ScriptDir "\tools\Update-CapsWriter.ps1"
  if !FileExist(updaterPath)
  {
    MsgBox("找不到一键更新程序：`n" updaterPath, "更新程序缺失", "Iconx")
    return
  }

  if (action != "check")
  {
    scope := (action = "models") ? "主程序和官方模型" : "主程序"
    answer := MsgBox(
      "即将检查并按需更新" scope "。`n`n" .
      "更新器会先下载并校验；若确实需要替换主程序，会在停止 Server 和 Client 前创建运行时备份。`n" .
      "未知的未来大版本仍建议先使用“仅检查稳定版更新”，再进行人工兼容性检查。",
      "确认运行更新器",
      "YesNo Icon!"
    )
    if (answer != "Yes")
      return
  }

  shell := A_ProgramFiles "\PowerShell\7\pwsh.exe"
  if !FileExist(shell)
    shell := "powershell.exe"

  arguments := (action = "check") ? " -CheckOnly" : ((action = "models") ? " -UpdateModels" : "")
  command := '"' shell '" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "' updaterPath '"' arguments
  try Run(command, A_ScriptDir)
  catch
    MsgBox("无法启动更新程序。", "更新失败", "Iconx")
}

RunFirewallRepair()
{
  scriptPath := A_ScriptDir "\tools\Repair-CapsWriterFirewall.ps1"
  if !FileExist(scriptPath)
  {
    MsgBox("找不到防火墙修复程序：`n" scriptPath, "修复程序缺失", "Iconx")
    return
  }

  shell := A_ProgramFiles "\PowerShell\7\pwsh.exe"
  if !FileExist(shell)
    shell := "powershell.exe"
  command := '*RunAs "' shell '" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "' scriptPath '"'
  try Run(command, A_ScriptDir)
  catch
    MsgBox("未授予管理员权限。仅本机语音输入仍可正常使用，需要局域网连接时可稍后重试。", "权限未授予", "Icon!")
}

EditFile(fileName)
{
  filePath := A_ScriptDir "\" fileName
  if FileExist(filePath)
    Run(filePath)
  else
    MsgBox("文件不存在: " fileName, "提示", "Icon!")
}

Startup(ItemName, ItemPos, Menu)
{
  global scriptName, systemMenu
  lnk := A_Startup "\" scriptName ".lnk"
  if IsObject(systemMenu)
    systemMenu.ToggleCheck("开机启动")

  if FileExist(lnk)
    FileDelete(lnk)
  else
    FileCreateShortcut(A_ScriptFullPath, lnk)
}

ShortCut(ItemName, ItemPos, Menu)
{
  global scriptName, systemMenu
  lnk := A_Desktop "\" scriptName ".lnk"
  if IsObject(systemMenu)
    systemMenu.ToggleCheck("桌面快捷方式")

  if FileExist(lnk)
    FileDelete(lnk)
  else
    FileCreateShortcut(A_ScriptFullPath, lnk)
}

Stop(ItemName, ItemPos, Menu)
{
  global systemMenu
  if IsObject(systemMenu)
    systemMenu.ToggleCheck("暂停脚本")
  Suspend()
}

TrayIcon_Click(wParam, lParam, msg, hwnd)
{
  if (lParam = 0x0201)
    ToggleState()
}

ToggleState()
{
  if !IsValidPath()
  {
    MsgBox("找不到程序文件，请检查路径", "提示", "Icon!")
    return
  }

  if CheckIfRunning()
    CloseBoth()
  else
    RunBoth()
}

CheckIfRunning()
{
  return ManagedProcessRunning("server") || ManagedProcessRunning("client")
}

IsValidPath()
{
  global serverExe, clientExe
  return FileExist(serverExe) && FileExist(clientExe)
}

ExitAll()
{
  CloseBothSilent()
  Sleep(500)
  ExitApp()
}
