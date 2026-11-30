"""Baxx Core Setup & Bootstrapping Script.

Initializes directories, permissions, environment files, and microkernel
basic tools for a new installation without test dependencies.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))


def init_directories() -> None:
    """Ensure all required core directories exist with secure permissions."""
    dirs = [
        BASE_DIR / "data",
        BASE_DIR / "data" / "vault",
        BASE_DIR / "data" / "rag",
        BASE_DIR / "data" / "integrations",
        BASE_DIR / "data" / "activation",
        BASE_DIR / "data" / "resources",
        BASE_DIR / "data" / "providers",
        BASE_DIR / "workspace" / "aider",
        BASE_DIR / "models",
    ]
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    print("  [✓] Core directories initialized (data/, data/vault, data/rag, models/)")


def init_config_files() -> None:
    """Initialize permissions.json and .env from templates if not present."""
    # 1. permissions.json
    perm_file = BASE_DIR / "permissions.json"
    if not perm_file.exists():
        default_perm = (
            '{\n'
            '  "version": 1,\n'
            '  "default_policy": "deny",\n'
            '  "tools": {},\n'
            '  "capabilities": {}\n'
            '}\n'
        )
        perm_file.write_text(default_perm, encoding="utf-8")
    try:
        os.chmod(perm_file, 0o600)
    except OSError:
        pass

    # 2. .env
    env_file = BASE_DIR / ".env"
    env_example = BASE_DIR / ".env.example"
    if not env_file.exists() and env_example.exists():
        shutil.copy(env_example, env_file)
        try:
            os.chmod(env_file, 0o600)
        except OSError:
            pass
        print("  [✓] Created .env from .env.example")
    elif env_file.exists():
        try:
            os.chmod(env_file, 0o600)
        except OSError:
            pass
        print("  [✓] Existing .env preserved with 0600 permissions")
    print("  [✓] Security policies initialized (permissions.json: 0600)")


def register_basic_tools() -> None:
    """Register core built-in tools into microkernel registry."""
    print("  [*] Registering built-in tools in microkernel FSM...")
    try:
        from scripts.register_builtins import main as run_register
        rc = run_register()
        if rc == 0:
            print("  [✓] Basic tools integrated: calculator, date_time, memory, facts, obsidian, rag")
        else:
            print("  [!] Warning: tool registration returned non-zero code:", rc)
    except Exception as exc:
        print("  [!] Tool registration note:", exc)


def check_hardware() -> None:
    """Inspect accelerator and report compute strategy."""
    try:
        from core.compute import ComputeManager, ComputeRequest, TaskKind
        mgr = ComputeManager()
        plan = mgr.plan(ComputeRequest(kind=TaskKind.LLM, preferred_accelerator="auto"))
        print(f"  [✓] Compute Plan: backend={plan.backend} accelerator={plan.accelerator} (CUDA/GPU first)")
    except Exception as exc:
        print(f"  [i] Hardware check fallback: CPU mode ({exc})")


def smoke_test() -> bool:
    """Perform a fast dry-run initialization check."""
    try:
        from baxx import Baxx
        b = Baxx()
        assert b is not None
        print("  [✓] Baxx runtime dry-run initialization passed.")
        return True
    except Exception as exc:
        print("  [!] Smoke test warning:", exc)
        return False


def main() -> int:
    print()
    print("=== Initializing Baxx Core Environment ===")
    init_directories()
    init_config_files()
    register_basic_tools()
    check_hardware()
    ok = smoke_test()
    print("==========================================")
    print()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
