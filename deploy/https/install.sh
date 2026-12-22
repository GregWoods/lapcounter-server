#!/bin/sh
# Run on the Pi, with internet:  sudo sh install.sh
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
DIR=/opt/lapcounter

install -m 755 "$HERE/renew-cert.sh" "$DIR/renew-cert.sh"
[ -f "$DIR/cert.env" ] || install -m 600 "$HERE/cert.env.example" "$DIR/cert.env"
mkdir -p "$DIR/certs" "$DIR/lego"
chmod 700 "$DIR/lego"
install -m 644 "$HERE/lapcounter-cert.service" "$HERE/lapcounter-cert.timer" /etc/systemd/system/
# Pulled now, while there is certainly internet.
docker pull "$(sed -n 's/^LEGO_IMAGE=\([^ ]*\).*/\1/p' "$DIR/renew-cert.sh")"
systemctl daemon-reload
systemctl enable --now lapcounter-cert.timer

echo "Now edit $DIR/cert.env, then run: sudo $DIR/renew-cert.sh"
