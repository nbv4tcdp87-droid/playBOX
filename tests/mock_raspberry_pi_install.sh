#!/usr/bin/env bash
set -euo pipefail

# With no argument both parts run at the same time, each with a pretend Pi of its own; "main" or "options" runs just one.
PART="${1:-all}"
if [[ "$PART" == "all" ]]; then
  bash "$0" options &
  options_pid=$!
  status=0
  bash "$0" main || status=1
  wait "$options_pid" || status=1
  exit "$status"
fi

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MOCK_WORKSPACE="$(mktemp -d)"
MOCK_PI_ROOT="${MOCK_WORKSPACE}/raspberry-pi-os-lite"
MOCK_BIN="${MOCK_WORKSPACE}/bin"
MOCK_INSTALL_LOG="${MOCK_WORKSPACE}/commands.log"
SERVICE_USER=kiosk
# Not the default folder name: the media folders (playbox-media ...) must not follow a custom code folder.
INSTALL_DIR="${MOCK_PI_ROOT}/home/${SERVICE_USER}/app"
BOOT_CONFIG="${MOCK_PI_ROOT}/boot/firmware/config.txt"

cleanup() {
  if [[ "${KEEP_MOCK_INSTALL:-0}" == "1" ]]; then
    printf 'Mock filesystem retained at %s\n' "$MOCK_WORKSPACE"
    return
  fi
  rm -rf "$MOCK_WORKSPACE"
}
trap cleanup EXIT

fail() {
  printf 'Mock install failed: %s\n' "$*" >&2
  exit 1
}

assert_file() {
  [[ -f "$1" ]] || fail "missing file $1"
}

assert_contains() {
  grep -Fq "$2" "$1" || fail "$1 does not contain: $2"
}

assert_line_once() {
  local count
  count="$(grep -Fxc "$2" "$1" || true)"
  [[ "$count" == "1" ]] || fail "expected one '$2' line in $1, found $count"
}

mkdir -p "$MOCK_BIN" "$(dirname "$BOOT_CONFIG")"
printf 'dtparam=audio=on\n' >"$BOOT_CONFIG"
: >"$MOCK_INSTALL_LOG"

for command in sudo apt-get raspi-config pip3 systemctl usermod groupmod nmcli chown adduser id getent git install sed tee; do
  ln -s "$PROJECT_ROOT/tests/fixtures/mock-install-command" "$MOCK_BIN/$command"
done

export MOCK_PI_ROOT MOCK_INSTALL_LOG
export MOCK_PROJECT_SOURCE="$PROJECT_ROOT"
export PATH="$MOCK_BIN:$PATH"
export PLAYBOX_REPO_URL="$PROJECT_ROOT"
export PLAYBOX_INSTALL_USER="$SERVICE_USER"
export PLAYBOX_ROOT_PREFIX="$MOCK_PI_ROOT"
export PLAYBOX_INSTALL_DIR="$INSTALL_DIR"
export PLAYBOX_BOOT_CONFIG="$BOOT_CONFIG"
export PYTHONPYCACHEPREFIX="${MOCK_WORKSPACE}/pycache"

run_installer() {
  bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot
}

if [[ "$PART" == "options" ]]; then
NFC_BUS_CONFIG="${MOCK_WORKSPACE}/nfc-bus-config.txt"
printf 'dtparam=audio=on\n' >"$NFC_BUS_CONFIG"
for _ in 1 2; do
  PLAYBOX_BOOT_CONFIG="$NFC_BUS_CONFIG" bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --nfc-own-bus >/dev/null 2>&1
done
assert_line_once "$NFC_BUS_CONFIG" "dtoverlay=i2c-gpio,bus=3,i2c_gpio_sda=22,i2c_gpio_scl=27"
assert_line_once "$NFC_BUS_CONFIG" "gpio=22,27=ip,pu"
if PLAYBOX_BOOT_CONFIG="$NFC_BUS_CONFIG" bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --nfc-own-bus --real-off >/dev/null 2>&1; then
  fail "--nfc-own-bus and --real-off must be refused together"
fi

# So is the power board, which brings the reader's own bus with it.
if grep -q "gpio=14" "$NFC_BUS_CONFIG"; then
  fail "GPIO14 must not be driven without --witty-pi"
fi
WITTY_CONFIG="${MOCK_WORKSPACE}/witty-config.txt"
printf 'dtparam=audio=on\n#enable_uart=1\n' >"$WITTY_CONFIG"
for run in 1 2; do
  [[ "$run" == 1 ]] || printf 'enable_uart=1\n' >>"$WITTY_CONFIG"
  PLAYBOX_BOOT_CONFIG="$WITTY_CONFIG" bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --witty-pi >"${MOCK_WORKSPACE}/witty-${run}.out" 2>&1
done
assert_line_once "$WITTY_CONFIG" "gpio=14=op,dh"
assert_line_once "$WITTY_CONFIG" "dtoverlay=i2c-gpio,bus=3,i2c_gpio_sda=22,i2c_gpio_scl=27"
if grep -q "The serial port is on" "${MOCK_WORKSPACE}/witty-1.out"; then
  fail "a commented-out serial port line must not give a warning"
fi
assert_contains "${MOCK_WORKSPACE}/witty-2.out" "The serial port is on"
if PLAYBOX_BOOT_CONFIG="$WITTY_CONFIG" bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --witty-pi --real-off >/dev/null 2>&1; then
  fail "--witty-pi and --real-off must be refused together"
fi
printf 'Mock install options passed.\n'
exit 0
fi

run_installer
run_installer

assert_line_once "$BOOT_CONFIG" "#dtparam=audio=on"
assert_line_once "$BOOT_CONFIG" "dtparam=spi=on"
assert_line_once "$BOOT_CONFIG" "dtoverlay=max98357a"
assert_line_once "$BOOT_CONFIG" "dtoverlay=i2s-mmap"
assert_line_once "$BOOT_CONFIG" "dtparam=i2c_arm=on"
assert_line_once "$BOOT_CONFIG" "dtparam=i2c_arm_baudrate=10000"

# The real power-off is opt-in: without the Pololu switch wired, gpio-poweroff would leave a power-off unfinished.
if grep -q "gpio-poweroff" "$BOOT_CONFIG"; then
  fail "gpio-poweroff must not be added without --real-off"
fi
bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --real-off >"${MOCK_WORKSPACE}/real-off.out" 2>&1
bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --real-off >/dev/null 2>&1
assert_line_once "$BOOT_CONFIG" "dtoverlay=gpio-poweroff,gpiopin=27"
assert_contains "${MOCK_WORKSPACE}/real-off.out" "Real power-off is on from the next boot"
# a plain run afterwards leaves it as it is
run_installer
assert_line_once "$BOOT_CONFIG" "dtoverlay=gpio-poweroff,gpiopin=27"
# an owner's own gpio-poweroff line is never doubled or changed, and gets a warning when it is not on GPIO27
REAL_OFF_OTHER_CONFIG="${MOCK_WORKSPACE}/real-off-other-config.txt"
printf 'dtparam=audio=on\ndtoverlay=gpio-poweroff,gpiopin=22\n' >"$REAL_OFF_OTHER_CONFIG"
PLAYBOX_BOOT_CONFIG="$REAL_OFF_OTHER_CONFIG" bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --real-off >"${MOCK_WORKSPACE}/real-off-other.out" 2>&1
assert_line_once "$REAL_OFF_OTHER_CONFIG" "dtoverlay=gpio-poweroff,gpiopin=22"
[[ "$(grep -c "gpio-poweroff" "$REAL_OFF_OTHER_CONFIG")" == "1" ]] || fail "an existing gpio-poweroff line was doubled"
assert_contains "${MOCK_WORKSPACE}/real-off-other.out" "does not use gpiopin=27"

# The reader's own I2C bus and the power board are opt-in too (what they do is in the "options" part above).
if grep -q "i2c-gpio\|gpio=14" "$BOOT_CONFIG"; then
  fail "i2c-gpio and gpio=14 must not be added without --nfc-own-bus or --witty-pi"
fi

assert_file "$MOCK_PI_ROOT/etc/asound.conf"
JOURNAL_CONF="$MOCK_PI_ROOT/etc/systemd/journald.conf.d/90-playbox-persistent.conf"
assert_file "$JOURNAL_CONF"
assert_line_once "$JOURNAL_CONF" "Storage=persistent"
assert_line_once "$JOURNAL_CONF" "SystemMaxUse=50M"
assert_line_once "$JOURNAL_CONF" "SystemKeepFree=1G"
assert_line_once "$JOURNAL_CONF" "SyncIntervalSec=15s"
[[ -d "$MOCK_PI_ROOT/var/log/journal" ]] || fail "the persistent journal folder was not made"
[[ ! -e "$MOCK_PI_ROOT/etc/systemd/system/playbox-boot-splash.service" ]] || fail "a boot splash service (OLED only) should not be installed"
assert_file "$MOCK_PI_ROOT/etc/systemd/system/playbox-display.service"
assert_file "$MOCK_PI_ROOT/etc/systemd/system/playbox-setup.service"
assert_file "$MOCK_PI_ROOT/etc/systemd/system/playbox-port80-forward.service"
assert_file "$MOCK_PI_ROOT/etc/systemd/system/playbox-bluetooth-unblock.service"
assert_file "$MOCK_PI_ROOT/etc/systemd/system/playbox-poweroff.path"
assert_file "$MOCK_PI_ROOT/etc/systemd/system/playbox-poweroff.service"
assert_file "$MOCK_PI_ROOT/etc/NetworkManager/dnsmasq-shared.d/playbox-captive-portal.conf"
assert_file "$MOCK_PI_ROOT/usr/local/sbin/playbox-port80-proxy"
assert_file "$MOCK_PI_ROOT/usr/local/sbin/playbox-poweroff"
assert_file "$MOCK_PI_ROOT/usr/local/sbin/playbox-bluetooth-lead"
assert_file "$MOCK_PI_ROOT/etc/sudoers.d/playbox-bluetooth"
assert_contains "$MOCK_PI_ROOT/etc/sudoers.d/playbox-bluetooth" "${SERVICE_USER} ALL=(root) NOPASSWD: /usr/local/sbin/playbox-bluetooth-lead \"\""
assert_file "$INSTALL_DIR/playbox/storage.py"

SETUP_SERVICE="$MOCK_PI_ROOT/etc/systemd/system/playbox-setup.service"
DISPLAY_SERVICE="$MOCK_PI_ROOT/etc/systemd/system/playbox-display.service"
assert_contains "$SETUP_SERVICE" "WorkingDirectory=$INSTALL_DIR"
assert_contains "$SETUP_SERVICE" "Environment=PLAYBOX_STORAGE_OWNER=${SERVICE_USER}"
assert_contains "$SETUP_SERVICE" "Environment=PLAYBOX_MEDIA_DIR=$MOCK_PI_ROOT/home/${SERVICE_USER}/playbox-media"
assert_contains "$SETUP_SERVICE" "Environment=PLAYBOX_GAMES_DIR=$MOCK_PI_ROOT/home/${SERVICE_USER}/playbox-games"
assert_contains "$SETUP_SERVICE" "Environment=PLAYBOX_VIDEOS_DIR=$MOCK_PI_ROOT/home/${SERVICE_USER}/playbox-videos"
assert_contains "$DISPLAY_SERVICE" "User=${SERVICE_USER}"
assert_contains "$DISPLAY_SERVICE" "WorkingDirectory=$INSTALL_DIR"
POWEROFF_PATH="$MOCK_PI_ROOT/etc/systemd/system/playbox-poweroff.path"
assert_contains "$POWEROFF_PATH" "PathChanged=$MOCK_PI_ROOT/home/${SERVICE_USER}/.local/state/playbox/shutdown-request"
POWEROFF_SERVICE="$MOCK_PI_ROOT/etc/systemd/system/playbox-poweroff.service"
assert_contains "$POWEROFF_SERVICE" "ExecStart=/usr/bin/python3 /usr/local/sbin/playbox-poweroff $MOCK_PI_ROOT/home/${SERVICE_USER}/.local/state/playbox/shutdown-request"

assert_contains "$MOCK_INSTALL_LOG" "apt-get update"
assert_contains "$MOCK_INSTALL_LOG" "python3-gpiozero"
assert_contains "$MOCK_INSTALL_LOG" "gstreamer1.0-libav"
assert_contains "$MOCK_INSTALL_LOG" "gstreamer1.0-tools"
assert_contains "$MOCK_INSTALL_LOG" "espeak-ng"
assert_contains "$MOCK_INSTALL_LOG" "bluez-alsa-utils"
assert_contains "$MOCK_INSTALL_LOG" "git clone --no-checkout"
assert_contains "$MOCK_INSTALL_LOG" "git -C $INSTALL_DIR checkout --detach main"
assert_contains "$MOCK_INSTALL_LOG" "git -C $INSTALL_DIR checkout --force --detach main"
assert_contains "$MOCK_INSTALL_LOG" "git -C $INSTALL_DIR fetch --tags origin"
assert_contains "$MOCK_INSTALL_LOG" "systemctl enable"
assert_contains "$MOCK_INSTALL_LOG" "playbox-display.service"
assert_contains "$MOCK_INSTALL_LOG" "systemctl enable --now bluealsa.service"
assert_contains "$MOCK_INSTALL_LOG" "systemctl enable --now playbox-poweroff.path"
assert_contains "$MOCK_INSTALL_LOG" "systemctl mask --now ModemManager.service"
assert_contains "$MOCK_INSTALL_LOG" "systemctl disable --now triggerhappy.service triggerhappy.socket"
assert_file "$MOCK_PI_ROOT/home/${SERVICE_USER}/.local/state/playbox/shutdown-request"
assert_contains "$MOCK_INSTALL_LOG" "chown -R ${SERVICE_USER}:${SERVICE_USER}"
# folders that install -d made on the way (as root) go to the service user too
assert_contains "$MOCK_INSTALL_LOG" "chown ${SERVICE_USER}:${SERVICE_USER} $MOCK_PI_ROOT/home/${SERVICE_USER}/.local/state"
assert_contains "$MOCK_INSTALL_LOG" "playbox-games/arcade"
assert_contains "$MOCK_INSTALL_LOG" "playbox-videos"

# --with-tv adds mpv, the controller bridge, the graphics groups and RetroPie's binaries (here only their commands are logged).
: >"$MOCK_INSTALL_LOG"
bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --with-tv
assert_contains "$MOCK_INSTALL_LOG" "apt-get install -y mpv python3-evdev lsb-release"
assert_contains "$MOCK_INSTALL_LOG" "usermod -aG render ${SERVICE_USER}"
assert_contains "$MOCK_INSTALL_LOG" "git clone --depth=1 https://github.com/RetroPie/RetroPie-Setup.git"
assert_contains "$MOCK_INSTALL_LOG" "/etc/sudoers.d/playbox-tv"
assert_file "$MOCK_PI_ROOT/etc/sudoers.d/playbox-tv"
assert_contains "$MOCK_PI_ROOT/etc/sudoers.d/playbox-tv" "${SERVICE_USER} ALL=(root) NOPASSWD: "
assert_contains "$MOCK_PI_ROOT/etc/sudoers.d/playbox-tv" "/usr/bin/systemctl stop playbox-setup.service"
assert_contains "$MOCK_PI_ROOT/etc/sudoers.d/playbox-tv" "/usr/bin/systemctl start playbox-port80-forward.service"

# --source-dir installs a copy of the project (unpublished code) without Git.
SOURCE_INSTALL_DIR="${MOCK_PI_ROOT}/home/${SERVICE_USER}/source-install"
PLAYBOX_INSTALL_DIR="$SOURCE_INSTALL_DIR" bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --source-dir "$PROJECT_ROOT"
assert_file "$SOURCE_INSTALL_DIR/playbox/tv_session.py"
assert_file "$SOURCE_INSTALL_DIR/scripts/install-raspberry-pi.sh"
[[ ! -e "$SOURCE_INSTALL_DIR/.git" ]] || fail "a source-dir install should not contain .git"
[[ ! -e "$SOURCE_INSTALL_DIR/hardware" ]] || fail "a source-dir install should not contain the case files"
if PLAYBOX_INSTALL_DIR="${MOCK_PI_ROOT}/home/${SERVICE_USER}/bad-source" bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --source-dir "$MOCK_WORKSPACE" >/dev/null 2>&1; then
  fail "--source-dir accepted a folder that is not the project"
fi

# With neither --source-dir nor --repo-url there is nothing to install from, and the installer must say so before it
# changes anything (there is no published copy to fall back on).
: >"$MOCK_INSTALL_LOG"
if env -u PLAYBOX_REPO_URL -u PLAYBOX_SOURCE_DIR bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot >"${MOCK_WORKSPACE}/no-source.out" 2>&1; then
  fail "the installer ran with no source for the code"
fi
assert_contains "${MOCK_WORKSPACE}/no-source.out" "where the code is"
[[ ! -s "$MOCK_INSTALL_LOG" ]] || fail "the installer changed things before checking that it had a source"

# Players installed under the old names (Chapter Player) are moved over: the old services go, the old user is renamed with
# its home, and the settings and media keep their contents under the new folder names.
LEGACY_PI="${MOCK_WORKSPACE}/legacy-pi"
make_legacy_pi() {
  local root="$1" home="$1/home/chapter" unit
  mkdir -p "$root/var/lib/mock-users" "$root/etc/systemd/system" "$root/usr/local/sbin" "$root/etc/sudoers.d" \
    "$root/etc/NetworkManager/dnsmasq-shared.d" "$root/boot/firmware"
  printf 'dtparam=audio=on\n' >"$root/boot/firmware/config.txt"
  touch "$root/var/lib/mock-users/chapter"
  for unit in audiobookshelf-player-oled.service audiobookshelf-player-setup.service audiobookshelf-player-port80-forward.service \
      audiobookshelf-player-bluetooth-unblock.service audiobookshelf-player-poweroff.path audiobookshelf-player-poweroff.service \
      audiobookshelf-player-boot-splash.service; do
    touch "$root/etc/systemd/system/$unit"
  done
  touch "$root/usr/local/sbin/audiobookshelf-player-port80-proxy" "$root/usr/local/sbin/audiobookshelf-player-poweroff" \
    "$root/etc/sudoers.d/audiobookshelf-player-tv" "$root/etc/NetworkManager/dnsmasq-shared.d/audiobookshelf-player-captive-portal.conf"
  mkdir -p "$home/audiobookshelf-player/abs_kids_player" "$home/chapter-media/Bedtime" "$home/chapter-games/nes" "$home/chapter-videos" \
    "$home/.config/abs-kids-player" "$home/.local/state/abs-kids-player"
  printf 'old code\n' >"$home/audiobookshelf-player/abs_kids_player/app.py"
  printf 'story\n' >"$home/chapter-media/Bedtime/one.mp3"
  printf 'rom\n' >"$home/chapter-games/nes/game.nes"
  printf '{"media_dir": "/home/chapter/chapter-media", "server_url": "https://books.example.com"}\n' >"$home/.config/abs-kids-player/settings.json"
  printf 'request\n' >"$home/.local/state/abs-kids-player/shutdown-request"
  printf 'old log\n' >"$home/audiobookshelf-player-oled.log"
  mkdir -p "$root/opt/retropie/configs/all"
  printf 'system_directory = "/home/chapter/RetroPie/BIOS"\nrgui_browser_directory = "/home/chapter/RetroPie/roms"\ncore_options_path = "/opt/retropie/configs/all/retroarch-core-options.cfg"\n' >"$root/opt/retropie/configs/all/retroarch.cfg"
  printf 'pi:100000:65536\nchapter:165536:65536\n' >"$root/etc/subuid"
  printf 'pi:100000:65536\nchapter:165536:65536\n' >"$root/etc/subgid"
}

make_legacy_pi "$LEGACY_PI"
: >"$MOCK_INSTALL_LOG"
(
  export MOCK_PI_ROOT="$LEGACY_PI" PLAYBOX_ROOT_PREFIX="$LEGACY_PI" PLAYBOX_BOOT_CONFIG="$LEGACY_PI/boot/firmware/config.txt"
  export PLAYBOX_INSTALL_DIR="$LEGACY_PI/home/playbox/playbox"
  unset PLAYBOX_INSTALL_USER PLAYBOX_REPO_URL
  bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --source-dir "$PROJECT_ROOT"
)
NEW_HOME="$LEGACY_PI/home/playbox"
for unit in audiobookshelf-player-oled.service audiobookshelf-player-setup.service audiobookshelf-player-port80-forward.service \
    audiobookshelf-player-bluetooth-unblock.service audiobookshelf-player-poweroff.path audiobookshelf-player-poweroff.service \
    audiobookshelf-player-boot-splash.service; do
  [[ ! -e "$LEGACY_PI/etc/systemd/system/$unit" ]] || fail "the old service $unit was not removed"
done
[[ ! -e "$LEGACY_PI/usr/local/sbin/audiobookshelf-player-port80-proxy" ]] || fail "the old port 80 forwarder was not removed"
[[ ! -e "$LEGACY_PI/usr/local/sbin/audiobookshelf-player-poweroff" ]] || fail "the old power-off helper was not removed"
[[ ! -e "$LEGACY_PI/etc/sudoers.d/audiobookshelf-player-tv" ]] || fail "the old sudo rule was not removed"
[[ ! -e "$LEGACY_PI/etc/NetworkManager/dnsmasq-shared.d/audiobookshelf-player-captive-portal.conf" ]] || fail "the old captive portal file was not removed"
assert_file "$LEGACY_PI/etc/systemd/system/playbox-display.service"
assert_file "$LEGACY_PI/etc/systemd/system/playbox-setup.service"
assert_file "$LEGACY_PI/usr/local/sbin/playbox-port80-proxy"
[[ ! -e "$LEGACY_PI/home/chapter" ]] || fail "the old home folder was not moved"
assert_file "$NEW_HOME/playbox-media/Bedtime/one.mp3"
assert_file "$NEW_HOME/playbox-games/nes/game.nes"
[[ -d "$NEW_HOME/playbox-videos" ]] || fail "the videos folder was not moved"
assert_file "$NEW_HOME/.config/playbox/settings.json"
assert_contains "$NEW_HOME/.config/playbox/settings.json" "$NEW_HOME/playbox-media"
assert_contains "$NEW_HOME/.config/playbox/settings.json" "https://books.example.com"
! grep -Fq "chapter" "$NEW_HOME/.config/playbox/settings.json" || fail "the saved settings still name the old paths"
assert_file "$NEW_HOME/.local/state/playbox/shutdown-request"
assert_contains "$NEW_HOME/.local/state/playbox/shutdown-request" "request"
assert_file "$NEW_HOME/playbox-display.log"
[[ ! -e "$NEW_HOME/audiobookshelf-player" ]] || fail "the old code folder was not removed"
[[ ! -e "$NEW_HOME/playbox/abs_kids_player" ]] || fail "the old package is still next to the new one"
assert_file "$NEW_HOME/playbox/playbox/storage.py"
assert_contains "$MOCK_INSTALL_LOG" "usermod -l playbox -d $LEGACY_PI/home/playbox -m chapter"
assert_contains "$MOCK_INSTALL_LOG" "groupmod -n playbox chapter"
assert_contains "$MOCK_INSTALL_LOG" "systemctl disable --now audiobookshelf-player-oled.service"
assert_contains "$MOCK_INSTALL_LOG" "nmcli connection delete id Chapter-Setup"
assert_contains "$LEGACY_PI/etc/systemd/system/playbox-display.service" "User=playbox"
# RetroPie's config follows the home folder, and the renamed user keeps its subordinate id ranges
assert_contains "$LEGACY_PI/opt/retropie/configs/all/retroarch.cfg" "system_directory = \"$NEW_HOME/RetroPie/BIOS\""
assert_contains "$LEGACY_PI/opt/retropie/configs/all/retroarch.cfg" "rgui_browser_directory = \"$NEW_HOME/RetroPie/roms\""
assert_contains "$LEGACY_PI/opt/retropie/configs/all/retroarch.cfg" "/opt/retropie/configs/all/retroarch-core-options.cfg"
! grep -Fq "/home/chapter" "$LEGACY_PI/opt/retropie/configs/all/retroarch.cfg" || fail "RetroPie's config still names the old home"
assert_contains "$LEGACY_PI/etc/subuid" "playbox:165536:65536"
assert_contains "$LEGACY_PI/etc/subgid" "playbox:165536:65536"
assert_contains "$LEGACY_PI/etc/subuid" "pi:100000:65536"
! grep -q "^chapter:" "$LEGACY_PI/etc/subuid" || fail "subuid still has the old user"

# If a user named playbox already exists next to the old one, nothing is renamed and the old files stay where they are.
BOTH_PI="${MOCK_WORKSPACE}/both-pi"
make_legacy_pi "$BOTH_PI"
touch "$BOTH_PI/var/lib/mock-users/playbox"
mkdir -p "$BOTH_PI/home/playbox"
(
  export MOCK_PI_ROOT="$BOTH_PI" PLAYBOX_ROOT_PREFIX="$BOTH_PI" PLAYBOX_BOOT_CONFIG="$BOTH_PI/boot/firmware/config.txt"
  export PLAYBOX_INSTALL_DIR="$BOTH_PI/home/playbox/playbox"
  unset PLAYBOX_INSTALL_USER PLAYBOX_REPO_URL
  bash "$PROJECT_ROOT/scripts/install-raspberry-pi.sh" --force --no-reboot --source-dir "$PROJECT_ROOT"
) >"${MOCK_WORKSPACE}/both.out" 2>&1
assert_contains "${MOCK_WORKSPACE}/both.out" "Both the user chapter"
assert_file "$BOTH_PI/home/chapter/chapter-media/Bedtime/one.mp3"
# nothing was moved, so RetroPie's config still (correctly) points at the old home
assert_contains "$BOTH_PI/opt/retropie/configs/all/retroarch.cfg" "/home/chapter/RetroPie/BIOS"
assert_contains "$BOTH_PI/etc/subuid" "chapter:165536:65536"

printf 'Mock Raspberry Pi OS Lite install passed.\n'
printf 'Validated clean install, second-run update, boot configuration, services, storage setup, Python entry points, and the move from the old names.\n'
