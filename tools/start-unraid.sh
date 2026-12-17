#!/bin/bash
# Run from the extracted ForgeSlice folder. No firmware or host configuration changes.
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose version >/dev/null
if [ ! -f .env ]; then
  ip="${1:-127.0.0.1}"
  if ! [[ "$ip" =~ ^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|127\.)[0-9.]+$ ]]; then
    echo "Supply the Unraid server's private LAN IPv4 address. No changes made." >&2
    exit 1
  fi
  umask 077
  sed "s/^FORGESLICE_BIND=.*/FORGESLICE_BIND=$ip/" .env.example > .env
else
  echo 'Keeping your existing .env and storage settings.'
fi
docker compose --profile simulator config --quiet
docker compose --profile simulator up -d --build --wait --wait-timeout 240
docker compose ps
docker compose logs --tail=20 forgeslice
printf '\nOpen the address shown above on your trusted network. For first-time setup, read the code privately with docker compose exec forgeslice cat /data/setup-code.\n'
printf 'For a dry run choose Add printer, K1 Max, then http://simulator:17125 as the Moonraker URL.\n'
