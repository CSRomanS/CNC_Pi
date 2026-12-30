#!/bin/sh
# Makes the force display start by itself when this Pi boots. Run it on the Pi as the normal user, without sudo:
#
#   sh install.sh            set it up
#   sh install.sh --remove   undo that; calibration files are kept
#
# It installs no packages. It adds three small files to the home folder:
#   ~/.config/systemd/user/cnc-force-ui.service    runs the app and restarts it if it crashes or freezes
#   ~/.config/autostart/cnc-force-ui.desktop       starts it when the desktop comes up
#   ~/Desktop/force-display.desktop                an icon to start it again after closing it
set -eu

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
config=${XDG_CONFIG_HOME:-$HOME/.config}
unit=$config/systemd/user/cnc-force-ui.service
auto=$config/autostart/cnc-force-ui.desktop
icon=$HOME/Desktop/force-display.desktop

if [ "$(id -u)" = 0 ]; then
    echo "Run this without sudo, as the user whose desktop opens at boot." >&2
    exit 1
fi

if [ "${1:-}" = "--remove" ]; then
    systemctl --user stop cnc-force-ui.service 2>/dev/null || true
    rm -f "$unit" "$auto" "$icon"
    systemctl --user daemon-reload
    echo "Removed. The app won't start at boot any more. Its files and the calibration are still in $here/.."
    exit 0
fi

for module in PyQt5.QtWidgets spidev gpiozero lgpio; do
    /usr/bin/python3 -c "import $module" 2>/dev/null || {
        echo "Python module $module is missing, so nothing was installed." >&2
        exit 1
    }
done

mkdir -p "$(dirname "$unit")" "$(dirname "$auto")" "$HOME/Desktop"
sed "s|@DIR@|$here|" "$here/cnc-force-ui.service" > "$unit"
for file in "$auto" "$icon"; do
    cat > "$file" <<END
[Desktop Entry]
Type=Application
Name=Force display
Comment=Live force from the load cell
Exec=systemctl --user start cnc-force-ui.service
Icon=utilities-system-monitor
Terminal=false
END
done
systemctl --user daemon-reload

cat <<END
Installed. It starts by itself at the next boot.
  Start it now:  systemctl --user start cnc-force-ui
  Stop it:       systemctl --user stop cnc-force-ui     (or Menu, then Close to desktop, on the screen)
  See its log:   journalctl _SYSTEMD_USER_UNIT=cnc-force-ui.service -n 50
Stop it before running load_cell.py: only one program can use the sensor at a time.
END
