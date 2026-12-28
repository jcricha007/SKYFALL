#!/usr/bin/env bash
set -euo pipefail
# Run inside WSL/Linux; all generated dependencies and evidence stay under redpoint.
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
viewer_host="${1:-127.0.0.1}"
speedup="${2:-1}"
venv="$root/.runtime/dummy-venv"
if [ ! -x "$venv/bin/python" ]; then python3 -m venv "$venv"; fi
python="$venv/bin/python"
"$python" -m pip install '.[flight]'
"$python" -m redpoint.fetch_sitl --output "$root/.runtime/dummy-sitl"
run="$root/.runs/dummy-$(date -u +%Y%m%dT%H%M%S)-$$"
"$python" -m redpoint.dummy --executable "$root/.runtime/dummy-sitl/arduplane" \
  --defaults "$root/.runtime/dummy-sitl/plane-jsbsim.parm" --output "$run" \
  --viewer-host "$viewer_host" --speedup "$speedup" --timeout 600
"$python" -m redpoint inspect "$run"
echo "Evidence and replay recording: $run"
