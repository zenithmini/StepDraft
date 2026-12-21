#!/bin/bash
# Keep the environment local to the extracted kit. Supports macOS Bash 3.2.
set -eu
cd "$(dirname "$0")"
mode="${1:-draw}"
case "$mode" in
    draw|connect|pdm|train) ;;
    *) echo "請使用 start_mac.command、connect_ai.command、connect_pdm.command 或 train_mac.command"; exit 2 ;;
esac
export PATH="/Library/Frameworks/Python.framework/Versions/3.12/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export PYTHONNOUSERSITE=1 PYTHONUTF8=1 PIP_DISABLE_PIP_VERSION_CHECK=1
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 VECLIB_MAXIMUM_THREADS=2
unset PYTHONHOME PYTHONPATH

finish() {
    status=$?
    if [ "$status" -ne 0 ]; then
        echo "未完成，請查看上方訊息和「Mac快速開始.txt」。"
    fi
    if [ -t 0 ] && { [ "$status" -ne 0 ] || [ "$mode" = train ]; }; then
        read -r -p "按 Return 結束。" unused || true
    fi
    exit "$status"
}
trap finish EXIT
echo "StepDraft  本機試用  ·  $(uname -m)"
py=".venv/bin/python"
if [ ! -x "$py" ]; then
    if command -v python3.12 >/dev/null 2>&1; then
        python3.12 -m venv .venv
    elif command -v uv >/dev/null 2>&1; then
        echo "使用已安裝的 uv 準備 Python 3.12。"
        uv venv --python 3.12 --seed .venv
    else
        echo "找不到 Python 3.12。請安裝官網的 macOS 64-bit universal2 installer，再重新啟動。"
        echo "https://www.python.org/downloads/release/python-31210/"
        exit 1
    fi
fi
"$py" -c 'import sys, platform; print("Python", platform.python_version(), platform.machine()); sys.exit(0 if sys.version_info[:2]==(3,12) else "請在全新解壓縮的資料夾中使用 Python 3.12。")'
if [ ! -f .venv/.cad-ready ]; then
    echo "第一次會連網安裝 CAD 套件，請保持終端機開啟。"
    "$py" -m pip install --only-binary=:all: -r requirements.txt
    "$py" -c 'import cadquery, ezdxf, pymupdf'
    touch .venv/.cad-ready
fi
if [ "$mode" = train ] && [ ! -f .venv/.train-ready ]; then
    echo "第一次試訓練會另外下載 scikit-learn。"
    "$py" -m pip install --only-binary=:all: -r requirements.txt 'scikit-learn==1.8.0'
    "$py" -c 'from sklearn.ensemble import RandomForestClassifier'
    touch .venv/.train-ready
fi
"$py" -u mac_trial.py "$mode"
