#!/bin/sh
# Gets or renews the Pi's HTTPS certificate and hands it to nginx. Run by
# lapcounter-cert.timer; safe to run by hand: sudo /opt/lapcounter/renew-cert.sh
# With no internet the renewal just fails and the current certificate stays.
set -eu

DIR="${LAPCOUNTER_DIR:-/opt/lapcounter}"
LEGO_IMAGE=goacme/lego:v5.10.3     # pinned: the command line changes between major versions

[ -f "$DIR/cert.env" ] || { echo "No $DIR/cert.env - HTTPS not set up."; exit 0; }
. "$DIR/cert.env"
: "${CERT_HOSTNAME:?set it in cert.env}" "${ACME_EMAIL:?}" "${DNS_PROVIDER:?}"

# Public resolver: a local DNS server that overrides your domain would hide the CNAME.
# 30: must stay well under a certificate's whole life (45 days from 2028), or every run renews.
status=0
docker run --rm --env-file "$DIR/cert.env" -v "$DIR/lego:/data" "$LEGO_IMAGE" run \
    --path /data --accept-tos --email "$ACME_EMAIL" --domains "$CERT_HOSTNAME" \
    --dns "$DNS_PROVIDER" --dns.resolvers 1.1.1.1:53 --renew-days 30 \
    ${ACME_SERVER:+--server "$ACME_SERVER"} || status=$?

new="$DIR/lego/certificates/$CERT_HOSTNAME"
if [ -f "$new.crt" ] && [ -f "$new.key" ] && ! cmp -s "$new.crt" "$DIR/certs/fullchain.pem"; then
    mkdir -p "$DIR/certs"
    cp "$new.key" "$DIR/certs/privkey.pem"
    chmod 600 "$DIR/certs/privkey.pem"
    cp "$new.crt" "$DIR/certs/fullchain.pem"
    # A graceful reload, so open pages stay connected. If react is down it reads them on start.
    docker exec react sh -c '/docker-entrypoint.d/40-https.sh && nginx -s reload' || true
    echo "Installed a new certificate for $CERT_HOSTNAME."
fi
# Tells the API the address for the welcome page's QR code, but only while it would work:
# a trusted certificate for this name, installed and in date, and a name that resolves to this machine.
ip=$(getent ahostsv4 "$CERT_HOSTNAME" | awk 'NR==1 {print $1}') || ip=
mkdir -p "$DIR/public"
if [ -z "${ACME_SERVER:-}" ] && cmp -s "$new.crt" "$DIR/certs/fullchain.pem" && [ -n "$ip" ] && hostname -I | tr ' ' '\n' | grep -qxF "$ip" &&
    openssl x509 -checkend 0 -noout -in "$DIR/certs/fullchain.pem" >/dev/null 2>&1; then
    echo "https://$CERT_HOSTNAME" > "$DIR/public/public_url"
else
    rm -f "$DIR/public/public_url"
fi
exit $status
