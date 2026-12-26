---
description: 构建并安装当前会话的项目：macOS 应用构建到 apps/ 并打开，Android 应用构建 APK、安装到设备并启动
---

用户要构建并安装当前项目。用户本次输入（可能为空）：$ARGUMENTS

当前 OpenCode 会话所在目录就是项目目录（或其子目录），**通常不需要写项目名**。必须使用 `question` 工具让用户点选项目与可选参数，不要只发文字列表。请严格按以下步骤执行：

## 1. 确定项目

- 先看 `$ARGUMENTS`：如果用户明确写了项目名/路径（如 `KuaishouCheckIn`、`YiTang`），记为 `PROJECT`，运行 `{{INSTALL_CMD}} --choices <PROJECT>` 拿到 JSON 后跳到第 2 步。
- 否则先调用探测选项（它也会判断当前目录能否唯一确定项目）：

  `{{INSTALL_CMD}} --choices <用户已写参数>`

  - 成功（返回 JSON）：当前会话已能确定项目，记下 JSON 里的 `project`、`kind`、`flavors`、`options`，跳到第 2 步。
  - 失败且提示“当前目录无法推断要安装的项目”或“找不到项目”：运行 `{{INSTALL_CMD}} --list`，把输出的每行 `文件夹<TAB>类型<TAB>详情` 转成 **`question` 工具的单选**：
    - header：`选择项目`
    - question：`要安装哪个项目？`
    - multiple：`false`
    - 每个候选项目一个 option：`label` = 文件夹名，`description` = 类型（Android）或 `macOS · <详情>`。
    - 禁止仅用文字列出候选让用户手动输入；如果候选太多，也仍然用 `question` 单选。
    - 用户选中后，把选中的文件夹名记为 `PROJECT`，再运行 `{{INSTALL_CMD}} --choices <PROJECT>` 拿到该项目的选项。

## 2. 用 question 选择可选参数

根据第 1 步的 JSON 组装 `question` 调用（一个调用里可包含多个 question，用户一次提交）：

- 把 `$ARGUMENTS` 里已经明确给出的参数记下来（如 `release`、`clean`、flavor、`--no-launch`、`--no-open`、`--dry-run`），这些已指定的项**不再重复询问**，只从 `options` 里排除它们。
- 若 `options` 中还有剩余项，加一个 **多选** question：
  - header：`构建选项`
  - question：`选择要附加的参数（可多选；不想附加就选“直接构建”）`
  - multiple：`true`
  - options：来自 JSON 的 `options`，每个为 `label` = `value`（如 `release`）、`description` = 中文说明；再额外加一项 `label` = `直接构建（不附加参数）`、`description` = `使用默认 debug 构建安装`。
  - 如果用户同时选了“直接构建”和其它参数，忽略“直接构建”，以其它参数为准。
- 若 JSON 的 `flavors` 非空且用户没有指定 flavor，加一个 **单选** question（flavor 只能选一个，不要放进多选）：
  - header：`Flavor`
  - question：`选择 flavor`
  - multiple：`false`
  - options：`不指定`（description：默认变体），以及每个 flavor 一项（label = flavor 名，description：`构建对应 <Flavor>Debug / <Flavor>Release 变体`）。
- 如果没有任何剩余可选项且没有 flavor 要选，跳过 question，直接按现有参数执行。

## 3. 执行安装

把选择结果拼成参数并运行：

`{{INSTALL_CMD}} <PROJECT> [选中的 flavor] [选中的 release / clean] [选中的 --no-launch / --no-open / --dry-run]`

- 如果当前目录已经能唯一确定项目，可以省略 `<PROJECT>`；写上也同样有效。
- 示例：`{{INSTALL_CMD}} KuaishouCheckIn release clean`、`{{INSTALL_CMD}} YiTang lite release --no-launch`。
- 如果当前 shell 是 PowerShell 且命令以带引号的路径开头，请在命令前加 `& `。
- 不要自己直接调用 `gradle`、`adb`、`open` 或 `AppInstaller`，也不要绕过脚本直接构建。

## 4. 处理多设备与汇报结果

- 如果脚本提示“发现多台设备，请用 --device <serial> 指定”，把脚本列出的设备序列号转成 **`question` 工具单选**（header：`选择设备`，question：`要安装到哪台设备？`，options 的 label 为序列号），用户选中后带 `--device <序列号>` 重新运行第 3 步的命令。不要只发文字列表。
- 成功：macOS 给出安装路径（`apps/<AppName>.app`）及是否已打开；Android 给出 APK 路径、设备序列号、应用包名及是否已启动；选择 `--dry-run` 时只汇报预览计划，不要声称已安装。
- 失败：原样转述错误原因（构建失败、JDK/SDK/adb 缺失、签名冲突等），**不要自动改代码或强行安装**，等用户决定。
