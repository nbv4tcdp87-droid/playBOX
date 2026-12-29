#!/usr/bin/env bash
# Run the setup web page on this computer for testing, without a Raspberry Pi.
#
# All of its data (settings, NFC cards, downloads, listening progress) is kept in a separate
# folder, ~/playbox-dev by default, so nothing in your real home folder is touched. The page only
# listens on this computer (127.0.0.1): it has no password, so it is not exposed to your network.
#
#   bash scripts/dev-web.sh              then open http://localhost:47831
#   PLAYBOX_DEV_DIR=/some/folder bash scripts/dev-web.sh
#
# The Wi-Fi card reports that NetworkManager is missing, and Reboot / Shut Down do nothing here;
# everything else (Hours, Cards, Offline, Battery, Settings, Setup login) works.
set -euo pipefail

cd "$(dirname "$0")/.."

dev_dir="${PLAYBOX_DEV_DIR:-$HOME/playbox-dev}"
mkdir -p "$dev_dir/home" "$dev_dir/config" "$dev_dir/state" "$dev_dir/media"

export HOME="$dev_dir/home"
export PLAYBOX_CONFIG_DIR="$dev_dir/config"
export PLAYBOX_STATE_DIR="$dev_dir/state"
export PLAYBOX_MEDIA_DIR="$dev_dir/media"
export PYTHONUNBUFFERED=1

echo "Setup page: http://localhost:47831   (data in $dev_dir; press Ctrl-C to stop)"
exec python3 -c "from playbox.setup_server import run_setup_server; run_setup_server('127.0.0.1')"
