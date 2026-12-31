#!/usr/bin/env bash
# Copy this folder's player code to a Raspberry Pi that is already installed, and restart what uses it.
# This takes seconds. The installer (scripts/install-raspberry-pi.sh) takes many minutes because it also updates the
# operating system and the emulators; use it for the first install and when system files, services or the installer
# itself change, and use this for changes to the player's own code (the setup page, the display service).
#
#   bash scripts/push-to-pi.sh                          code to the default Pi, restart the setup page only
#   bash scripts/push-to-pi.sh --display                also restart the display service (the e-paper flashes once)
#   bash scripts/push-to-pi.sh --display pi@other.local
#   bash scripts/push-to-pi.sh --install                copy the code and run the installer on the Pi (first install, or
#                                                       after the services, user or folder names changed; it also moves a
#                                                       player installed under the old Chapter Player names)
#
# It asks for the Pi login password once (the second step reuses that connection) and for the Pi's sudo password.
# The case files (hardware/) are not copied. Files that were deleted from the project are deleted on the Pi too.
set -euo pipefail

cd "$(dirname "$0")/.."

host="${PLAYBOX_PI_HOST:-playbox@playbox.local}"
install_dir="${PLAYBOX_INSTALL_DIR:-/home/playbox/playbox}"
service_user="${PLAYBOX_SERVICE_USER:-playbox}"
restart_display=0
run_installer=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --display) restart_display=1 ;;
    --install) run_installer=1 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    -*) echo "Unknown option: $1" >&2; exit 2 ;;
    *) host="$1" ;;
  esac
  shift
done

control="/tmp/playbox-ssh-%C"
ssh_options=(-o ControlMaster=auto -o "ControlPath=${control}" -o ControlPersist=10m)

echo "==> Copying the code to ${host}:playbox-src/"
rsync -a --delete \
  --exclude .git --exclude hardware --exclude __pycache__ --exclude '*.pyc' --exclude '*.tar.gz' --exclude tests \
  -e "ssh ${ssh_options[*]}" ./ "${host}:playbox-src/"

if [[ "$run_installer" -eq 1 ]]; then
  # First install, or the names changed: the installer does everything, including moving a player installed under the
  # old names (services, user, settings, media). It reboots the Pi at the end, so the new services start cleanly.
  echo "==> Running the installer on the Pi (several minutes; it asks for the Pi's sudo password, then reboots the Pi)"
  status=0
  ssh -t "${ssh_options[@]}" "$host" "
    set -e
    if [ -d ~/chapter-src ]; then rm -rf ~/chapter-src; echo 'Removed the old copy of the code in ~/chapter-src.'; fi
    bash ~/playbox-src/scripts/install-raspberry-pi.sh --source-dir ~/playbox-src ${PLAYBOX_INSTALL_FLAGS:---with-tv} --yes
  " || status=$?
  # 255 is ssh's own code for a connection that was closed, which is what the Pi's reboot does at the end.
  if [[ "$status" -ne 0 && "$status" -ne 255 ]]; then
    echo "The installer failed (exit status ${status}); the Pi was not restarted. Fix the problem and run this again: it is safe to repeat." >&2
    exit "$status"
  fi
  echo "==> Installed. The Pi is restarting; the setup page will be at http://${host#*@} in a minute or two."
  exit 0
fi

restart_commands="sudo systemctl restart playbox-setup.service"
if [[ "$restart_display" -eq 1 ]]; then
  restart_commands="${restart_commands} && sudo systemctl restart playbox-display.service"
fi

echo "==> Installing it into ${install_dir} and restarting"
# The port 80 forwarder and the Bluetooth timing helper (with the sudo rule that lets the player run it) live outside the
# project folder, so they are copied separately when they changed. A sudo rule that visudo does not accept is not installed.
ssh -t "${ssh_options[@]}" "$host" "
  set -e
  sudo rsync -a --delete --chown=${service_user}:${service_user} --exclude __pycache__ ~/playbox-src/playbox/ '${install_dir}/playbox/'
  sudo rsync -a --delete --chown=${service_user}:${service_user} ~/playbox-src/deploy/ '${install_dir}/deploy/'
  if ! cmp -s ~/playbox-src/deploy/playbox-port80-proxy /usr/local/sbin/playbox-port80-proxy; then
    sudo install -m 0755 ~/playbox-src/deploy/playbox-port80-proxy /usr/local/sbin/playbox-port80-proxy
    sudo systemctl restart playbox-port80-forward.service
    echo 'The port 80 forwarder was updated and restarted.'
  fi
  if ! cmp -s ~/playbox-src/deploy/playbox-bluetooth-lead /usr/local/sbin/playbox-bluetooth-lead; then
    sudo install -o root -g root -m 0755 ~/playbox-src/deploy/playbox-bluetooth-lead /usr/local/sbin/playbox-bluetooth-lead
    echo 'The Bluetooth timing helper was installed.'
  fi
  sed 's|^playbox ALL=|${service_user} ALL=|' ~/playbox-src/deploy/playbox-bluetooth-sudoers > ~/playbox-src/bluetooth-sudoers
  if ! sudo cmp -s ~/playbox-src/bluetooth-sudoers /etc/sudoers.d/playbox-bluetooth; then
    if sudo visudo -cf ~/playbox-src/bluetooth-sudoers >/dev/null; then
      sudo install -o root -g root -m 0440 ~/playbox-src/bluetooth-sudoers /etc/sudoers.d/playbox-bluetooth
      echo 'The sudo rule for the Bluetooth timing helper was installed.'
    else
      echo 'The sudo rule for the Bluetooth timing helper did not pass the check, so it was not installed.'
    fi
  fi
  ${restart_commands}
  systemctl is-active playbox-setup.service $( [[ ${restart_display} -eq 1 ]] && echo playbox-display.service )
"

echo "==> Done. The setup page is at http://${host#*@}"
