---
description: 构建并安装当前会话的项目：macOS 应用构建到 apps/ 并打开，Android 应用构建 APK、安装到设备并启动
---

用户要构建并安装当前项目。参数说明（可能为空）：$ARGUMENTS

当前 OpenCode 会话所在目录就是项目目录（或其子目录），**不需要写项目名**。请严格按以下步骤执行：

1. 把用户的话映射为引擎参数，然后直接运行：

   `{{INSTALL_CMD}} <参数>`

   - 无参数：当前项目 debug 构建并安装。
   - `release`：构建 release（默认 debug）；`clean`：构建前先清理。
   - Android flavor（如 `lite`、`full`）：作为位置参数放在 `release` / `clean` 之前或之后都可以。
   - `--device <serial>`：指定 Android 设备（不写时自动选择唯一设备；多设备只能靠它指定）。
   - `--no-launch`：Android 安装后不自动启动；`--no-open`：macOS 构建后不自动打开。
   - `--dry-run`：只显示将执行的步骤。
   - 只有用户明确要求安装别的项目时，才在参数最前面加项目名或路径（例如 `{{INSTALL_CMD}} KuaishouCheckIn release`）。
   - 如果当前 shell 是 PowerShell 且命令以带引号的路径开头，请在命令前加 `& `。
   - 不要自己直接调用 `gradle`、`adb`、`open` 或 `AppInstaller`，也不要绕过脚本直接构建。

2. 根据脚本输出汇报结果：
   - 成功：macOS 给出安装路径（`apps/<AppName>.app`）及是否已打开；Android 给出 APK 路径、设备序列号、应用包名及是否已启动。
   - 失败：原样转述错误原因（构建失败、JDK/SDK/adb 缺失、签名冲突等），**不要自动改代码或强行安装**，等用户决定。

3. 如果脚本提示“无法推断项目”或“发现多台设备”，把脚本列出的候选原样展示给用户并询问选择，不要自行猜测；用户选择后再带上项目名或 `--device` 重新运行。
