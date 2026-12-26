#!/usr/bin/env bash
# opencode-toolkit 一键安装/更新脚本（macOS / Linux）
#
# 用法：
#   curl -fsSL https://raw.githubusercontent.com/fourmigh/opencode-toolkit/main/install.sh | bash
#   bash install.sh [install.py 的参数，如 --copy / --uninstall]
#
# 环境变量：
#   OPENCODE_TOOLKIT_DIR   工具仓库目录（默认 ~/.local/share/opencode-toolkit）
#   OPENCODE_TOOLKIT_REPO  工具仓库地址（默认 GitHub）
set -euo pipefail

REPO_URL="${OPENCODE_TOOLKIT_REPO:-https://github.com/fourmigh/opencode-toolkit.git}"
if [ -n "${OPENCODE_TOOLKIT_DIR:-}" ]; then
    TOOLKIT_DIR="$OPENCODE_TOOLKIT_DIR"
else
    DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
    TOOLKIT_DIR="$DATA_HOME/opencode-toolkit"
fi

if ! command -v git >/dev/null 2>&1; then
    echo "[bootstrap] 错误：找不到 git，请先安装 Git。" >&2
    exit 1
fi

PYTHON=""
for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 && \
        "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
        PYTHON="$candidate"
        break
    fi
done
if [ -z "$PYTHON" ]; then
    echo "[bootstrap] 错误：找不到 Python 3.9 或更高版本，请先安装 Python。" >&2
    exit 1
fi

if [ -d "$TOOLKIT_DIR/.git" ]; then
    echo "[bootstrap] 更新 $TOOLKIT_DIR"
    if ! git -C "$TOOLKIT_DIR" pull --ff-only; then
        echo "[bootstrap] 错误：git pull 失败（目录可能有本地改动或网络问题）。" >&2
        exit 1
    fi
elif [ -e "$TOOLKIT_DIR" ]; then
    echo "[bootstrap] 错误：$TOOLKIT_DIR 已存在但不是 Git 仓库，请换一个 OPENCODE_TOOLKIT_DIR 或手动处理。" >&2
    exit 1
else
    echo "[bootstrap] 克隆 $REPO_URL → $TOOLKIT_DIR"
    mkdir -p "$(dirname "$TOOLKIT_DIR")"
    if ! git clone "$REPO_URL" "$TOOLKIT_DIR"; then
        echo "[bootstrap] 错误：git clone 失败（检查网络/VPN 或仓库地址）。" >&2
        exit 1
    fi
fi

if [ ! -f "$TOOLKIT_DIR/install.py" ]; then
    echo "[bootstrap] 错误：$TOOLKIT_DIR 里找不到 install.py。" >&2
    exit 1
fi

exec "$PYTHON" "$TOOLKIT_DIR/install.py" "$@"
