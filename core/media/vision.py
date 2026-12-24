"""Local Vision-Language (Qwen2.5-VL / --mmproj) and OCR media helpers for Baxx."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

from core.config import BASE_DIR, LLM_SERVER_URL

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".gif"})


def find_vision_model(models_dir: Path | None = None) -> Path | None:
    """Locate a local vision-language GGUF (excluding mmproj files)."""
    env_p = os.environ.get("BAXX_VISION_MODEL", "").strip()
    if env_p:
        p = Path(env_p)
        if p.is_file():
            return p
    root = Path(models_dir) if models_dir else (BASE_DIR / "models")
    if not root.is_dir():
        return None
    for pat in ("*VL*.gguf", "*vl*.gguf", "*vision*.gguf", "*SmolVLM*.gguf", "*llava*.gguf"):
        for cand in sorted(root.glob(pat)):
            low = cand.name.lower()
            if "mmproj" in low:
                continue
            if cand.is_file() and cand.stat().st_size > 1024 * 1024:
                return cand
    return None


def find_mmproj_file(models_dir: Path | None = None) -> Path | None:
    """Locate a matching multimodal projector (`mmproj-*.gguf`) file."""
    env_p = os.environ.get("BAXX_VISION_MMPROJ", "").strip()
    if env_p:
        p = Path(env_p)
        if p.is_file():
            return p
    root = Path(models_dir) if models_dir else (BASE_DIR / "models")
    if not root.is_dir():
        return None
    for cand in sorted(root.glob("*mmproj*.gguf")):
        if cand.is_file() and cand.stat().st_size > 1024 * 1024:
            return cand
    return None


def detect_ocr_backend() -> str | None:
    """Return installed local OCR backend name, if any."""
    if shutil.which("tesseract"):
        return "tesseract"
    try:
        import pytesseract  # type: ignore  # noqa: F401
        return "pytesseract"
    except ImportError:
        pass
    try:
        import rapidocr_onnxruntime  # type: ignore  # noqa: F401
        return "rapidocr"
    except ImportError:
        pass
    return None


def vision_status(models_dir: Path | None = None) -> dict[str, Any]:
    """Report readiness of local OCR, PDF rendering, and Vision-Language model."""
    vmodel = find_vision_model(models_dir)
    mmproj = find_mmproj_file(models_dir)
    ocr = detect_ocr_backend()
    return {
        "vision_available": bool(vmodel and mmproj),
        "vision_model": str(vmodel) if vmodel else None,
        "mmproj": str(mmproj) if mmproj else None,
        "ocr_backend": ocr,
        "tesseract_installed": shutil.which("tesseract") is not None,
        "pdftoppm_installed": shutil.which("pdftoppm") is not None,
    }


def _safe_filename(name: str, fallback: str = "upload.png") -> str:
    base = Path(str(name or fallback).replace("\\", "/")).name
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return clean or fallback


def save_chat_image(
    raw_bytes: bytes,
    filename: str,
    attachments_dir: Path,
    chat_id: str = "",
) -> Path:
    """Persist an uploaded image under an account/chat-isolated folder with 0600 permissions."""
    cid_safe = re.sub(r"[^A-Za-z0-9_-]+", "_", str(chat_id or "default").strip()) or "default"
    folder = Path(attachments_dir) / f"chat_{cid_safe}"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    target = folder / _safe_filename(filename, "image.png")
    target.write_bytes(raw_bytes)
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return target


def ocr_image_file(image_path: str | Path) -> str:
    """Extract text from an image using local OCR (tesseract CLI / pytesseract / rapidocr) if installed."""
    p = Path(image_path)
    if not p.is_file():
        return ""
    if shutil.which("tesseract"):
        try:
            res = subprocess.run(
                ["tesseract", str(p), "stdout", "--psm", "6"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if res.returncode == 0:
                return (res.stdout or "").strip()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in core/media/vision.py: %s", exc)
    try:
        import pytesseract  # type: ignore
        from PIL import Image
        return str(pytesseract.image_to_string(Image.open(p)) or "").strip()
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
        logger.debug("Fallback skipped in core/media/vision.py: %s", exc)
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
        engine = RapidOCR()
        result, _ = engine(str(p))
        if result:
            return "\n".join(str(item[1]).strip() for item in result if len(item) >= 2 and item[1]).strip()
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
        logger.debug("Fallback skipped in core/media/vision.py: %s", exc)
    return ""


def render_pdf_pages_to_png(pdf_bytes: bytes, *, max_pages: int = 8, dpi: int = 150) -> tuple[tempfile.TemporaryDirectory[str] | None, list[Path]]:
    """Render up to `max_pages` of a PDF to temporary PNG files using `pdftoppm`."""
    if not shutil.which("pdftoppm"):
        return None, []
    tmp_dir = tempfile.TemporaryDirectory(prefix="baxx_pdf_pages_")
    pdf_path = Path(tmp_dir.name) / "input.pdf"
    pdf_path.write_bytes(pdf_bytes)
    out_prefix = Path(tmp_dir.name) / "page"
    try:
        subprocess.run(
            ["pdftoppm", "-png", "-r", str(int(dpi)), "-f", "1", "-l", str(int(max_pages)), str(pdf_path), str(out_prefix)],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
        tmp_dir.cleanup()
        return None, []
    pages = sorted(Path(tmp_dir.name).glob("page-*.png"))
    if not pages:
        tmp_dir.cleanup()
        return None, []
    return tmp_dir, pages


def _guess_mime(path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(path))
    if mime and mime.startswith("image/"):
        return mime
    ext = path.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        return "image/jpeg"
    if ext == ".webp":
        return "image/webp"
    if ext == ".gif":
        return "image/gif"
    return "image/png"


def describe_image_with_vision(
    image_path: str | Path,
    *,
    prompt: str = (
        "Describe this image thoroughly and accurately: transcribe all visible text, tables, labels, "
        "numbers, code, diagrams, or chart values clearly. Do not guess illegible text."
    ),
    runtime: Any = None,
    server_url: str = LLM_SERVER_URL,
    max_tokens: int = 768,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Analyze an image using a local vision-language GGUF + `--mmproj` via llama-server."""
    p = Path(image_path)
    if not p.is_file():
        return {"ok": False, "text": "", "error": "Image file not found."}
    vmodel = find_vision_model()
    mmproj = find_mmproj_file()
    if not vmodel or not mmproj:
        return {"ok": False, "text": "", "error": "Vision model or mmproj file not found in models/."}

    swapped = False
    try:
        if runtime is not None and hasattr(runtime, "switch_to_vision_model"):
            swapped = bool(runtime.switch_to_vision_model(slots=1))
            if not swapped:
                return {"ok": False, "text": "", "error": "Could not start local vision model runtime."}
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        mime = _guess_mime(p)
        payload = {
            "model": "baxx-local-vision",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    ],
                }
            ],
            "max_tokens": max(128, min(1536, int(max_tokens))),
            "temperature": 0.1,
        }
        req = urllib.request.Request(
            f"{server_url.rstrip('/')}/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        choices = data.get("choices") or []
        text = ""
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            text = str(msg.get("content") or "").strip()
        if not text:
            return {"ok": False, "text": "", "error": "Vision model returned empty description."}
        return {"ok": True, "text": text, "model": vmodel.name, "mmproj": mmproj.name}
    except Exception as exc:
        return {"ok": False, "text": "", "error": str(exc)}
    finally:
        if swapped and runtime is not None and hasattr(runtime, "restore_primary_model"):
            try:
                runtime.restore_primary_model()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/media/vision.py: %s", exc)
