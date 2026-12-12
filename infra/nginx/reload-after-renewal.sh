#!/bin/sh
set -eu

if [ "${RENEWED_LINEAGE:-}" = /etc/letsencrypt/live/trade.sanehajiha.ir ]; then
    /usr/sbin/nginx -t
    /usr/bin/systemctl reload nginx.service
fi
