#!/bin/bash
# Keep installers local to the project. Compatible with macOS Bash 3.2.
set -eu
cd "$(dirname "$0")"
mode="${1:-draw}"
case "$mode" in
    draw|connect|pdm|train|--check) ;;
    *) echo "請使用 start_mac.command、connect_ai.command、connect_pdm.command 或 train_mac.command"; exit 2 ;;
esac
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
unset PYTHONHOME PYTHONPATH

finish() {
    status=$?
    if [ "$status" -ne 0 ]; then
        echo "未完成，請查看上方訊息和「Mac快速開始.txt」。"
    fi
    if [ -t 0 ] && [ "$mode" != "--check" ] && { [ "$status" -ne 0 ] || [ "$mode" = train ]; }; then
        read -r -p "按 Return 結束。" unused || true
    fi
    exit "$status"
}
trap finish EXIT

echo "StepDraft  本機試用  ·  $(uname -m)"
# A preview or free-threaded installation may share the versioned command.
supports_stepdraft() {
    "$1" -I -c 'import sys, sysconfig
sys.exit(not (sys.implementation.name == "cpython" and (3, 12) <= sys.version_info[:2] <= (3, 15)
              and sys.version_info.releaselevel == "final" and sys.maxsize > 2**32
              and not sysconfig.get_config_var("Py_GIL_DISABLED")))' >/dev/null 2>&1
}
for version in 3.15 3.14 3.13 3.12; do
    for py in "python$version" "/Library/Frameworks/Python.framework/Versions/$version/bin/python$version"; do
        if command -v "$py" >/dev/null 2>&1 && supports_stepdraft "$py"; then
            "$py" -I -X utf8 -u setup_stepdraft.py "$mode"
            exit 0
        fi
    done
done
if command -v python3 >/dev/null 2>&1 && supports_stepdraft python3; then
    python3 -I -X utf8 -u setup_stepdraft.py "$mode"
elif command -v uv >/dev/null 2>&1; then
    uv run --no-project --python 3.15 python -I -X utf8 -u setup_stepdraft.py "$mode"
else
    echo "請安裝 64 位元 Python 3.15 再啟動。https://www.python.org/downloads/"
    exit 1
fi
