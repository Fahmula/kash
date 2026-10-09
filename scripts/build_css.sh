#!/usr/bin/env sh
# Build Kash's CSS from the templates: Tailwind, then the trimmed DaisyUI.
#
#   ./scripts/build_css.sh           one-off minified build
#   ./scripts/build_css.sh --watch   rebuild Tailwind on every template change
#
# Uses the standalone Tailwind CLI (no Node/npm needed). It is downloaded once
# into .cache/ and pinned to TAILWIND_VERSION; DaisyUI's full.css likewise
# (scripts/trim_daisyui.py, pinned to DAISYUI_VERSION).
set -eu

TAILWIND_VERSION="v3.4.17"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CACHE="$ROOT/.cache"

case "$(uname -s)" in
  Linux) os="linux" ;;
  Darwin) os="macos" ;;
  MINGW* | MSYS* | CYGWIN*) os="windows" ;;
  *) echo "Unsupported OS: $(uname -s)" >&2; exit 1 ;;
esac
case "$(uname -m)" in
  x86_64 | amd64) arch="x64" ;;
  arm64 | aarch64) arch="arm64" ;;
  armv7l) arch="armv7" ;;
  *) echo "Unsupported CPU: $(uname -m)" >&2; exit 1 ;;
esac
ext=""
[ "$os" = "windows" ] && ext=".exe"

BIN="$CACHE/tailwindcss-$TAILWIND_VERSION-$os-$arch$ext"
if [ ! -x "$BIN" ]; then
  mkdir -p "$CACHE"
  url="https://github.com/tailwindlabs/tailwindcss/releases/download/$TAILWIND_VERSION/tailwindcss-$os-$arch$ext"
  echo "Downloading Tailwind CLI $TAILWIND_VERSION ($os-$arch)..."
  curl -fsSL -o "$BIN.tmp" "$url"
  chmod +x "$BIN.tmp"
  mv "$BIN.tmp" "$BIN"
fi

cd "$ROOT"
if [ "${1:-}" = "--watch" ]; then
  exec "$BIN" -c tailwind.config.js -i src/kash/web/styles/tailwind.css \
    -o src/kash/web/static/css/tailwind.min.css --watch
fi
"$BIN" -c tailwind.config.js -i src/kash/web/styles/tailwind.css \
  -o src/kash/web/static/css/tailwind.min.css --minify
echo "Built src/kash/web/static/css/tailwind.min.css"

# DaisyUI: only the components and themes the templates use (needs Python, no packages)
python3 scripts/trim_daisyui.py
