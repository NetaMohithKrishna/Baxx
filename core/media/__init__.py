"""Local media, OCR, and vision-language helpers for Baxx."""

from .vision import (
    IMAGE_EXTENSIONS,
    describe_image_with_vision,
    detect_ocr_backend,
    find_mmproj_file,
    find_vision_model,
    ocr_image_file,
    render_pdf_pages_to_png,
    save_chat_image,
    vision_status,
)

__all__ = [
    "IMAGE_EXTENSIONS",
    "describe_image_with_vision",
    "detect_ocr_backend",
    "find_mmproj_file",
    "find_vision_model",
    "ocr_image_file",
    "render_pdf_pages_to_png",
    "save_chat_image",
    "vision_status",
]
