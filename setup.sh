#!/usr/bin/env bash
# ==============================================================================
# Baxx Core Setup Script
# Easily sets up Baxx for a new user from a fresh GitHub clone.
# Focuses strictly on core files and built-in tools (0 test files required).
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ "${1:-}" = "--isolated" ]; then
    echo "=========================================================="
    echo "         Baxx Isolated System User Setup (/opt/baxx)      "
    echo "=========================================================="
    if [ "$(id -u)" -ne 0 ]; then
        echo "[ERROR] --isolated requires root privileges to create the locked 'baxx-svc' user." >&2
        echo "Run: sudo ./setup.sh --isolated" >&2
        exit 1
    fi
    if ! id -u baxx-svc >/dev/null 2>&1; then
        useradd --system --create-home --home-dir /var/lib/baxx-svc --shell /usr/sbin/nologin baxx-svc
    fi
    TARGET_DIR="/opt/baxx"
    mkdir -p "$TARGET_DIR"
    cp -a "$SCRIPT_DIR/." "$TARGET_DIR/"
    rm -rf "$TARGET_DIR/.git" "$TARGET_DIR/.venv" "$TARGET_DIR/.venv-trial" \
        "$TARGET_DIR/.env" "$TARGET_DIR/memory.json" "$TARGET_DIR"/memory.json.* \
        "$TARGET_DIR/logs" "$TARGET_DIR/data/chats" "$TARGET_DIR/data/memory" \
        "$TARGET_DIR/data/browser_profile" "$TARGET_DIR/data/traces" \
        "$TARGET_DIR/data/accounts" "$TARGET_DIR/data/secrets.vault.enc" \
        "$TARGET_DIR/data/persona.json" "$TARGET_DIR/data/audit.jsonl" 2>/dev/null || true
    python3 -m venv "$TARGET_DIR/.venv"
    "$TARGET_DIR/.venv/bin/pip" install --no-cache-dir -r "$TARGET_DIR/requirements.txt" --quiet || true
    (cd "$TARGET_DIR" && "$TARGET_DIR/.venv/bin/python" scripts/setup_core.py)
    chown -R baxx-svc:baxx-svc "$TARGET_DIR"
    chmod 700 "$TARGET_DIR/data" "$TARGET_DIR/agent-sandbox"
    chmod 600 "$TARGET_DIR/permissions.json" 2>/dev/null || true
    [ -f "$TARGET_DIR/.env" ] && chmod 600 "$TARGET_DIR/.env"
    echo "[✓] Isolated installation ready under $TARGET_DIR (owned by baxx-svc)."
    echo "Launch CLI: sudo -u baxx-svc $TARGET_DIR/scripts/baxx-run"
    echo "Launch UI : sudo -u baxx-svc $TARGET_DIR/.venv/bin/python -m core.ui.server"
    exit 0
fi

echo "=========================================================="
echo "               Baxx Core Assistant Setup                  "
echo "=========================================================="

# ------------------------------------------------------------------------------
# 1. Platform & Python Detection
# ------------------------------------------------------------------------------
echo "[1/5] Checking system environment..."

PLATFORM="$(uname -s | tr '[:upper:]' '[:lower:]')"
ARCH="$(uname -m)"

if [ -d "/data/data/com.termux/files/home" ]; then
    PLATFORM="termux"
fi

echo "  Platform : $PLATFORM ($ARCH)"

# Check Python 3
PYTHON_BIN=""
for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
        PYTHON_BIN="$candidate"
        break
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    echo "  [ERROR] Python 3 was not found. Please install Python 3.10+ first."
    exit 1
fi

PY_VER="$($PYTHON_BIN -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
PY_MAJOR="$(echo "$PY_VER" | cut -d. -f1)"
PY_MINOR="$(echo "$PY_VER" | cut -d. -f2)"

if [ "$PY_MAJOR" -lt 3 ] || { [ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -lt 10 ]; }; then
    echo "  [ERROR] Python 3.10+ is required. Found Python $PY_VER ($PYTHON_BIN)."
    exit 1
fi

echo "  Python   : Python $PY_VER ($PYTHON_BIN)"

# ------------------------------------------------------------------------------
# 2. Virtual Environment Setup
# ------------------------------------------------------------------------------
echo "[2/5] Preparing Python virtual environment..."

VENV_DIR="${VENV_DIR:-}"
if [ -z "$VENV_DIR" ]; then
    if [ -d "$SCRIPT_DIR/.venv" ]; then
        VENV_DIR="$SCRIPT_DIR/.venv"
    elif [ -d "$SCRIPT_DIR/.venv-trial" ]; then
        VENV_DIR="$SCRIPT_DIR/.venv-trial"
    else
        VENV_DIR="$SCRIPT_DIR/.venv"
    fi
fi

if [ ! -d "$VENV_DIR" ]; then
    echo "  Creating virtual environment in $VENV_DIR..."
    "$PYTHON_BIN" -m venv "$VENV_DIR"
else
    echo "  Using existing virtual environment in $VENV_DIR."
fi

# Activate virtual environment
# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

# ------------------------------------------------------------------------------
# 3. Core Dependencies Installation
# ------------------------------------------------------------------------------
echo "[3/5] Installing core dependencies (requirements.txt)..."

if pip install --timeout 30 --retries 2 -r requirements.txt --quiet; then
    echo "  [✓] Core runtime packages installed successfully."
    for _flag in "$@"; do
        case "$_flag" in
            --with-training|--with-all)
                echo "  Installing optional training & document packages (requirements-training.txt)..."
                pip install --timeout 30 --retries 2 -r requirements-training.txt --quiet
                ;;
            --with-docs)
                echo "  Installing optional document conversion package (markitdown)..."
                pip install --timeout 30 --retries 2 pypdf markitdown --quiet
                ;;
        esac
    done
else
    echo "  [ERROR] Failed to install core dependencies from requirements.txt." >&2
    echo "          Check your network connection or package build errors above and re-run ./setup.sh." >&2
    exit 1
fi

# ------------------------------------------------------------------------------
# 4. Core Directories, Security & Microkernel Bootstrap
# ------------------------------------------------------------------------------
echo "[4/5] Bootstrapping microkernel, directories, and basic tools..."

python scripts/setup_core.py

# ------------------------------------------------------------------------------
# 5. LLM Engine Check (llama.cpp)
# ------------------------------------------------------------------------------
echo "[5/5] Checking local inference engine (llama-server)..."

LLAMA_BIN=""
if command -v llama-server >/dev/null 2>&1; then
    LLAMA_BIN="$(command -v llama-server)"
elif [ -x "/usr/local/bin/llama-server" ]; then
    LLAMA_BIN="/usr/local/bin/llama-server"
elif [ -x "$HOME/llama.cpp/build/bin/llama-server" ]; then
    LLAMA_BIN="$HOME/llama.cpp/build/bin/llama-server"
elif [ -x "$HOME/Project/llama.cpp/build/bin/llama-server" ]; then
    LLAMA_BIN="$HOME/Project/llama.cpp/build/bin/llama-server"
fi

if [ -n "$LLAMA_BIN" ]; then
    echo "  [✓] llama-server found: $LLAMA_BIN"
else
    echo "  [i] llama-server was not detected in standard paths."
    echo "      Deterministic tools, RAG, memory, and calculator work 100% without it."
    echo "      For full local LLM chat, install llama.cpp:"
    echo "        git clone https://github.com/ggml-org/llama.cpp"
    echo "        cmake -B llama.cpp/build llama.cpp && cmake --build llama.cpp/build -j"
fi

# Check for GGUF model file
MODEL_COUNT="$(find models . -maxdepth 1 -name "*.gguf" 2>/dev/null | wc -l)"
if [ "$MODEL_COUNT" -gt 0 ]; then
    echo "  [✓] Local GGUF model(s) detected in models/ directory."
else
    echo "  [i] No .gguf model detected yet in models/."
    echo "      Recommended: Download Qwen2.5-7B or 3B GGUF into models/:"
    echo "      e.g. huggingface-cli download Qwen/Qwen2.5-7B-Instruct-GGUF qwen2.5-7b-instruct-q4_k_m.gguf --local-dir models"
fi

echo
echo "=========================================================="
echo "          Baxx Core Setup Completed Successfully!         "
echo "=========================================================="
echo
echo "Built-in Tools Ready (0-LLM fast path):"
echo "  • Calculator    : 25 * 37"
echo "  • Date & Time   : current time, today's date"
echo "  • Memory        : remember <fact>, /memory, forget <fact>"
echo "  • Hardware Facts: ESP32, STM32, LoRa specs"
echo "  • Obsidian Notes: /obsidian [list|read|write|daily|search]"
echo "  • Local RAG DB  : /rag [status|index|query]"
echo
VENV_REL="${VENV_DIR#"$SCRIPT_DIR"/}"
echo "To start Baxx:"
echo "  source $VENV_REL/bin/activate"
echo "  python baxx.py"
echo
echo "Or use the portable interactive launcher:"
echo "  ./scripts/baxx-run"
echo "=========================================================="
