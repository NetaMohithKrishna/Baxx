from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def best_device(
    preferred: str = "auto",
) -> str:
    """
    Return a PyTorch-compatible device string.
    """

    try:
        import torch
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
        return "cpu"

    preferred = preferred.lower()

    if preferred == "cpu":
        return "cpu"

    try:
        if preferred in {"auto", "cuda", "rocm"}:
            if torch.cuda.is_available():
                return "cuda"
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
        logger.debug("Fallback skipped in core/compute/backends/pytorch.py: %s", exc)

    try:
        if preferred in {"auto", "xpu"}:
            xpu = getattr(
                torch,
                "xpu",
                None,
            )

            if (
                xpu is not None
                and xpu.is_available()
            ):
                return "xpu"
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
        logger.debug("Fallback skipped in core/compute/backends/pytorch.py: %s", exc)

    try:
        if preferred in {"auto", "metal"}:
            mps = getattr(
                torch.backends,
                "mps",
                None,
            )

            if (
                mps is not None
                and mps.is_available()
            ):
                return "mps"
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
        logger.debug("Fallback skipped in core/compute/backends/pytorch.py: %s", exc)

    return "cpu"
