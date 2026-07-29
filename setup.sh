#!/usr/bin/env bash
set -e

echo "====================================="
echo "        Baxx One-Click Installer"
echo "====================================="

# -------------------------------------

# Update system

# -------------------------------------

echo "[1/8] Updating packages..."
sudo apt update

# -------------------------------------

# Install required packages

# -------------------------------------

echo "[2/8] Installing required packages..."
sudo apt install -y \
git \
curl \
wget \
build-essential \
cmake \
python3 \
python3-pip \
python3-venv

# -------------------------------------

# Create Python virtual environment

# -------------------------------------

echo "[3/8] Creating Python virtual environment..."

if [ ! -d ".venv" ]; then
python3 -m venv .venv
fi

source .venv/bin/activate

# -------------------------------------

# Install Python dependencies

# -------------------------------------

echo "[4/8] Installing Python dependencies..."

pip install --upgrade pip
pip install requests sympy

# -------------------------------------

# Install llama.cpp

# -------------------------------------

echo "[5/8] Installing llama.cpp..."

if [ ! -d "$HOME/llama.cpp" ]; then
git clone https://github.com/ggml-org/llama.cpp.git "$HOME/llama.cpp"
fi

cd "$HOME/llama.cpp"

cmake -B build
cmake --build build -j

# -------------------------------------

# Add llama-server to PATH

# -------------------------------------

echo "[6/8] Configuring llama-server..."

if ! grep -q "llama.cpp/build/bin" "$HOME/.bashrc"; then
echo 'export PATH="$HOME/llama.cpp/build/bin:$PATH"' >> "$HOME/.bashrc"
fi

export PATH="$HOME/llama.cpp/build/bin:$PATH"

# -------------------------------------

# Download model

# -------------------------------------

echo "[7/8] Checking model..."

cd "$OLDPWD"

MODEL="model.gguf"

if [ ! -f "$MODEL" ]; then
echo
echo "Model not found."
echo
echo "Place your GGUF model in the Baxx folder with the name:"
echo
echo "    model.gguf"
echo
echo "Then run setup.sh again."
echo
exit 1
fi

# -------------------------------------

# Done

# -------------------------------------

echo "[8/8] Installation complete!"
echo
echo "====================================="
echo "Baxx is ready."
echo
echo "To start Baxx:"
echo
echo "    source .venv/bin/activate"
echo "    python3 baxx.py"
echo
echo "====================================="
