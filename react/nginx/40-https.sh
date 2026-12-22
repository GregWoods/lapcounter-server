#!/bin/sh
# Run by the nginx image at start. Without a certificate the container serves HTTP only,
# since nginx refuses to start on a missing certificate file.
CERTS=/etc/nginx/certs
CONF=/etc/nginx/conf.d/https.conf

rm -f "$CONF"
[ -f "$CERTS/fullchain.pem" ] && [ -f "$CERTS/privkey.pem" ] || exit 0

# The variables and resolver let nginx start while api or mosquitto are still down.
cat > "$CONF" <<'NGINX'
server {
    listen 443 ssl;
    server_name _;

    ssl_certificate     /etc/nginx/certs/fullchain.pem;
    ssl_certificate_key /etc/nginx/certs/privkey.pem;

    resolver 127.0.0.11 valid=10s;
    client_max_body_size 10m;

    location /backend/ {
        set $api http://api:8000;
        rewrite ^/backend/(.*)$ /$1 break;
        proxy_pass $api;
        proxy_set_header Host $host;
        # FastAPI's trailing-slash redirects point at plain http:// without the prefix.
        proxy_redirect ~^https?://[^/]+/(.*)$ /backend/$1;
    }

    location = /mqtt {
        set $broker http://mosquitto:8080;
        proxy_pass $broker;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 1h;
    }

    include /etc/nginx/snippets/app.conf;
}
NGINX
