"""Download all models used by Baxx. Run once after install.

Usage:
    ./.venv-trial/bin/python scripts/warmup_models.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sentence_transformers import CrossEncoder, SentenceTransformer

EMBEDDING = "sentence-transformers/all-MiniLM-L6-v2"
NLI = "cross-encoder/nli-MiniLM2-L6-H768"

print(f"Downloading embedding model: {EMBEDDING}")
SentenceTransformer(EMBEDDING, device="cpu")
print(f"  ✓ cached")

print(f"Downloading NLI model: {NLI}")
CrossEncoder(NLI, device="cpu")
print(f"  ✓ cached")

print("\nAll models cached. Deep research first call will not block on download.")
