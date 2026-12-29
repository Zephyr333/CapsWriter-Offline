# 更新维护工具

平时只需使用 `CapsWriter.exe` 托盘中的“系统选项 → 检查更新”。它只报告是否有新版，不会直接替换当前程序或模型。

**安装前先备份本地补丁。** 更新器会镜像同步 `core/`，可能删除静默等待输入框的两个新增模块。请按[更新维护手册](../更新维护手册.md)核对已修改和未跟踪的文件，完成兼容性验证后再安装。以下命令在项目根目录运行。

```powershell
# 只检查稳定版
pwsh -NoProfile -File .\tools\Update-CapsWriter.ps1 -CheckOnly -NoPause

# 安装已经过本地适配验证并加入白名单的稳定版运行时
# 保留本地启动器、配置、热词、角色和模型
pwsh -NoProfile -File .\tools\Update-CapsWriter.ps1

# 同时检查并更新四个官方模型（按需执行）
pwsh -NoProfile -File .\tools\Update-CapsWriter.ps1 -UpdateModels
```

配置迁移由 `merge_capswriter_config.py` 完成。它只用 `ast.literal_eval` 读取字面量，不会执行旧配置中的 Python 代码。新版本新增的配置项使用上游默认值，旧版中同名的布尔值、数字、字符串、列表、元组和字典会被保留。

上游模板中缺少的本地字段不会自动迁移。请在合并后的 `config_client.py` 中核对 `wait_for_input` 和 `wait_for_input_timeout`，保留用户原值。默认开启，等待 30 秒。

更新下载、暂存和备份都位于项目的 `.upgrade/`，不会写入 C 盘的大型缓存。

## 本地补丁回归测试

在已具备项目依赖的 Windows Python 环境中，从项目根目录分别运行以下两条命令。原有测试套件不会自动运行静默等待测试。

```powershell
python -B tools/test_local_patches.py
python -B tools/test_input_waiter.py
```

第二条命令共 16 项测试，模拟焦点、点击、按键和剪贴板，检查追加、超时、取消、防重复、焦点变化、AI 输出、同窗口二次复核容错（`_same_target`）、隐私安全 `INFO` 截留原因日志，以及黑名单优先的 Windows 焦点策略（壳层/Win32/UIA 黑名单、`HTTRANSPARENT` 父窗口回退、COM `RPC_E_CHANGED_MODE` 处理）。它不会向桌面应用发送文字。实际控件识别和显示缩放需要按[更新维护手册](../更新维护手册.md)另行验证。

## 封版打包

封版脚本按运行时白名单创建独立目录并生成 ZIP，不依赖开发目录 junction，也不会包含 Git、构建配置、开发脚本、开发文档、日志、识别日记、音频或更新缓存：

```powershell
# 标准运行时包（模型继续使用官方模型资产单独部署）
pwsh -NoProfile -File .\tools\New-CapsWriterRelease.ps1 -NoPause

# 完整离线包（包含当前 models，体积较大）
pwsh -NoProfile -File .\tools\New-CapsWriterRelease.ps1 -Edition Full -FolderOnly -NoPause
```

输出位于 `release/`。`-FolderOnly` 直接交付独立真实文件夹，不生成 ZIP；不带该参数时生成 ZIP。每个交付物内包含 `RELEASE-MANIFEST.json` 和关键文件 SHA256。项目内便携版 `ffmpeg.exe`、`ffprobe.exe` 会随包提供，因此无需修改系统 PATH。

更新器保留为受控维护工具，不从托盘提供实际安装入口。它会先完成下载、SHA256 校验、配置迁移和备份，确定需要替换运行时后才停止 Server/Client。`Update-CapsWriter.ps1` 中的 `$ValidatedRuntimeTags` 是强制安装白名单：未知稳定版可以被检查出来，但在人工适配验证并加入白名单之前，实际安装会失败关闭。完整流程见项目根目录的 `更新维护手册.md`。

`core/*.py`、`config_*.py` 与 `LLM/*.py` 仍会出现：上游运行时刻意从项目目录加载这些模块和可编辑配置，它们不是误带的开发副本。`internal/*.pyc` 也是 PyInstaller 外置的 Python 标准库与依赖，删除会导致 Server 在启动业务代码前退出。封版脚本会排除 `core/**/export/`、Notebook、备份、缓存等非运行内容；`CapsWriter.ahk`、`start_*.py`、`build*.spec`、requirements、`docs/` 和封版工具本身不会进入 Runtime 包。

如果从 Git 仓库重新搭建工作目录（Git 不保存大型 exe），先运行：

```powershell
pwsh -NoProfile -File .\tools\Install-FFmpeg.ps1 -NoPause
```

脚本只下载到项目内 `.upgrade/` 并安装到项目根目录，会按 `update-state.json` 校验压缩包及两个可执行文件的 SHA256，不修改系统 PATH。
