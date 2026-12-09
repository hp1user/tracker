#!/usr/bin/env zsh
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN="python3"
if [[ -x ".venv/bin/python" ]]; then
    PYTHON_BIN=".venv/bin/python"
fi

if ! "$PYTHON_BIN" -c "import PyInstaller" 2>/dev/null; then
    echo "Installing PyInstaller..."
    if command -v uv >/dev/null 2>&1; then
        uv pip install pyinstaller
    else
        "$PYTHON_BIN" -m pip install pyinstaller
    fi
fi

echo "Building standalone TimeTracker.app using PyInstaller spec..."
"$PYTHON_BIN" -m PyInstaller TimeTracker.spec --noconfirm

echo ""
echo "Build complete. Check 'dist/TimeTracker.app'."
