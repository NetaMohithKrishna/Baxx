from __future__ import annotations


def best_device(
    preferred: str = "auto",
) -> str:
    """
    Return a PyTorch-compatible device string.
    """

    try:
        import torch
    except Exception:
        return "cpu"

    preferred = preferred.lower()

    if preferred == "cpu":
        return "cpu"

    try:
        if preferred in {"auto", "cuda", "rocm"}:
            if torch.cuda.is_available():
                return "cuda"
    except Exception:
        pass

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
    except Exception:
        pass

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
    except Exception:
        pass

    return "cpu"
