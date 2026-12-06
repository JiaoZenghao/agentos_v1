#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export UV_CACHE_DIR="${UV_CACHE_DIR:-$PWD/.data/uv-cache}"
export npm_config_cache="${npm_config_cache:-$PWD/.data/npm-cache}"
mkdir -p "$UV_CACHE_DIR" .data/tessdata
export UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-$PWD/.data/uv-python}"
uv python install --no-bin
uv sync --locked --managed-python
command -v tesseract >/dev/null
command -v ffmpeg >/dev/null || { echo "Install FFmpeg with libx264 for storyboard rendering." >&2; exit 1; }
base=https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/87416418657359cb625c412a48b6e1d6d41c29bd
for lang in chi_sim eng; do
  case "$lang" in
    chi_sim) sum=a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730 ;;
    eng) sum=7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2 ;;
  esac
  path=".data/tessdata/$lang.traineddata"
  if [[ ! -f "$path" ]] || ! echo "$sum  $path" | sha256sum --check --status; then
    curl --fail --silent --show-error --location "$base/$lang.traineddata" -o "$path.tmp"
    echo "$sum  $path.tmp" | sha256sum --check
    mv "$path.tmp" "$path"
  fi
done
cd web
npm ci --engine-strict --no-audit --no-fund
