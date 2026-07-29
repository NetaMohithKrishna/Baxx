#!/usr/bin/env bash
set -e

echo "====================================="
echo "      Baxx Upgrade to V2"
echo "====================================="

echo "Fetching latest updates..."
git fetch origin

echo "Switching to v2 branch..."
git checkout v2

echo "Updating to the latest v2 commit..."
git pull origin v2

echo
echo "====================================="
echo "Upgrade complete!"
echo
echo "Run Baxx with:"
echo "  source .venv/bin/activate"
echo "  python3 baxx.py"
echo "====================================="
