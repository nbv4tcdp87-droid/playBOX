#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${PLAYBOX_REPO_URL:-}"
RELEASE_REF="${PLAYBOX_RELEASE_REF:-main}"
INSTALL_USER="${PLAYBOX_INSTALL_USER:-playbox}"
INSTALL_DIR="${PLAYBOX_INSTALL_DIR:-}"
# Everything this script writes outside the service user's home goes under this prefix. It is empty on a real Pi; the
# mock-install test sets it so that the installer can be run against a scratch folder.
ROOT_PREFIX="${PLAYBOX_ROOT_PREFIX:-}"
# This project used to be called Chapter Player. Players installed under the old names are moved over by
# migrate_legacy_install, below.
LEGACY_USER="chapter"
LEGACY_UNITS=(
  audiobookshelf-player-oled.service
  audiobookshelf-player-setup.service
  audiobookshelf-player-port80-forward.service
  audiobookshelf-player-bluetooth-unblock.service
  audiobookshelf-player-poweroff.path
  audiobookshelf-player-poweroff.service
  audiobookshelf-player-boot-splash.service
)
LEGACY_HOTSPOT="Chapter-Setup"
ASSUME_YES=0
NO_REBOOT=0
FORCE=0
WITH_TV=0
WITH_REAL_OFF=0
# The header pin the Pololu switch's OFF wire uses (physical pin 13); see docs/battery.md.
REAL_OFF_GPIO=27
WITH_NFC_OWN_BUS=0
WITH_WITTY_PI=0
SOURCE_DIR="${PLAYBOX_SOURCE_DIR:-}"
RETROPIE_SETUP_URL="${PLAYBOX_RETROPIE_SETUP_URL:-https://github.com/RetroPie/RetroPie-Setup.git}"

APT_PACKAGES=(
  git
  curl
  avahi-daemon
  network-manager
  rfkill
  gpiod
  fonts-dejavu-core
  python3-pil
  python3-spidev
  python3-gpiozero
  python3-pip
  python3-smbus
  i2c-tools
  python3-lgpio
  alsa-utils
  espeak-ng
  gstreamer1.0-alsa
  python3-gi
  python3-gst-1.0
  gir1.2-gstreamer-1.0
  gstreamer1.0-plugins-base
  gstreamer1.0-plugins-good
  gstreamer1.0-plugins-bad
  gstreamer1.0-libav
  gstreamer1.0-tools
  dnsmasq-base
  bluez
  bluez-alsa-utils
)

# Extra packages for --with-tv: the video player and the game controller / remote bridge.
TV_APT_PACKAGES=(
  mpv
  python3-evdev
  lsb-release
)

SERVICES=(
  playbox-display.service
  playbox-setup.service
  playbox-port80-forward.service
  playbox-bluetooth-unblock.service
)

usage() {
  cat <<EOF
Install playBOX for Audiobookshelf on Raspberry Pi OS.

Usage:
  scripts/install-raspberry-pi.sh [options]

Options:
  --yes              Do not prompt; reboot automatically at the end.
  --no-reboot        Do not reboot at the end.
  --force            Skip the Raspberry Pi hardware check.
  --source-dir DIR   Install the code in DIR, a copy of this project (for example one copied onto the Pi with rsync or
                     scp). The installer needs this or --repo-url.
  --with-tv          Also install TV mode (games and video on a TV): mpv, game controller support, and RetroArch with
                     the NES, SNES and arcade cores from RetroPie's ready-made binaries (Raspberry Pi OS Bookworm).
  --real-off         Also make a power-off cut the power: loads the gpio-poweroff overlay on GPIO27, which pulses the OFF
                     wire of the soft-latch power switch (docs/battery.md, "A real power-off"). Use it only once that
                     switch is wired and tested: with nothing to cut the power, a power-off leaves the Pi spinning.
  --nfc-own-bus      Give the NFC reader its own I2C bus on GPIO22 (SDA, header pin 15) and GPIO27 (SCL, pin 13),
                     leaving pins 3 and 5 to a power board (docs/witty-pi-wiring.md). Move the two wires as well.
                     Not with --real-off, which needs GPIO27.
  --witty-pi         Set the Pi up for a Witty Pi 4 L3V7 power board (docs/witty-pi-wiring.md): keeps GPIO14 high while the
                     Pi is up, which is how the board sees a power-off, and gives the NFC reader its own bus as above.
                     Then choose the board on the setup page's Battery card. Not with --real-off.
  --repo-url URL     Git repository to clone instead of using --source-dir.
  --release-ref REF  Branch, tag or commit to install from --repo-url. Default: ${RELEASE_REF}
  --user USER        Service user. Default: ${INSTALL_USER}
  --install-dir DIR  Install directory. Default: /home/${INSTALL_USER}/playbox
  -h, --help         Show this help.

Environment overrides:
  PLAYBOX_SOURCE_DIR
  PLAYBOX_RETROPIE_SETUP_URL
  PLAYBOX_REPO_URL
  PLAYBOX_RELEASE_REF
  PLAYBOX_INSTALL_USER
  PLAYBOX_INSTALL_DIR
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --yes)
      ASSUME_YES=1
      shift
      ;;
    --no-reboot)
      NO_REBOOT=1
      shift
      ;;
    --force)
      FORCE=1
      shift
      ;;
    --with-tv)
      WITH_TV=1
      shift
      ;;
    --real-off)
      WITH_REAL_OFF=1
      shift
      ;;
    --nfc-own-bus)
      WITH_NFC_OWN_BUS=1
      shift
      ;;
    --witty-pi)
      WITH_WITTY_PI=1
      WITH_NFC_OWN_BUS=1
      shift
      ;;
    --source-dir)
      SOURCE_DIR="${2:?Missing value for --source-dir}"
      shift 2
      ;;
    --repo-url)
      REPO_URL="${2:?Missing value for --repo-url}"
      shift 2
      ;;
    --release-ref)
      RELEASE_REF="${2:?Missing value for --release-ref}"
      shift 2
      ;;
    --user)
      INSTALL_USER="${2:?Missing value for --user}"
      shift 2
      ;;
    --install-dir)
      INSTALL_DIR="${2:?Missing value for --install-dir}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ "$WITH_REAL_OFF" -eq 1 && "$WITH_NFC_OWN_BUS" -eq 1 ]]; then
  echo "--real-off cannot be used with --nfc-own-bus or --witty-pi: both need GPIO27." >&2
  exit 2
fi

if [[ -z "$INSTALL_DIR" ]]; then
  INSTALL_DIR="/home/${INSTALL_USER}/playbox"
fi

log() {
  printf '\n==> %s\n' "$*"
}

warn() {
  printf 'Warning: %s\n' "$*" >&2
}

die() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

sudo_run() {
  if [[ "${EUID}" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}

as_install_user() {
  if command -v sudo >/dev/null 2>&1; then
    sudo -u "$INSTALL_USER" -H "$@"
    return
  fi
  if [[ "${EUID}" -eq 0 ]] && command -v runuser >/dev/null 2>&1; then
    runuser -u "$INSTALL_USER" -- env HOME="$(install_home)" "$@"
    return
  fi
  die "sudo or runuser is required to run commands as ${INSTALL_USER}."
}

require_source() {
  if [[ -z "$SOURCE_DIR" && -z "$REPO_URL" ]]; then
    die "Tell the installer where the code is: --source-dir DIR (a copy of this project on the Pi) or --repo-url URL. See docs/raspberry-pi-zero-2w-install.md."
  fi
}

require_raspberry_pi() {
  if [[ "$FORCE" -eq 1 ]]; then
    return
  fi
  if [[ ! -r /proc/device-tree/model ]]; then
    die "This installer is intended for Raspberry Pi OS. Re-run with --force to skip this check."
  fi
  local model
  model="$(tr -d '\0' </proc/device-tree/model)"
  case "$model" in
    Raspberry\ Pi*)
      log "Detected ${model}"
      ;;
    *)
      die "This does not look like a Raspberry Pi (${model}). Re-run with --force to skip this check."
      ;;
  esac
}

require_sudo() {
  if [[ "${EUID}" -eq 0 ]]; then
    return
  fi
  if ! command -v sudo >/dev/null 2>&1; then
    die "sudo is required."
  fi
  sudo -v
}

boot_config_path() {
  if [[ -n "${PLAYBOX_BOOT_CONFIG:-}" ]]; then
    printf '%s\n' "$PLAYBOX_BOOT_CONFIG"
  elif [[ -f /boot/firmware/config.txt ]]; then
    printf '%s\n' /boot/firmware/config.txt
  elif [[ -f /boot/config.txt ]]; then
    printf '%s\n' /boot/config.txt
  else
    die "Could not find /boot/firmware/config.txt or /boot/config.txt."
  fi
}

ensure_user() {
  log "Preparing ${INSTALL_USER} user"
  if ! id "$INSTALL_USER" >/dev/null 2>&1; then
    sudo_run adduser --disabled-password --gecos "" "$INSTALL_USER"
  fi

  local groups=()
  local group
  for group in audio gpio spi i2c input video netdev bluetooth; do
    if getent group "$group" >/dev/null 2>&1; then
      groups+=("$group")
    fi
  done

  if [[ "${#groups[@]}" -gt 0 ]]; then
    local joined
    joined="$(IFS=,; printf '%s' "${groups[*]}")"
    sudo_run usermod -aG "$joined" "$INSTALL_USER"
  fi
}

install_home() {
  getent passwd "$INSTALL_USER" | cut -d: -f6
}

prepare_storage_directories() {
  log "Preparing playBOX storage"
  local home_dir
  home_dir="$(install_home)"
  local config_dir="${home_dir}/.config/playbox"
  local state_dir="${home_dir}/.local/state/playbox"
  sudo_run install -d -m 0700 -o "$INSTALL_USER" -g "$INSTALL_USER" "$config_dir" "$state_dir"
  # The power-off path unit watches this file. Having it exist already means a request is always
  # a change to a file systemd is watching. Never rewrite it here: that would count as a request.
  local shutdown_request="${state_dir}/shutdown-request"
  if [[ ! -e "$shutdown_request" ]]; then
    sudo_run install -m 0600 -o "$INSTALL_USER" -g "$INSTALL_USER" /dev/null "$shutdown_request"
  fi
  sudo_run chown -R "$INSTALL_USER:$INSTALL_USER" "$config_dir" "$state_dir"
  # install -d made any missing parent folders as root; programs that keep state under ~/.local/state (mpv's resume
  # positions, for one) could not write there.
  local parent
  for parent in "${home_dir}/.config" "${home_dir}/.local" "${home_dir}/.local/state"; do
    if sudo_run test -d "$parent"; then
      sudo_run chown "$INSTALL_USER:$INSTALL_USER" "$parent"
    fi
  done
  # Games and videos for TV mode: the setup page uploads into these (it runs as root, so the owner matters).
  sudo_run install -d -m 0755 -o "$INSTALL_USER" -g "$INSTALL_USER" \
    "${home_dir}/playbox-games" "${home_dir}/playbox-games/nes" "${home_dir}/playbox-games/snes" \
    "${home_dir}/playbox-games/arcade" "${home_dir}/playbox-videos"
}

install_packages() {
  log "Installing system packages"
  sudo_run apt-get update
  sudo_run env DEBIAN_FRONTEND=noninteractive apt-get install -y "${APT_PACKAGES[@]}"
}

install_tv_mode() {
  [[ "$WITH_TV" -eq 1 ]] || return 0
  log "Installing TV mode: mpv and game controller support"
  sudo_run env DEBIAN_FRONTEND=noninteractive apt-get install -y "${TV_APT_PACKAGES[@]}"
  # The picture and sound for a game come straight from the Pi's graphics card, so the service user needs it.
  local group
  for group in render video input audio; do
    if getent group "$group" >/dev/null 2>&1; then
      sudo_run usermod -aG "$group" "$INSTALL_USER"
    fi
  done

  local codename=""
  if [[ -r /etc/os-release ]]; then
    codename="$(. /etc/os-release && printf '%s' "${VERSION_CODENAME:-}")"
  fi
  if [[ -n "$codename" && "$codename" != "bookworm" ]]; then
    warn "RetroPie only has ready-made binaries for Raspberry Pi OS Bookworm; this is ${codename}. Installing RetroArch may fail."
  fi

  log "Installing RetroArch and the NES, SNES and arcade cores from RetroPie's binaries"
  local setup_dir
  setup_dir="$(install_home)/RetroPie-Setup"
  # Look as root (sudo_run): on a fresh install the new user's home folder is private (mode 0700), so a plain
  # `[[ -f ... ]]` run by the person who typed the command cannot see into it and reports "missing".
  if sudo_run test -d "${setup_dir}/.git"; then
    as_install_user git -C "$setup_dir" pull --ff-only || warn "Could not update RetroPie-Setup; using the copy already here."
  else
    as_install_user git clone --depth=1 "$RETROPIE_SETUP_URL" "$setup_dir" || {
      warn "Could not download RetroPie-Setup, so RetroArch was not installed. Run the installer again with --with-tv when the network works."
      return 0
    }
  fi
  if ! sudo_run test -f "${setup_dir}/retropie_packages.sh"; then
    warn "RetroPie-Setup has no retropie_packages.sh, so RetroArch was not installed."
    return 0
  fi
  # `_binary_` installs a package from RetroPie's binary server (no compiling). __user tells RetroPie whose
  # configuration to set up, because this script may be running as root without sudo.
  # A package that is already there is left alone: re-running RetroPie's installer on a working system downloads
  # everything again (minutes on a Zero 2) and its own git checks can fail on folders it made itself ("dubious
  # ownership"). Set PLAYBOX_REINSTALL_RETROPIE=1 to install them again anyway.
  local package marker
  for package in retroarch lr-fceumm lr-snes9x2005 lr-fbneo; do
    case "$package" in
      retroarch) marker="/opt/retropie/emulators/retroarch/bin/retroarch" ;;
      lr-fceumm) marker="/opt/retropie/libretrocores/lr-fceumm/fceumm_libretro.so" ;;
      lr-snes9x2005) marker="/opt/retropie/libretrocores/lr-snes9x2005/snes9x2005_libretro.so" ;;
      lr-fbneo) marker="/opt/retropie/libretrocores/lr-fbneo/fbneo_libretro.so" ;;
    esac
    if [[ "${PLAYBOX_REINSTALL_RETROPIE:-0}" != "1" ]] && sudo_run test -f "$marker"; then
      log "${package} is already installed (set PLAYBOX_REINSTALL_RETROPIE=1 to install it again)"
      continue
    fi
    if ! sudo_run env "__user=${INSTALL_USER}" bash "${setup_dir}/retropie_packages.sh" "$package" _binary_; then
      warn "RetroPie could not install ${package} from binaries. Games on that system will say 'No emulator' or 'No core'."
    fi
  done
}

install_tv_sudoers() {
  [[ "$WITH_TV" -eq 1 ]] || return 0
  log "Allowing ${INSTALL_USER} to stop and start the setup page while a game or video plays"
  local source="${INSTALL_DIR}/deploy/playbox-tv-sudoers"
  sudo_run test -f "$source" || { warn "Missing ${source}; the setup page will keep running during TV mode."; return 0; }
  local rendered
  rendered="$(mktemp)"
  sed -e "s|^playbox ALL=|$(sed_replacement "$INSTALL_USER") ALL=|" "$source" >"$rendered"
  if command -v visudo >/dev/null 2>&1 && ! visudo -cf "$rendered" >/dev/null 2>&1; then
    warn "The sudo rule did not pass visudo's check, so it was not installed. The setup page will keep running during TV mode."
    rm -f "$rendered"
    return 0
  fi
  sudo_run install -d -m 0755 /etc/sudoers.d
  sudo_run install -m 0440 "$rendered" /etc/sudoers.d/playbox-tv
  rm -f "$rendered"
}

install_bluetooth_sudoers() {
  log "Allowing ${INSTALL_USER} to have the Pi set the timing of Bluetooth sound"
  local source="${INSTALL_DIR}/deploy/playbox-bluetooth-sudoers"
  sudo_run test -f "$source" || { warn "Missing ${source}; sound on Bluetooth headphones may break up."; return 0; }
  local rendered
  rendered="$(mktemp)"
  sed -e "s|^playbox ALL=|$(sed_replacement "$INSTALL_USER") ALL=|" "$source" >"$rendered"
  if command -v visudo >/dev/null 2>&1 && ! visudo -cf "$rendered" >/dev/null 2>&1; then
    warn "The Bluetooth sudo rule did not pass visudo's check, so it was not installed. Sound on Bluetooth headphones may break up."
    rm -f "$rendered"
    return 0
  fi
  sudo_run install -d -m 0755 /etc/sudoers.d
  sudo_run install -m 0440 "$rendered" /etc/sudoers.d/playbox-bluetooth
  rm -f "$rendered"
}

sync_project() {
  log "Installing project into ${INSTALL_DIR}"
  sudo_run install -d -o "$INSTALL_USER" -g "$INSTALL_USER" "$(dirname "$INSTALL_DIR")"

  if [[ -n "$SOURCE_DIR" ]]; then
    [[ -d "${SOURCE_DIR}/playbox" ]] || die "${SOURCE_DIR} does not look like the project (it has no playbox folder)."
    SOURCE_DIR="$(cd "$SOURCE_DIR" && pwd)"
    log "Copying the project from ${SOURCE_DIR} into ${INSTALL_DIR}"
    sudo_run install -d -o "$INSTALL_USER" -g "$INSTALL_USER" "$INSTALL_DIR"
    # Files of the same name are replaced; the case files, Git history and caches stay behind.
    tar -C "$SOURCE_DIR" --exclude=.git --exclude=hardware --exclude=__pycache__ --exclude='*.pyc' --exclude='*.tar.gz' -cf - . \
      | as_install_user tar -C "$INSTALL_DIR" -xf -
    sudo_run chown -R "$INSTALL_USER:$INSTALL_USER" "$INSTALL_DIR"
    return
  fi

  if [[ -d "${INSTALL_DIR}/.git" ]]; then
    sudo_run chown -R "$INSTALL_USER:$INSTALL_USER" "$INSTALL_DIR"
    as_install_user git -C "$INSTALL_DIR" fetch --tags origin
    as_install_user git -C "$INSTALL_DIR" checkout --force --detach "$RELEASE_REF"
    return
  fi

  if [[ -e "$INSTALL_DIR" ]]; then
    die "${INSTALL_DIR} already exists but is not a Git checkout. Move it aside or set PLAYBOX_INSTALL_DIR."
  fi

  as_install_user git clone --no-checkout "$REPO_URL" "$INSTALL_DIR"
  as_install_user git -C "$INSTALL_DIR" checkout --detach "$RELEASE_REF"
}

ensure_boot_config_line() {
  local config_path="$1"
  local line="$2"
  local pattern="$3"
  if sudo_run grep -Eq "$pattern" "$config_path"; then
    return
  fi
  printf '\n%s\n' "$line" | sudo_run tee -a "$config_path" >/dev/null
}

configure_spi_and_i2s() {
  log "Configuring SPI and I2S audio"
  local config_path
  config_path="$(boot_config_path)"
  local backup_path="${config_path}.playbox-installer-$(date +%Y%m%d-%H%M%S).bak"
  sudo_run cp "$config_path" "$backup_path"
  log "Backed up ${config_path} to ${backup_path}"

  if command -v raspi-config >/dev/null 2>&1; then
    sudo_run raspi-config nonint do_spi 0 || warn "raspi-config could not enable SPI; adding dtparam=spi=on directly."
  fi

  sudo_run sed -i 's/^[[:space:]]*dtparam=audio=on/#dtparam=audio=on/' "$config_path"
  ensure_boot_config_line "$config_path" "dtparam=spi=on" '^[[:space:]]*dtparam=spi=on([[:space:]]|$)'
  ensure_boot_config_line "$config_path" "dtoverlay=max98357a" '^[[:space:]]*dtoverlay=max98357a([[:space:],]|$)'
  ensure_boot_config_line "$config_path" "dtoverlay=i2s-mmap" '^[[:space:]]*dtoverlay=i2s-mmap([[:space:],]|$)'
}

configure_real_off() {
  [[ "$WITH_REAL_OFF" -eq 1 ]] || return 0
  log "Making a power-off cut the power (gpio-poweroff on GPIO${REAL_OFF_GPIO}, header pin 13)"
  local config_path
  config_path="$(boot_config_path)"
  # Any gpio-poweroff line the owner already has is left alone; a bare one would drive GPIO26, the Volume knob's button.
  if sudo_run grep -Eq '^[[:space:]]*dtoverlay=gpio-poweroff([[:space:],]|$)' "$config_path"; then
    if ! sudo_run grep -Eq "^[[:space:]]*dtoverlay=gpio-poweroff,.*gpiopin=${REAL_OFF_GPIO}([[:space:],]|\$)" "$config_path"; then
      warn "config.txt already has a gpio-poweroff line that does not use gpiopin=${REAL_OFF_GPIO}. I left it alone; check it against docs/battery.md."
    fi
    return
  fi
  ensure_boot_config_line "$config_path" "dtoverlay=gpio-poweroff,gpiopin=${REAL_OFF_GPIO}" '^[[:space:]]*dtoverlay=gpio-poweroff([[:space:],]|$)'
  warn "Real power-off is on from the next boot. If the power switch is not wired and tested yet, remove the dtoverlay=gpio-poweroff line from ${config_path}: without the switch a power-off never ends."
}

configure_nfc_own_bus() {
  [[ "$WITH_NFC_OWN_BUS" -eq 1 ]] || return 0
  log "Giving the NFC reader its own I2C bus (SDA GPIO22, header pin 15; SCL GPIO27, header pin 13)"
  local config_path
  config_path="$(boot_config_path)"
  ensure_boot_config_line "$config_path" "dtoverlay=i2c-gpio,bus=3,i2c_gpio_sda=22,i2c_gpio_scl=27" '^[[:space:]]*dtoverlay=i2c-gpio,(.*,)?bus=3([[:space:],]|$)'
  # Weak pull-ups of the Pi's own, in case the reader board has none.
  ensure_boot_config_line "$config_path" "gpio=22,27=ip,pu" '^[[:space:]]*gpio=22,27=ip,pu([[:space:]]|$)'
  sudo_run pip3 install --break-system-packages adafruit-extended-bus \
    || warn "Could not install adafruit-extended-bus; NFC cards will not work on the reader's own bus until it is installed."
}

# The board cuts the power when the serial port's TXD pin (GPIO14) goes low, which it does when the Pi has halted. The serial
# port itself is not needed for that, and would cost a fixed core clock and the good Bluetooth port, so the boot firmware just
# drives the pin high.
configure_witty_pi() {
  [[ "$WITH_WITTY_PI" -eq 1 ]] || return 0
  log "Setting up for a Witty Pi 4 L3V7 power board (GPIO14, header pin 8, high while the Pi is up)"
  local config_path
  config_path="$(boot_config_path)"
  ensure_boot_config_line "$config_path" "gpio=14=op,dh" '^[[:space:]]*gpio=14=op,dh([[:space:]]|$)'
  if sudo_run grep -Eq '^[[:space:]]*(enable_uart=1|dtparam=uart0(=on)?)([[:space:]]|$)' "$config_path"; then
    warn "The serial port is on in ${config_path}. Text it sends would look like a power-off to the board: turn it off with raspi-config (Interface Options, Serial Port)."
  fi
  if sudo_run grep -Eq '^[[:space:]]*dtoverlay=(gpio-poweroff|gpio-shutdown|w1-gpio)' "$config_path"; then
    warn "${config_path} has a gpio-poweroff, gpio-shutdown or w1-gpio line. The power board does not work with it; take it out."
  fi
}

configure_nfc() {
  log "Enabling I2C (NFC reader and battery fuel gauge) and installing NFC reader support"
  local config_path
  config_path="$(boot_config_path)"
  if command -v raspi-config >/dev/null 2>&1; then
    sudo_run raspi-config nonint do_i2c 0 || warn "raspi-config could not enable I2C; adding dtparam=i2c_arm=on directly."
  fi
  ensure_boot_config_line "$config_path" "dtparam=i2c_arm=on" '^[[:space:]]*dtparam=i2c_arm=on([[:space:]]|$)'
  # The PN532 stretches the I2C clock, which the Pi's I2C hardware handles badly at the default
  # 100 kHz. Slowing the bus is Adafruit's first-line fix; nothing else in playBOX uses I2C.
  ensure_boot_config_line "$config_path" "dtparam=i2c_arm_baudrate=10000" '^[[:space:]]*dtparam=i2c_arm_baudrate=[0-9]+([[:space:]]|$)'
  sudo_run pip3 install --break-system-packages adafruit-circuitpython-pn532 \
    || warn "Could not install the PN532 NFC library; NFC cards will not work until it is installed."
  sudo_run install -d -m 0755 -o "$INSTALL_USER" -g "$INSTALL_USER" "$(install_home)/playbox-media"
}

# Raspberry Pi OS keeps the system log in memory only (its /etc/systemd/journald.conf says Storage=volatile, to spare the
# SD card), so when the Pi froze or crashed and was power-cycled, everything that could have said why went with it. This
# keeps a small log on the card (at most 50 MB, never when less than 1 GB is free) and writes it out every 15 seconds. A
# drop-in is read after the main file, so this one wins (checked on the user's Pi on 12 December 2026).
configure_persistent_journal() {
  log "Keeping the system log across restarts, so a freeze leaves something to read"
  local conf_dir="${ROOT_PREFIX}/etc/systemd/journald.conf.d"
  local journal_dir="${ROOT_PREFIX}/var/log/journal"
  local tmp
  tmp="$(mktemp)"
  cat >"$tmp" <<'EOF'
# Written by the playBOX installer: keep the system log across restarts (see docs/raspberry-pi-zero-2w-install.md).
[Journal]
Storage=persistent
SystemMaxUse=50M
SystemKeepFree=1G
SyncIntervalSec=15s
EOF
  sudo_run install -d -m 0755 "$conf_dir"
  sudo_run install -m 0644 "$tmp" "${conf_dir}/90-playbox-persistent.conf"
  rm -f "$tmp"
  sudo_run install -d -m 2755 "$journal_dir"
  if [[ -z "$ROOT_PREFIX" ]]; then
    if command -v systemd-tmpfiles >/dev/null 2>&1; then
      sudo_run systemd-tmpfiles --create --prefix /var/log/journal || warn "Could not set the owner of /var/log/journal."
    fi
    sudo_run systemctl restart systemd-journald || warn "Could not restart the system logger; the log is kept from the next restart."
    if command -v journalctl >/dev/null 2>&1; then
      sudo_run journalctl --flush || true  # moves what has been logged since this boot onto the card now
    fi
  fi
}

# Raspberry Pi OS starts two services a playBOX never uses. ModemManager looks after cellular modems (USB 3G/4G dongles) and
# there is none; triggerhappy runs commands for key presses on a keyboard or remote, and the player reads its own knobs.
# They cost a few megabytes and a few wake-ups, so they are switched off (the user asked for it on 12 December 2026).
# ModemManager is masked because D-Bus can start it on demand; masking makes that impossible. Neither is needed by Wi-Fi,
# which NetworkManager does without it.
disable_unused_services() {
  log "Turning off services a playBOX never uses (ModemManager, triggerhappy)"
  sudo_run systemctl mask --now ModemManager.service || warn "Could not turn off ModemManager (it may not be installed)."
  sudo_run systemctl disable --now triggerhappy.service triggerhappy.socket || warn "Could not turn off triggerhappy (it may not be installed)."
}

install_asound_config() {
  log "Installing ALSA config"
  local tmp
  tmp="$(mktemp)"
  cat >"$tmp" <<'EOF'
pcm.speakerbonnet {
   type hw
   card 0
}

pcm.!default {
   type plug
   slave.pcm "dmixer"
}

pcm.dmixer {
   type dmix
   ipc_key 1024
   ipc_perm 0666
   slave {
     pcm "speakerbonnet"
     period_time 0
     period_size 1024
     buffer_size 8192
     rate 44100
     channels 2
   }
}

ctl.dmixer {
  type hw
  card 0
}
EOF
  sudo_run install -m 0644 "$tmp" /etc/asound.conf
  rm -f "$tmp"
}

# Move a file or folder of an install made under the old names, unless the new name is already taken.
move_legacy_path() {
  local old="$1"
  local new="$2"
  sudo_run test -e "$old" || return 0
  if sudo_run test -e "$new"; then
    warn "Both ${old} and ${new} exist. Leaving ${old} where it is; merge it by hand if you need what is in it."
    return 0
  fi
  log "Moving ${old} to ${new}"
  sudo_run mv "$old" "$new"
}

# Players installed before the rename (and before the OLED code was removed) have services, a user and folders under the
# old names. Stop and remove the old services, rename the old user (its home and everything in it comes along) and move
# the player's settings and media to the new names, so nothing has to be set up again. A fresh install finds nothing to do.
migrate_legacy_install() {
  local unit removed=0
  for unit in "${LEGACY_UNITS[@]}"; do
    if sudo_run test -e "${ROOT_PREFIX}/etc/systemd/system/${unit}"; then
      if [[ "$removed" -eq 0 ]]; then
        log "Removing the services installed under the old name"
      fi
      removed=1
      sudo_run systemctl disable --now "$unit" || true
      sudo_run rm -f "${ROOT_PREFIX}/etc/systemd/system/${unit}"
    fi
  done
  sudo_run rm -f \
    "${ROOT_PREFIX}/usr/local/sbin/audiobookshelf-player-port80-proxy" \
    "${ROOT_PREFIX}/usr/local/sbin/audiobookshelf-player-poweroff" \
    "${ROOT_PREFIX}/etc/sudoers.d/audiobookshelf-player-tv" \
    "${ROOT_PREFIX}/etc/NetworkManager/dnsmasq-shared.d/audiobookshelf-player-captive-portal.conf"
  if [[ "$removed" -eq 1 ]]; then
    sudo_run systemctl daemon-reload
  fi
  # The old setup hotspot is a saved Wi-Fi profile; the new one is created under the new name when it is needed.
  if command -v nmcli >/dev/null 2>&1; then
    sudo_run nmcli connection delete id "$LEGACY_HOTSPOT" >/dev/null 2>&1 || true
  fi

  if [[ "$INSTALL_USER" != "$LEGACY_USER" ]] && id "$LEGACY_USER" >/dev/null 2>&1; then
    if id "$INSTALL_USER" >/dev/null 2>&1; then
      warn "Both the user ${LEGACY_USER} (from the old install) and ${INSTALL_USER} exist. ${LEGACY_USER} was left as it is; its files are in /home/${LEGACY_USER}."
    elif [[ "$(whoami)" == "$LEGACY_USER" || "${SUDO_USER:-}" == "$LEGACY_USER" ]]; then
      die "This installer is running as ${LEGACY_USER}, the user it has to rename. Log in as another user (for example the one you used to set up the Pi) and run it again."
    else
      local legacy_home new_home
      legacy_home="$(getent passwd "$LEGACY_USER" | cut -d: -f6)"
      new_home="$(dirname "$legacy_home")/${INSTALL_USER}"
      log "Renaming the user ${LEGACY_USER} to ${INSTALL_USER}"
      sudo_run usermod -l "$INSTALL_USER" -d "$new_home" -m "$LEGACY_USER" \
        || die "Could not rename ${LEGACY_USER}. If something is still running as that user, restart the Pi and run the installer again; the old services are already gone, so nothing will start as ${LEGACY_USER}."
      if getent group "$LEGACY_USER" >/dev/null 2>&1; then
        sudo_run groupmod -n "$INSTALL_USER" "$LEGACY_USER" || warn "Could not rename the group ${LEGACY_USER}."
      fi
      # usermod -l leaves the user's ranges of subordinate ids under the old name.
      local idfile
      for idfile in "${ROOT_PREFIX}/etc/subuid" "${ROOT_PREFIX}/etc/subgid"; do
        if sudo_run test -f "$idfile"; then
          sudo_run sed -i "s/^${LEGACY_USER}:/${INSTALL_USER}:/" "$idfile"
        fi
      done
    fi
  fi

  local home_dir
  home_dir="$(install_home)" || home_dir=""
  [[ -n "$home_dir" ]] || return 0
  move_legacy_path "${home_dir}/chapter-media" "${home_dir}/playbox-media"
  move_legacy_path "${home_dir}/chapter-games" "${home_dir}/playbox-games"
  move_legacy_path "${home_dir}/chapter-videos" "${home_dir}/playbox-videos"
  move_legacy_path "${home_dir}/.config/abs-kids-player" "${home_dir}/.config/playbox"
  move_legacy_path "${home_dir}/.local/state/abs-kids-player" "${home_dir}/.local/state/playbox"
  move_legacy_path "${home_dir}/audiobookshelf-player-oled.log" "${home_dir}/playbox-display.log"
  # The old code folder holds only code (the installer copies the new code in), so it goes; leaving it would keep the old
  # abs_kids_player package next to the new one.
  if sudo_run test -d "${home_dir}/audiobookshelf-player"; then
    log "Removing the old code folder ${home_dir}/audiobookshelf-player"
    sudo_run rm -rf "${home_dir}/audiobookshelf-player"
  fi
  # Saved settings may name folders by their old paths. (The home folder is private, so look as root, not with a glob.)
  local file
  while IFS= read -r file; do
    [[ -n "$file" ]] || continue
    if sudo_run grep -q -e "/home/${LEGACY_USER}" -e "chapter-media" -e "chapter-games" -e "chapter-videos" "$file"; then
      sudo_run sed -i \
        -e "s|/home/${LEGACY_USER}|${home_dir}|g" \
        -e 's|chapter-media|playbox-media|g' \
        -e 's|chapter-games|playbox-games|g' \
        -e 's|chapter-videos|playbox-videos|g' \
        "$file"
    fi
  done < <(sudo_run find "${home_dir}/.config/playbox" "${home_dir}/.local/state/playbox" -maxdepth 1 -name '*.json' 2>/dev/null || true)
  # RetroPie writes absolute paths into its configs (the BIOS and ROM folders of the old home). Once the old home is gone,
  # point them at the new one; while it still exists (a second user was left alone, above) they are still right.
  if ! sudo_run test -e "$(dirname "$home_dir")/${LEGACY_USER}"; then
    local retropie_config
    while IFS= read -r retropie_config; do
      [[ -n "$retropie_config" ]] || continue
      log "Updating the old home folder name in ${retropie_config}"
      sudo_run sed -i "s|/home/${LEGACY_USER}|${home_dir}|g" "$retropie_config"
    done < <(sudo_run grep -rIl "/home/${LEGACY_USER}" "${ROOT_PREFIX}/opt/retropie/configs" 2>/dev/null || true)
  fi
}

install_services() {
  log "Installing systemd services"
  local deploy_dir="${INSTALL_DIR}/deploy"
  [[ -d "$deploy_dir" ]] || die "Missing deploy directory at ${deploy_dir}."
  local home_dir
  home_dir="$(install_home)"
  local tmpdir
  tmpdir="$(mktemp -d)"

  render_unit "${deploy_dir}/playbox-display.service" "${tmpdir}/playbox-display.service" "$home_dir"
  render_unit "${deploy_dir}/playbox-setup-system.service" "${tmpdir}/playbox-setup.service" "$home_dir"
  render_unit "${deploy_dir}/playbox-bluetooth-unblock.service" "${tmpdir}/playbox-bluetooth-unblock.service" "$home_dir"
  render_unit "${deploy_dir}/playbox-poweroff.path" "${tmpdir}/playbox-poweroff.path" "$home_dir"
  render_unit "${deploy_dir}/playbox-poweroff.service" "${tmpdir}/playbox-poweroff.service" "$home_dir"

  sudo_run install -m 0644 "${tmpdir}/playbox-display.service" /etc/systemd/system/
  sudo_run install -m 0644 "${tmpdir}/playbox-setup.service" /etc/systemd/system/playbox-setup.service
  sudo_run install -m 0644 "${tmpdir}/playbox-bluetooth-unblock.service" /etc/systemd/system/
  sudo_run install -m 0644 "${tmpdir}/playbox-poweroff.path" /etc/systemd/system/
  sudo_run install -m 0644 "${tmpdir}/playbox-poweroff.service" /etc/systemd/system/
  sudo_run install -m 0755 "${deploy_dir}/playbox-port80-proxy" /usr/local/sbin/playbox-port80-proxy
  sudo_run install -m 0755 "${deploy_dir}/playbox-poweroff" /usr/local/sbin/playbox-poweroff
  sudo_run install -o root -g root -m 0755 "${deploy_dir}/playbox-bluetooth-lead" /usr/local/sbin/playbox-bluetooth-lead
  sudo_run install -m 0644 "${deploy_dir}/playbox-port80-forward.service" /etc/systemd/system/

  sudo_run install -d /etc/NetworkManager/dnsmasq-shared.d
  sudo_run install -m 0644 "${deploy_dir}/playbox-captive-portal-dnsmasq.conf" \
    /etc/NetworkManager/dnsmasq-shared.d/playbox-captive-portal.conf

  sudo_run systemctl daemon-reload
  sudo_run systemctl enable "${SERVICES[@]}"
  sudo_run systemctl enable --now bluealsa.service
  sudo_run systemctl enable --now playbox-poweroff.path
  rm -rf "$tmpdir"
}

sed_replacement() {
  printf '%s' "$1" | sed 's/[&|]/\\&/g'
}

render_unit() {
  local source="$1"
  local target="$2"
  local home_dir="$3"
  local escaped_install_dir escaped_home_dir escaped_user
  escaped_install_dir="$(sed_replacement "$INSTALL_DIR")"
  escaped_home_dir="$(sed_replacement "$home_dir")"
  escaped_user="$(sed_replacement "$INSTALL_USER")"
  # The code folder is /home/playbox/playbox in the unit files, and the media folders next to it (/home/playbox/playbox-media
  # and so on) start with the same letters, so only the path that ends there or continues with a slash is the code folder.
  sed -E \
    -e "s#/home/playbox/playbox(/|\$)#__PLAYBOX_INSTALL_DIR__\1#g" \
    -e "s|/home/playbox|${escaped_home_dir}|g" \
    -e "s|__PLAYBOX_INSTALL_DIR__|${escaped_install_dir}|g" \
    -e "s|^User=playbox$|User=${escaped_user}|g" \
    -e "s|PLAYBOX_STORAGE_OWNER=playbox|PLAYBOX_STORAGE_OWNER=${escaped_user}|g" \
    "$source" >"$target"
}

verify_python_entrypoints() {
  log "Checking Python entry points"
  as_install_user bash -c 'cd "$1" && python3 -m playbox.setup_server --help >/dev/null' bash "$INSTALL_DIR"
  as_install_user bash -c 'cd "$1" && python3 -m playbox.display_service --help >/dev/null' bash "$INSTALL_DIR"
}

maybe_reboot() {
  if [[ "$NO_REBOOT" -eq 1 ]]; then
    log "Install complete. Reboot later with: sudo reboot"
    return
  fi

  if [[ "$ASSUME_YES" -eq 1 ]]; then
    log "Install complete. Rebooting now."
    sudo_run reboot
    return
  fi

  log "Install complete."
  if [[ -t 0 ]]; then
    read -r -p "Reboot now? [y/N] " answer
    case "$answer" in
      y|Y|yes|YES)
        sudo_run reboot
        ;;
      *)
        echo "Reboot later with: sudo reboot"
        ;;
    esac
  else
    echo "Reboot with: sudo reboot"
  fi
}

main() {
  require_source
  require_raspberry_pi
  require_sudo
  migrate_legacy_install
  install_packages
  ensure_user
  prepare_storage_directories
  install_tv_mode
  sync_project
  install_tv_sudoers
  install_bluetooth_sudoers
  configure_spi_and_i2s
  configure_nfc
  configure_persistent_journal
  disable_unused_services
  configure_real_off
  configure_nfc_own_bus
  configure_witty_pi
  install_asound_config
  install_services
  verify_python_entrypoints
  maybe_reboot
}

main "$@"
