# opencode-toolkit

给 [OpenCode](https://opencode.ai) 用的跨平台全局工具集（macOS / Windows，Python 3.9+，仅标准库、零依赖）。

每个工具由两部分组成：`tools/<name>.py`（可独立在终端运行的引擎）和 `commands/<name>.md`（OpenCode 里的 `/<name>` 命令模板）。安装一次，所有仓库共享。

## 工具列表

| 命令 | 工具 | 说明 |
|---|---|---|
| `/ship` | `tools/ship.py` | 一条命令完成提交并推送（在全新临时子会话中运行）：检查改动 → 跑仓库检查（`.ship/check.py`）→ 生成提交信息并确认 → `git add -A` → commit → fetch/rebase → push |
| `/install` | `tools/install.py` | 构建并安装当前会话的项目：macOS 应用（`app.json`）调用 `AppInstaller.app` 安装到 `apps/` 并打开；Android 工程（Gradle wrapper）构建 APK、`adb install` 到设备并启动；Web 单文件页面（`web.json` 或 `<项目名>.html`）可选构建后用系统默认浏览器打开 |

## 安装

要求：Python 3.9+、Git、已安装 OpenCode。

### 一键安装 / 更新

macOS / Linux 终端：

```bash
curl -fsSL https://raw.githubusercontent.com/fourmigh/opencode-toolkit/main/install.sh | bash
```

Windows PowerShell：

```powershell
irm https://raw.githubusercontent.com/fourmigh/opencode-toolkit/main/install.ps1 | iex
```

Windows 也可以直接运行仓库里的 `install.bat`。引导脚本会自动检查 Git/Python，把本仓库克隆到默认目录：

- macOS / Linux：`~/.local/share/opencode-toolkit`
- Windows：`%LOCALAPPDATA%\opencode-toolkit`

已存在时执行 `git pull --ff-only` 更新，再调用 `install.py` 完成安装；以后重跑同一条命令即可更新。可用 `OPENCODE_TOOLKIT_DIR` 改仓库目录，`OPENCODE_TOOLKIT_REPO` 改仓库地址。

### 手动安装

```bash
git clone https://github.com/fourmigh/opencode-toolkit.git
cd opencode-toolkit
python3 install.py        # macOS / Linux
python install.py         # Windows（或 py -3 install.py）
```

安装器会把工具装进 OpenCode 的全局配置目录：

| 内容 | 位置 |
|---|---|
| 命令 | `~/.config/opencode/commands/<name>.md`（Windows 也是 `%USERPROFILE%\.config\opencode\commands\`） |
| 工具 | `~/.config/opencode/tools/<name>.py` |

- macOS / Linux 默认把工具文件**软链接**到本仓库，`git pull` 后立即生效；`--copy` 可改为复制。
- Windows 默认复制（避免软链接权限问题）；`--link` 可尝试软链接。
- 命令文件会写入当前解释器和工具脚本的绝对路径，安装后不依赖 PATH 或 shell 的 `~` 展开。
- 更新方式：重跑一键安装命令，或手动 `git pull` 后重新运行 `python install.py`（改了命令模板或 `--copy` 模式时必须重跑）。
- 卸载：`python install.py --uninstall`（只移除本工具集装进去的文件，不碰 `service.json` 等其它配置）。

## /ship 用法

在 OpenCode 里（仓库根目录或任意子目录）输入：

```text
/ship 快手打卡助手任务流程与计数任务支持
```

或省略说明，让 AI 根据 diff 总结：

```text
/ship
```

AI 会先看 `git status` / `git diff` 和最近提交风格，生成一条中文推荐提交信息（首行概括，必要时正文用列表），然后用 `question` 工具弹出单选让用户确认：第一项直接使用推荐信息，第二项“自己填写”可输入自己的提交信息或修改要求（输入修改要求时 AI 会改完再确认一次；关闭弹窗即取消）。确认后才调用 `ship.py`，脚本负责真正碰 git 的部分。

`/ship` 命令模板设置了 `subagent: true`，每次都在**全新临时子会话**中执行，不继承当前长对话上下文；工作区没有改动时会继续检查本地是否领先远端：本地有未推送提交则自动执行 `ship.py --retry-push`（沿用 VPN 等待重试流程），本地也不领先时才直接回复“工作区没有可提交的改动”，不生成提交信息、不弹确认、不调用 `ship.py`。推送成功后先给出结果摘要，再运行 `tools/session_cleanup.py`：等最终回复送达父会话、子会话进入空闲并短暂缓冲（默认 2 秒，可用 `SHIP_SESSION_KEEP_SECONDS` 调整）后自动删除本次临时子会话，不显示倒计时文案；缓冲期间在子会话里回复任意内容会取消删除并保留会话（想看详细过程可把 `SHIP_SESSION_KEEP_SECONDS` 设大）。**失败/未推送**（检查失败、rebase 冲突、推送失败等待 VPN、选择结束不推送、取消提交、无改动）一律不删除，子会话保留等待新指令或手动 `opencode session delete <会话ID>`。

也可以不经过 AI，直接在终端运行引擎：

```bash
# macOS / Linux（安装后）
python3 ~/.config/opencode/tools/ship.py -m "完善 xxx 功能"
python3 ~/.config/opencode/tools/ship.py --dry-run -m "预览提交信息"
python3 ~/.config/opencode/tools/ship.py --message-file /tmp/commit-msg.txt

# Windows
python "%USERPROFILE%\.config\opencode\tools\ship.py" -m "完善 xxx 功能"
```

### ship.py 选项

| 选项 | 说明 |
|---|---|
| `-m, --message <文本>` | 提交信息，可多行。 |
| `--message-file <文件>` | 从 UTF-8 文件读取提交信息，避免 shell 引号/换行转义问题。 |
| `--dry-run` | 只显示改动文件、将运行的检查和提交信息；不暂存、不提交、不推送。 |
| `--skip-checks` | 跳过 `.ship/check.py`。 |
| `--branch <名称>` | 要求当前分支必须等于该名称，否则中止。默认不限制，推当前分支。 |
| `--remote <名称>` | 远端名，默认 `origin`。 |
| `--no-push` | 只做本地提交，不 fetch/rebase/push。 |
| `--retry-push` | 不重新提交，只对已有本地提交执行 fetch/rebase/push（推送失败后重试用）。 |
| `--max-file-mb <数字>` | 单文件大小上限，默认 10 MiB。 |

### 安全保障

脚本会在提交前中止并保持工作区不变，当出现以下情况：

- 处于 merge / rebase / cherry-pick / revert 过程中，或存在未解决冲突
- detached HEAD；或 `--branch` 与当前分支不符
- 没有改动；缺少提交信息
- 发现不应提交的文件：`keystore/`、`*.p12`、`*.pfx`、`*.jks`、`*.keystore`、`*.mobileprovision`、`*.p8`、`*.apk`/`*.aab`/`*.ipa`、模型文件（`*.onnx`/`*.litertlm`/`*.gguf`/`*.safetensors` 等）、`.env`（模板 `.env.example` 等除外）、`local.properties`、`node_modules/`、`__pycache__/`、`.venv/`、`.gradle/`、`id_rsa*` 等私钥、`.DS_Store`/`Thumbs.db`、超大文件
- 仓库检查 `.ship/check.py` 返回非 0（此时未暂存、未提交、未推送）

提交后：`git fetch <remote>` → 本地落后则 `git rebase`（冲突会自动 `git rebase --abort` 并保留本地提交，提示手动处理）→ `git push --set-upstream <remote> HEAD:<分支>`。推送被远端拒绝时会重新同步再试一次；**任何情况下都不会 force push、不会跳过 hooks**。

推送/fetch 因网络失败时，`/ship` 会提醒打开 VPN 并用 `question` 暂停等待：你确认“已打开 VPN，重试推送”后才运行 `ship.py --retry-push`（只推送已有本地提交，不重新提交）；再次失败会继续停住等你，只有选择“结束，不再推送”才结束，关闭弹窗只会暂停等待、不会自动重试或结束。

## /install 用法

在 OpenCode 里，会话所在目录就是项目目录，直接输入即可，不用写项目名：

```text
/install
/install release
/install lite
/install lite release clean
/install Metro3D --no-open     # Web 项目：只构建，不打开浏览器
```

也可以不经过 AI，直接在终端运行引擎：

```bash
# 会话在项目目录（或其子目录）里，自动向上识别项目
python3 ~/.config/opencode/tools/install.py
python3 ~/.config/opencode/tools/install.py lite release clean --dry-run

# 在工作区根目录或想装别的项目时，才在参数最前面写项目名/路径
python3 ~/.config/opencode/tools/install.py KuaishouCheckIn release
python3 ~/.config/opencode/tools/install.py YiTang lite
python3 ~/.config/opencode/tools/install.py Metro3D --no-open

# Windows
python "%USERPROFILE%\.config\opencode\tools\install.py"
```

### 自动识别规则

- 当前目录向上最近的目录里有 `app.json` → **macOS 应用**，调用根目录的 `AppInstaller.app/Contents/MacOS/AppInstaller --build <项目>`，构建成功写入 `apps/<AppName>.app` 后**默认 `open` 打开**（`--no-open` 关闭）；`AppInstaller.app` 不存在时会先运行 `app-installer/scripts/build.sh`。非 macOS 上会报错。
- 有 `gradlew` / `gradlew.bat`（或嵌套的 `android/gradlew`）→ **Android 工程**：自动发现 JDK（`JAVA_HOME`、Android Studio JBR、macOS `java_home`、PATH）、Android SDK（`ANDROID_HOME` / `ANDROID_SDK_ROOT`、`local.properties` 的 `sdk.dir`、各平台默认目录）和 `adb`；支持 flavor（任务名 `assemble<Flavor><Debug|Release>`）、`release`、`clean`、`hooks/pre-build.sh`（Windows 为 `pre-build.bat`）；构建后确认设备在线，`adb install -r` 并用 `applicationId` 启动（`--no-launch` 关闭）。
- 有 `web.json`，或根目录存在与目录同名的单文件页面 `<项目名>.html` → **Web 单文件页面**（如 `Metro3D/Metro3D.html`，不使用 `index.html` 约定）：
  - `web.json`（可选，与 `app.json` 同级的项目清单）：`{"name": "Metro3D", "entry": "Metro3D.html", "build": ["{python}", "build.py"]}`。`entry` 缺省为 `<项目名>.html`（可写 `{project}` 代表项目名）；`build` 可选，字符串或数组，`{python}` 替换为当前解释器、`{project}` 替换为项目绝对路径、`{project_name}` 替换为项目名；
  - 先执行 `build`（如有，失败即中止，不打开），确认入口文件存在后，用系统默认程序打开（macOS `open`、Windows `cmd /c start`、Linux `xdg-open`）；
  - 单文件页面完全自包含、`file://` 直接可用，**不需要本地 HTTP 服务器，也没有 `--serve`**；支持 `--no-open`（只构建不打开）、`--dry-run`（只打印计划）；不支持 flavor、`release`、`clean`。
- 设备选择：`--device <serial>`，或 `ADB_SERIAL` / `ANDROID_SERIAL` 环境变量；只有一台设备时自动选择；多台设备在终端里交互选择，非交互环境会列出设备并退出；没有设备时会尝试 adb mDNS 无线重连（兼容带空格的 mDNS 序列号）。
- 无法判断项目（例如当前在仓库根目录）时，脚本会列出工作区可安装的项目并退出；`/install` 命令模板会用 OpenCode 的 `question` 工具弹**单选**让用户选项目，不会只发文字列表。
- 可选参数用 `question` 弹**多选**：只输入 `/install`（或只写了项目名）且 JSON 的 `options` 非空时，弹出「构建选项」多选（Android：`release`、`clean`、`--no-launch`、`--dry-run`；macOS / Web：`--no-open`、`--dry-run`）。**第一项固定为“默认（不附加参数）”**——OpenCode 的 question 弹窗只有 `label` / `description`，不支持预选默认项、也不支持选项联动，而多选必须至少勾一项才能提交，所以默认项只能由用户点一下；只勾默认项 = 不附加任何参数，**同时勾了其它参数时忽略默认项**，以其它参数为准。命令模板在汇报时会提示本项目支持的可选参数。
- 参数也可以直接写在命令里（如 `/install --no-open`、`/install release clean`、`/install Metro3D --dry-run`）：已经写明的参数原样采用，**不再弹「构建选项」多选**，想跳过弹窗就这样写。
- 存在多个 flavor 且用户没指定 flavor 时，在同一个 `question` 调用里再弹一个 **单选**（`不指定` 为默认变体）；多台 Android 设备时同样用单选弹设备序列号。
- Android 安装时没有可用设备/设备断开，`/install` 会像 `/ship` 推送失败那样用 `question` 暂停等待：提示连接设备并授权调试，等你点击“已连接设备，重试安装”后才重新执行；再次失败继续停住，只有选择“结束，不再安装”才结束，关闭弹窗只暂停不会自动重试或结束。
- 脚本提供只读的 `--choices` 选项（输出当前项目适用的参数与 flavor 的 JSON），供 `/install` 生成上述交互选项。

### install.py 选项

| 选项 | 说明 |
|---|---|
| `[项目]` | 可选，默认取当前会话目录向上识别到的项目；只有想安装别的项目时才写。 |
| `[flavor]` | Android 产品 flavor / 变体前缀，如 `lite`、`full`；第一个位置参数能对应到项目目录时视为项目名，否则视为 flavor。 |
| `release` / `clean` | 构建 release（默认 debug）；先执行 Gradle `clean`。 |
| `--device <serial>` | 指定 Android 设备。 |
| `--dry-run` | 只打印将执行的构建 / 安装 / 打开步骤，不实际执行。 |
| `--no-launch` | Android 安装后不自动启动应用。 |
| `--no-open` / `--open` | macOS / Web 构建成功后不自动打开 / 打开（默认打开）。 |
| `--list` | 列出当前工作区可安装的项目（Mac 应用显示 appName，Android 显示类型，Web 显示 `项目名 · 入口文件`）。 |
| `--choices` | 以 JSON 输出当前项目适用的可选参数和检测到的 flavor（供 `/install` 交互选项使用）。 |

> `/install` 的安全边界：Android 构建/安装失败、签名冲突或设备断开时直接报错退出，不绕过签名检查；macOS 分支完全复用 `AppInstaller.app` 的校验、临时目录替换和失败回滚逻辑；Web 分支构建失败或入口缺失时直接报错，不会打开浏览器。

## 仓库检查钩子 `.ship/check.py`

在任意仓库根目录放一个 `.ship/check.py`（Python 3.9+）即可接入自己的测试/构建门槛，随仓库一起版本管理，macOS 和 Windows 共用同一份。存在时脚本会在 `git add` 之前运行它；退出码非 0 即中止提交。

钩子通过环境变量获取上下文：

| 环境变量 | 含义 |
|---|---|
| `SHIP_FILES_FILE` | JSON 文件路径，内容为改动文件的相对路径数组（UTF-8，含未跟踪文件） |
| `SHIP_REPO_ROOT` | 仓库根目录绝对路径 |
| `SHIP_BRANCH` | 当前分支名 |
| `SHIP_DRY_RUN` | `"1"` 表示 `--dry-run`，钩子应只打印计划、不真正执行检查 |

最小示例：

```python
# .ship/check.py
import json, os, subprocess, sys
from pathlib import Path

files = json.loads(Path(os.environ["SHIP_FILES_FILE"]).read_text(encoding="utf-8"))
print("改动文件：", files)
if os.environ.get("SHIP_DRY_RUN") == "1":
    print("将运行：python -m unittest")
    sys.exit(0)
sys.exit(subprocess.run([sys.executable, "-m", "unittest"]).returncode)
```

> `.ship/check.py` 相当于 Makefile / npm scripts：执行 `/ship` 会运行仓库里的这份脚本，请只在信任的仓库里使用。没有该文件的仓库只提示一次“跳过检查”后继续提交。

## 目录结构

```
opencode-toolkit/
├── commands/
│   ├── ship.md            # /ship 提示词模板（含 {{SHIP_CMD}} / {{SESSION_CLEANUP_CMD}} 占位符）
│   └── install.md         # /install 提示词模板（含 {{INSTALL_CMD}} 占位符）
├── tools/
│   ├── ship.py            # 提交推送引擎（可独立使用）
│   ├── session_cleanup.py # /ship 成功后临时子会话自动清理
│   └── install.py         # 构建安装引擎（Mac 应用 / Android / Web 单文件页面，可独立使用）
├── install.py             # 跨平台安装/卸载器
├── install.sh             # 一键引导安装（macOS / Linux）
├── install.ps1            # 一键引导安装（Windows PowerShell）
├── install.bat            # Windows 双击入口（调用 install.ps1）
├── tests/
│   ├── test_ship.py       # ship 与工具集安装器测试
│   ├── test_session_cleanup.py # 临时子会话自动清理测试
│   ├── test_install.py    # install 引擎测试（假 adb/gradle 工具链、Web 单文件项目）
│   └── test_bootstrap.py  # 一键引导脚本测试（本地临时 Git 仓库）
├── .ship/
│   └── check.py           # 本仓库自己的检查：提交前跑单元测试
└── .github/workflows/
    └── test.yml           # macOS + Windows 双平台 CI
```

## 开发与测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：首次提交自动建立 upstream 并推送、无改动报错、钩子失败中止且不暂存、钩子收到的文件列表与 `SHIP_DRY_RUN`、敏感文件/`.env`/超大文件拦截、`--dry-run`、提交信息文件、detached HEAD、分支不符、`--no-push`、落后远端时 rebase 后推送、安装与卸载；以及 `/install` 的项目自动识别（当前目录/子目录/嵌套 `android/`）、flavor/release/clean 解析、设备解析（含带空格 mDNS 序列号）、多设备提示、APK 定位与歧义报错、假工具链端到端流程和 macOS 分支的 `--no-open`；以及 Web 单文件项目识别（`<项目名>.html` / `web.json`，只有 `index.html` 不算）、`--choices` / `--list`、`--dry-run` 不构建不打开、`web.json` 构建命令替换、构建后打开与 `--no-open`、构建失败中止、入口缺失 / 非法清单 / 入口越界报错、拒绝 Android 专用参数、各平台打开命令；以及 `session_cleanup.py` 的等待会话空闲、缓冲后自动删除、新消息/重新变忙取消删除、超时保留、后台脱离启动；以及 `install.sh` / `install.ps1` / `install.bat` 的克隆安装、更新、卸载和错误目录保护。

### 新增工具

1. 在 `tools/` 放独立可运行的 `<name>.py`（仅标准库，兼容 Python 3.9+ 与 Windows）。
2. 在 `commands/` 放 `<name>.md`，在提示词里引用生成好的命令（占位符按需扩展 `install.py`）。
3. 重新运行 `python install.py`；在 README 的工具列表登记。

## License

MIT
