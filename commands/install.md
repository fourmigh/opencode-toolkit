---
description: 构建并安装当前会话的项目：macOS 应用构建到 apps/ 并打开，Android 应用构建 APK、安装到设备并启动，Web 单文件页面构建后用浏览器打开
---

用户要构建并安装当前项目。用户本次输入（可能为空）：$ARGUMENTS

当前 OpenCode 会话所在目录就是项目目录（或其子目录），**通常不需要写项目名**。必须使用 `question` 工具让用户点选项目与可选参数，不要只发文字列表。请严格按以下步骤执行：

## 1. 确定项目

- 先看 `$ARGUMENTS`：如果用户明确写了项目名/路径（如 `KuaishouCheckIn`、`YiTang`、`Metro3D`），记为 `PROJECT`，运行 `{{INSTALL_CMD}} --choices <PROJECT>` 拿到 JSON 后跳到第 2 步。
- 否则先调用探测选项（它也会判断当前目录能否唯一确定项目）：

  `{{INSTALL_CMD}} --choices <用户已写参数>`

  - 成功（返回 JSON）：当前会话已能确定项目，记下 JSON 里的 `project`、`kind`（`mac` / `android` / `web`）、`flavors`、`options`，跳到第 2 步。
  - 失败且提示“当前目录无法推断要安装的项目”或“找不到项目”：运行 `{{INSTALL_CMD}} --list`，把输出的每行 `文件夹<TAB>类型<TAB>详情` 转成 **`question` 工具的单选**：
    - header：`选择项目`
    - question：`要安装哪个项目？`
    - multiple：`false`
    - 每个候选项目一个 option：`label` = 文件夹名，`description` = `Android · <详情>` 或 `macOS · <详情>` 或 `Web · <详情>`（详情为项目名与入口文件名，如 `Metro3D · Metro3D.html`）。
    - 禁止仅用文字列出候选让用户手动输入；如果候选太多，也仍然用 `question` 单选。
    - 用户选中后，把选中的文件夹名记为 `PROJECT`，再运行 `{{INSTALL_CMD}} --choices <PROJECT>` 拿到该项目的选项。

## 2. 用 question 选择可选参数

- `$ARGUMENTS` 里已经明确给出的构建参数（`release`、`clean`、flavor、`--no-launch`、`--no-open`、`--dry-run`）直接采用，不再询问。
- **用户没有写任何构建参数时（例如只输入 `/install` 或 `/install Metro3D`），若 JSON 的 `options` 非空，照常弹一个多选 question**（一个调用里可包含下面的 flavor 单选，用户一次提交）：
  - header：`构建选项`
  - question：`选择要附加的参数（可多选；只想要默认行为就只选第一项“默认（不附加参数）”）`
  - multiple：`true`
  - options：**第一项固定为** `label` = `默认（不附加参数）`、`description` = `不附加任何参数，直接按默认方式构建并打开`；其后是 JSON 的 `options`，每个为 `label` = `value`（如 `release`、`--no-open`）、`description` = 中文说明。
  - 说明：question 弹窗只有 `label` / `description`，**不支持预选（default）某个选项，也不支持选项之间的联动**；多选又必须至少勾一项才能提交，所以默认项只能由用户点一下，不能预先勾好。
  - 结果处理：**只要用户还勾选了其它任意参数，就忽略「默认（不附加参数）」**（即使它同时处于勾选状态），以其它参数为准；只有只勾了默认项时，才不附加任何参数。
- 如果用户已经在命令里写了构建参数（如 `/install --no-open`、`/install release clean`、`/install Metro3D --dry-run`），就不再弹「构建选项」多选，直接按已写参数执行（想跳过弹窗就鼓励这样直接写参数）。
- 若 JSON 的 `flavors` 非空且用户没有指定 flavor，加一个 **单选** question（flavor 只能选一个，不要放进多选；和上面的多选放在同一个 `question` 调用里）：
  - header：`Flavor`
  - question：`选择 flavor`
  - multiple：`false`
  - options：`不指定`（description：默认变体），以及每个 flavor 一项（label = flavor 名，description：`构建对应 <Flavor>Debug / <Flavor>Release 变体`）。
- 如果 `options` 为空且没有 flavor 要选，跳过 question，直接按现有参数执行。
- 最终汇报时顺带提示本项目支持的可选参数（来自 `--choices` 的 `options`，如 `--no-open`、`--dry-run`），并说明可直接写在命令里跳过弹窗，方便下次使用。

## 3. 执行安装

把选择结果拼成参数并运行：

`{{INSTALL_CMD}} <PROJECT> [选中的 flavor] [选中的 release / clean] [选中的 --no-launch / --no-open / --dry-run]`

- 如果当前目录已经能唯一确定项目，可以省略 `<PROJECT>`；写上也同样有效。
- 示例：`{{INSTALL_CMD}} KuaishouCheckIn release clean`、`{{INSTALL_CMD}} YiTang lite release --no-launch`、`{{INSTALL_CMD}} Metro3D --no-open`。
- 如果当前 shell 是 PowerShell 且命令以带引号的路径开头，请在命令前加 `& `。
- 不要自己直接调用 `gradle`、`adb`、`open` 或 `AppInstaller`，也不要绕过脚本直接构建。
- Web 项目（`kind = web`）：只支持 `--no-open`、`--dry-run`，不支持 flavor、`release`、`clean`；脚本直接打开单文件 `<项目名>.html`，**不需要**也不要额外起本地 HTTP 服务器（没有 `--serve`）。

## 4. 处理多设备与汇报结果

- 如果脚本提示“发现多台设备，请用 --device <serial> 指定”，把脚本列出的设备序列号转成 **`question` 工具单选**（header：`选择设备`，question：`要安装到哪台设备？`，options 的 label 为序列号），用户选中后带 `--device <序列号>` 重新运行第 3 步的命令。不要只发文字列表。
- **Android 没有可用设备（脚本输出包含“没有已授权设备连接”“没有已授权的设备”“指定的设备未连接或未授权”“设备已断开”等）**：不要直接结束任务，也不要在用户确认前自动重试：
  1. 先提醒用户：“没有检测到已授权的 Android 设备，请解锁手机并通过 USB 或无线调试连接（必要时重新打开无线调试或重新配对）。”
  2. 调用 `question` 工具**暂停等待**用户准备好（不会超时、不会自动重试）：
     - header：`等待设备连接`
     - question：`请连接设备并允许调试授权，准备好后点击重试；也可以结束本次安装`
     - multiple：`false`
     - options：
       1. label：`已连接设备，重试安装`，description：`重新执行构建并安装到设备`
       2. label：`结束，不再安装`，description：`保留当前状态，不再重试`
  3. 用户选择第 1 项，或自己填写明确表示已连接/可以重试 → 按第 3 步的相同命令和参数重新运行（不要自己调用 `adb` / `gradle`）。
  4. 用户选择第 2 项，或自己填写明确表示结束/不再安装 → 结束任务，告诉用户 App 尚未安装；如果本次已经构建出 APK，可说明构建产物仍在本地、以后可再运行同一条 `/install` 命令。
  5. 用户关闭弹窗或回答不明确 → **不算结束**：不要重试、不要结束任务，只回复已暂停并等待用户通知；用户下一条消息表示设备已连接后再运行第 3 步的相同命令。
  6. 如果重试仍然提示没有设备/设备断开，回到第 1 步重新提醒并弹出同样的 `question` 等待用户；不要连续自动重试。
  7. 只有安装成功或用户明确选择“结束，不再安装”才结束任务。JDK/SDK/adb 缺失、构建失败、签名冲突等其它错误按普通失败汇报，不走这个重试流程。
- 成功：macOS 给出安装路径（`apps/<AppName>.app`）及是否已打开；Android 给出 APK 路径、设备序列号、应用包名及是否已启动；Web 给出单文件入口的绝对路径、文件大小及是否已用默认浏览器打开（可提醒：这一个 HTML 文件就是完整产物，可直接发给别人离线打开）。
- 选择 `--dry-run` 时只汇报预览计划，不要声称已安装或已打开。
- 失败：原样转述错误原因（构建失败、入口文件缺失、JDK/SDK/adb 缺失、签名冲突等），**不要自动改代码或强行安装**，等用户决定。
