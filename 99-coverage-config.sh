#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Ryan Close
#
# nginx startup hook (run by docker-compose.yml before the stock nginx entrypoint).
# Writes /usr/share/nginx/html/config.js from environment variables so the
# map center, zoom, and title can be set in .env without editing HTML.
set -eu

out="/usr/share/nginx/html/config.js"

title="${SITE_TITLE:-Mesh Coverage Visualizer}"
lat="${MAP_CENTER_LAT:-39.8283}"
lon="${MAP_CENTER_LON:--98.5795}"
zoom="${MAP_ZOOM:-4}"

is_number() {
  case "$1" in
    ''|*[!0-9.-]*) return 1 ;;
    *) return 0 ;;
  esac
}

is_number "$lat"  || { echo "mesh-coverage: invalid MAP_CENTER_LAT, using default" >&2; lat="39.8283"; }
is_number "$lon"  || { echo "mesh-coverage: invalid MAP_CENTER_LON, using default" >&2; lon="-98.5795"; }
is_number "$zoom" || { echo "mesh-coverage: invalid MAP_ZOOM, using default" >&2; zoom="4"; }

# Escape the title for a JavaScript string literal (backslash, quotes, <, >).
safe_title=$(printf '%s' "$title" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e "s/'/\\\\'/g" -e 's/</\\u003c/g' -e 's/>/\\u003e/g' | tr -d '\r\n')

cat > "$out" <<JS
window.COVERAGE_CONFIG = { title: "${safe_title}", centerLat: ${lat}, centerLon: ${lon}, zoom: ${zoom} };
JS
echo "mesh-coverage: wrote $out"
