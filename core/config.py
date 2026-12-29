from core.output import emit
import os
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
# Prevent sentence-transformers from reaching HuggingFace Hub;
# all models are cached locally under ~/.cache/huggingface/hub/
os.environ.setdefault("HF_HUB_OFFLINE", "1")

from pathlib import Path


# --------------------------------------------------
# Baxx v3 paths
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent

CORE_DIR = BASE_DIR / "core"
TOOLS_DIR = BASE_DIR / "tools"
PROMPTS_DIR = BASE_DIR / "prompts"

MEMORY_FILE = Path(os.environ.get("BAXX_MEMORY_FILE", str(BASE_DIR / "memory.json")))
PERMISSIONS_FILE = Path(os.environ.get("BAXX_PERMISSIONS_FILE", str(BASE_DIR / "permissions.json")))
SYSTEM_PROMPT_FILE = PROMPTS_DIR / "system.txt"


# --------------------------------------------------
# LLM configuration
# --------------------------------------------------

LLM_SERVER_URL = "http://127.0.0.1:8080"

LLM_COMPLETION_ENDPOINT = f"{LLM_SERVER_URL}/completion"

# Sized so multi-file coding/repair prompts fit without truncating.
CONTEXT_SIZE = 6144

# Maximum generated tokens for a normal response.
MAX_TOKENS = 256

# Sampling
TEMPERATURE = 0.0
TOP_P = 0.9
TOP_K = 40

# Request timeout in seconds.
LLM_TIMEOUT = 240


# --------------------------------------------------
# Application configuration
# --------------------------------------------------

APP_NAME = "Baxx"
APP_VERSION = "5.0.0"

DEBUG = True


# --------------------------------------------------
# Memory configuration
# --------------------------------------------------

MEMORY_ENABLED = True


# --------------------------------------------------
# Telemetry configuration
# --------------------------------------------------

TELEMETRY_ENABLED = True


def validate():
    """
    Validate basic Baxx configuration.
    """

    if CONTEXT_SIZE <= 0:
        raise ValueError("CONTEXT_SIZE must be greater than zero")

    if MAX_TOKENS <= 0:
        raise ValueError("MAX_TOKENS must be greater than zero")

    if not 0 <= TEMPERATURE:
        raise ValueError("TEMPERATURE cannot be negative")

    if not 0 < TOP_P <= 1:
        raise ValueError("TOP_P must be between 0 and 1")

    if TOP_K <= 0:
        raise ValueError("TOP_K must be greater than zero")

    if LLM_TIMEOUT <= 0:
        raise ValueError("LLM_TIMEOUT must be greater than zero")


if __name__ == "__main__":
    validate()

    emit(f"{APP_NAME} v{APP_VERSION}")
    emit(f"Base directory : {BASE_DIR}")
    emit(f"LLM server     : {LLM_SERVER_URL}")
    emit(f"Context size   : {CONTEXT_SIZE}")
    emit(f"Max tokens     : {MAX_TOKENS}")
    emit(f"Memory         : {MEMORY_ENABLED}")
    emit(f"Telemetry      : {TELEMETRY_ENABLED}")
