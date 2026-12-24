#!/bin/sh
# Writes infrastructure/.env with fresh random secrets. Never overwrites an existing one:
# replacing PF_ENCRYPTION_KEY would make stored documents unreadable.
set -eu
cd "$(dirname "$0")"
[ -e .env ] && { echo "infrastructure/.env already exists; nothing changed" >&2; exit 1; }
umask 077
cat > .env <<EOF
POSTGRES_PASSWORD=$(openssl rand -hex 24)
PF_SECRET_KEY=$(openssl rand -hex 32)
PF_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
PF_TELEMATICS_SECRET=$(openssl rand -hex 32)
PF_PAYMENT_WEBHOOK_SECRET=$(openssl rand -hex 32)
# Moves the synthetic demo vehicles along their routes; positions are marked as simulated.
PF_SIMULATE_TELEMATICS=false
# Host name for the "public" profile, which obtains a TLS certificate.
PF_DOMAIN=localhost
# Optional: raster tiles for the tracking map, e.g. https://tiles.example.com/{z}/{x}/{y}.png
PF_MAP_TILE_URL=
# Optional: e-mail notifications
PF_SMTP_HOST=
PF_SMTP_USER=
PF_SMTP_PASSWORD=
PF_SMTP_FROM=
EOF
echo "Created infrastructure/.env"
