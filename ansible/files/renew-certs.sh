#!/bin/sh
# Renew Let's Encrypt certificate and reload the edge nginx.
set -eu
cd /opt/forge-infra
docker compose --profile certbot run --rm certbot renew --webroot -w /var/www/certbot --quiet
docker compose exec -T nginx nginx -s reload
