#!/usr/bin/env bash
set -e

echo "====================================="
echo "        Baxx One-Click Installer"
echo "====================================="

# Detect platform
if [ -d "/data/data/com.termux/files/home" ]; then
    PLATFORM="termux"
else
    PLATFORM="linux"
fi

echo "Detected platform: $PLATFORM"

# Install dependencies
echo "[1/5] Installing system dependencies..."

if [ "$PLATFORM" = "termux" ]; then
    pkg update -y
    pkg install -y git wget curl cmake clang make python
else
    sudo apt update
    sudo apt install -y git curl wget build-essential cmake python3 python3-pip python3-venv
fi

# Create virtual environment
echo "[2/5] Creating Python virtual environment..."

if [ ! -d ".venv" ]; then
    python3 -m venv .venv
fi

source .venv/bin/activate

# Install Python packages
echo "[3/5] Installing Python dependencies..."

pip install --upgrade pip
pip install -r requirements.txt

# Install llama.cpp
echo "[4/5] Installing llama.cpp..."

if [ ! -d "$HOME/llama.cpp" ]; then
    git clone --depth 1 --branch b4770 https://github.com/ggml-org/llama.cpp.git "$HOME/llama.cpp"
fi

cd "$HOME/llama.cpp"

rm -rf build
cmake -B build
cmake --build build -j1

# Configure PATH
LLAMA_BIN="$HOME/llama.cpp/build/bin"

if ! grep -q "$LLAMA_BIN" "$HOME/.bashrc"; then
    echo "export PATH=\\"$LLAMA_BIN:\\$PATH\\"" >> "$HOME/.bashrc"
fi

export PATH="$LLAMA_BIN:$PATH"

# Verify installation
echo "[5/5] Verifying installation..."

if command -v llama-server >/dev/null 2>&1; then
    echo "llama-server installed successfully."
else
    echo "Error: llama-server not found."
    exit 1
fi

cd - >/dev/null

mkdir -p models

echo
echo "====================================="
echo "Baxx installation completed successfully."
echo
echo "Next steps:"
echo "1. Download any GGUF model."
echo "2. Place it in this folder as: model.gguf"
echo
echo "Recommended: Qwen2.5-3B-Instruct-Q4_K_M.gguf"
echo
echo "To start Baxx:"
echo "  source .venv/bin/activate"
echo "  python3 baxx.py"
echo "====================================="
