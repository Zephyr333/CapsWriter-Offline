#Requires AutoHotkey v2.0
#SingleInstance Force
Persistent()
DetectHiddenWindows(true)

EnsureAdmin()

SplitPath(A_ScriptFullPath, , , , &scriptName)

global serverExe := A_ScriptDir "\start_server.exe"
global clientExe := A_ScriptDir "\start_client.exe"
global serverName := "start_server.exe"
global clientName := "start_client.exe"
global serverPort := 6016

global serverHidden := true
global clientHidden := true
global startupHideCount := 0
global serverReadyNotified := false
global serverRetryCount := 0
global maxServerRetry := 3
global serverStartupTick := 0
global clientRetryCount := 0
global maxClientRetry := 3
global clientStartupTick := 0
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
global rectifyFilePath := A_ScriptDir "\hot-rectify.txt"
global vulkanDllPath := A_ScriptDir "\util\fun_asr_gguf\bin\ggml-vulkan.dll"
global vulkanDllBakPath := A_ScriptDir "\util\fun_asr_gguf\bin\ggml-vulkan.dll.bak"

OnMessage(0x404, TrayIcon_Click)
BuildTrayMenu()
InitializeModeState()
RefreshShortcutChecks()

if IsValidPath()
{
  TraySetIcon(A_ScriptDir "\CapsWriter.ico")
  RunBoth()
}
else
{
  TraySetIcon(A_ScriptDir "\CapsWriter (inverse).ico")
}

EnsureAdmin()
{
  if A_IsAdmin
    return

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
  }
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
  textMenu.Add("🛠 添加纠错", (*) => AddRectify())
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
  fileMenu.Add("📝 编辑纠错文件", (*) => EditFile("hot-rectify.txt"))
  Tray.Add("📁 文件与配置", fileMenu)

  systemMenu.Add("开机启动", Startup)
  systemMenu.Add("桌面快捷方式", ShortCut)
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
    MsgBox("切换模式失败，请检查 config_server.py 和 Vulkan DLL。", "错误", "Iconx")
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
  global configServerPath, vulkanDllPath, vulkanDllBakPath

  cfgText := SafeReadText(configServerPath)
  if (cfgText = "")
    return false

  vulkanValue := (mode = "high_performance") ? "True" : "False"
  updated := RegExReplace(cfgText, "m)^(\s*vulkan_enable\s*=\s*).*$", "$1" vulkanValue, &count)
  if (count = 0)
    return false

  try
  {
    FileDelete(configServerPath)
    FileAppend(updated, configServerPath, "UTF-8")
  }
  catch
  {
    return false
  }

  if (mode = "high_performance")
  {
    if !FileExist(vulkanDllPath)
    {
      if FileExist(vulkanDllBakPath)
      {
        try FileMove(vulkanDllBakPath, vulkanDllPath, 1)
        catch
        {
          return false
        }
      }
      else
      {
        return false
      }
    }
  }
  else
  {
    if FileExist(vulkanDllPath)
    {
      try FileMove(vulkanDllPath, vulkanDllBakPath, 1)
      catch
      {
        return false
      }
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
  global serverExe, clientExe, serverName, clientName, startupHideCount
  global serverReadyNotified, serverRetryCount, serverStartupTick
  global clientRetryCount, clientStartupTick

  if !IsValidPath()
  {
    MsgBox("找不到 start_client.exe 或 start_server.exe。", "路径错误", "Icon!")
    return
  }

  TraySetIcon(A_ScriptDir "\CapsWriter.ico")
  serverReadyNotified := false
  serverRetryCount := 0
  serverStartupTick := A_TickCount
  clientRetryCount := 0
  clientStartupTick := A_TickCount

  if !ProcessExist(serverName)
  {
    StartServer()
  }

  if !ProcessExist(clientName)
  {
    StartClient()
  }

  startupHideCount := 0
  SetTimer(HideStartupWindows, 300)
  SetTimer(EnsureServerReadyAndStartClient, 800)
}

StartServer()
{
  global serverExe, serverStartupTick
  Run('"' serverExe '"', A_ScriptDir, "Hide")
  serverStartupTick := A_TickCount
}

StartClient()
{
  global clientExe, clientStartupTick
  Run('"' clientExe '"', A_ScriptDir, "Hide")
  clientStartupTick := A_TickCount
}

EnsureServerReadyAndStartClient()
{
  global serverName, clientName
  global serverRetryCount, maxServerRetry, serverStartupTick, serverReadyNotified
  global clientRetryCount, maxClientRetry, clientStartupTick

  if !ProcessExist(serverName)
  {
    serverRetryCount += 1
    if (serverRetryCount > maxServerRetry)
    {
      SetTimer(EnsureServerReadyAndStartClient, 0)
      MsgBox("Server 连续启动失败，无法开始语音识别。`n请检查模型文件和 logs/server_*.log。", "启动失败", "Iconx")
      return
    }
    StartServer()
    return
  }

  status := GetServerStartupStatus()

  if (status = "failed")
  {
    ForceKill(serverName)
    serverRetryCount += 1
    if (serverRetryCount > maxServerRetry)
    {
      SetTimer(EnsureServerReadyAndStartClient, 0)
      MsgBox("Server 启动失败且重试超限。`n常见原因是识别子进程启动失败（你在任务管理器看到只有两个 start_server.exe）。`n请检查 logs/server_*.log。", "启动失败", "Iconx")
      return
    }
    StartServer()
    return
  }

  if (status != "ready")
  {
    if (A_TickCount - serverStartupTick > 25000)
    {
      ForceKill(serverName)
      serverRetryCount += 1
      if (serverRetryCount > maxServerRetry)
      {
        SetTimer(EnsureServerReadyAndStartClient, 0)
        MsgBox("Server 启动超时且重试失败，无法开始语音识别。`n请检查 logs/server_*.log。", "启动失败", "Iconx")
        return
      }
      StartServer()
    }
    return
  }

  if !ProcessExist(clientName)
  {
    clientRetryCount += 1
    if (clientRetryCount > maxClientRetry)
    {
      SetTimer(EnsureServerReadyAndStartClient, 0)
      MsgBox("Server 已就绪，但 Client 连续启动失败。`n请检查 logs/client_*.log。", "启动失败", "Iconx")
      return
    }
    StartClient()
    return
  }

  cstatus := GetClientStartupStatus()
  if (cstatus = "failed")
  {
    ForceKill(clientName)
    clientRetryCount += 1
    if (clientRetryCount > maxClientRetry)
    {
      SetTimer(EnsureServerReadyAndStartClient, 0)
      MsgBox("Client 启动失败且重试超限。`n请检查 logs/client_*.log。", "启动失败", "Iconx")
      return
    }
    StartClient()
    return
  }

  if (cstatus != "ready")
  {
    if (A_TickCount - clientStartupTick > 22000)
    {
      ForceKill(clientName)
      clientRetryCount += 1
      if (clientRetryCount > maxClientRetry)
      {
        SetTimer(EnsureServerReadyAndStartClient, 0)
        MsgBox("Client 启动超时且重试失败。`n请检查 logs/client_*.log。", "启动失败", "Iconx")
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
  logFile := GetLatestLogFile("server")
  if !logFile
    return "pending"

  content := SafeReadText(logFile)
  if (content = "")
    return "pending"

  startPos := InStr(content, "CapsWriter Offline Server 正在启动", true, -1)
  if (startPos <= 0)
    startPos := 1

  segment := SubStr(content, startPos)

  if InStr(segment, "模型加载完成，开始服务") || InStr(segment, "WebSocket 服务器正在启动") || InStr(segment, "开始服务")
    return "ready"

  if InStr(segment, "识别子进程意外退出") || InStr(segment, "子进程退出码") || InStr(segment, "模型加载失败") || InStr(segment, "OSError 错误") || InStr(segment, "访问冲突") || InStr(segment, "access violation")
    return "failed"

  return "pending"
}

GetClientStartupStatus()
{
  logFile := GetLatestLogFile("client")
  if !logFile
    return "pending"

  content := SafeReadText(logFile)
  if (content = "")
    return "pending"

  startPos := InStr(content, "CapsWriter Offline Client 正在启动", true, -1)
  if (startPos <= 0)
    startPos := 1

  segment := SubStr(content, startPos)

  ; 对语音转文字而言，以 websocket 连接成功作为真正可用信号
  if InStr(segment, "WebSocket 连接成功") || InStr(segment, "连接成功")
    return "ready"

  if InStr(segment, "运行时错误") || InStr(segment, "接收结果时发生错误") || InStr(segment, "连接断开") || InStr(segment, "连接检查失败") || InStr(segment, "WebSocket 连接失败")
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
  global serverName, clientName, serverReadyNotified
  global clientRetryCount

  SetTimer(EnsureServerReadyAndStartClient, 0)
  SetTimer(HideStartupWindows, 0)

  GracefulClose(serverName)
  GracefulClose(clientName)

  Sleep(400)
  ForceKill(serverName)
  ForceKill(clientName)
  serverReadyNotified := false
  clientRetryCount := 0

  TraySetIcon(A_ScriptDir "\CapsWriter (inverse).ico")
  if WaitForBothProcessesExit(5000)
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
  global serverName, clientName, serverReadyNotified
  global clientRetryCount

  SetTimer(EnsureServerReadyAndStartClient, 0)
  SetTimer(HideStartupWindows, 0)

  GracefulClose(serverName)
  GracefulClose(clientName)

  Sleep(400)
  ForceKill(serverName)
  ForceKill(clientName)
  serverReadyNotified := false
  clientRetryCount := 0

  TraySetIcon(A_ScriptDir "\CapsWriter (inverse).ico")
}

RestartClientOnly()
{
  global clientName, startupHideCount, clientRetryCount, clientStartupTick
  GracefulClose(clientName)
  Sleep(800)
  ForceKill(clientName)
  Sleep(400)
  StartClient()
  clientRetryCount := 0
  clientStartupTick := A_TickCount

  startupHideCount := 0
  SetTimer(HideStartupWindows, 300)
}

GracefulClose(exeName)
{
  wins := WinGetList("ahk_exe " exeName)
  for hwnd in wins
  {
    try PostMessage(0x0010, 0, 0, , "ahk_id " hwnd)
  }
}

ForceKill(exeName)
{
  if !ProcessExist(exeName)
    return

  cmd := A_ComSpec ' /c taskkill /im "' exeName '" /f /t >nul 2>&1'
  try RunWait(cmd, , "Hide")
}

WaitForBothProcessesExit(timeoutMs := 5000)
{
  global serverName, clientName

  startTick := A_TickCount
  while (A_TickCount - startTick < timeoutMs)
  {
    if !ProcessExist(serverName) && !ProcessExist(clientName)
      return true
    Sleep(80)
  }

  return (!ProcessExist(serverName) && !ProcessExist(clientName))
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
  global rectifyFilePath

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

  ; 对齐原生写法：\n原文\n修正文\n---\n
  block := "`n" original "`n" corrected "`n---`n"

  try
  {
    FileAppend(block, rectifyFilePath, "UTF-8")
  }
  catch
  {
    MsgBox("写入 hot-rectify.txt 失败", "错误", "Iconx")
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
  global clientName
  if !ProcessExist(clientName)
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
  global clientName
  if !ProcessExist(clientName)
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

  try
  {
    FileDelete(filePath)
    FileAppend(replaced, filePath, "UTF-8")
    return true
  }
  catch
  {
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
  global serverName, clientName
  return ProcessExist(serverName) || ProcessExist(clientName)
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
