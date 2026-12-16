#!/bin/bash
# Run on the Docker host from a trusted ForgeSlice project. Never mount docker.sock.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
exec 9> .forge-update.lock
flock -n 9 || { echo "Another update is running." >&2; exit 1; }
case "${1:---poll}" in
  --poll|--update|--rollback|--rescue) mode=${1:---poll} ;;
  *) echo 'Usage: bash tools/update-orca.sh [--poll|--update|--rollback|--rescue]' >&2; exit 2 ;;
esac
compose=(docker compose --profile studio)
# This helper manages only locally built images. A stale timer must never
# replace a registry installation or report a fictitious local upgrade.
target=$("${compose[@]}" config --images forgeslice)
if [[ $target != forgeslice:local ]]; then
  [[ $mode == --poll ]] && exit 0
  echo 'Use the configured container image updater for this project.' >&2
  exit 1
fi
control() { "${compose[@]}" exec -T forgeslice python -m app.updates "$@"; }
pin() { docker run --rm --network none --entrypoint cat "$1" /opt/orca/forge.lock; }
valid_pin() { [[ $1 =~ ^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}\ [a-f0-9]{64}$ ]]; }
write_pin() {
  valid_pin "$1" || return 1
  printf '%s\n' "$1" >docker/.pin-new
  mv docker/.pin-new docker/orca.local
}
services=(forgeslice)
studio=off
if [[ -n $("${compose[@]}" ps -q studio) ]]; then
  services+=(studio)
  studio=studio
fi
restart() {
  "${compose[@]}" up -d --no-build --pull never --force-recreate --wait --wait-timeout 180 "${services[@]}"
}
previous=""
if docker image inspect forgeslice:previous >/dev/null 2>&1; then
  previous=$(pin forgeslice:previous)
  valid_pin "$previous" || exit 1
fi
if [[ $mode == --rescue ]]; then
  # Explicit offline recovery only. Operator first confirms the server is idle.
  [[ -n $previous ]] || { echo 'No previous image.' >&2; exit 1; }
  docker tag forgeslice:previous forgeslice:local
  write_pin "$previous"
  restart
  control mark restored
  exit
fi
plan=$(control plan "${previous%% *}" "$studio")
case "$mode" in
  --poll)
    [[ -n $plan ]] || exit 0
    [[ $plan =~ ^(auto|update|rollback)\ [0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}$ ]] || exit 1
    action=${plan%% *}
    wanted=${plan#* }
    ;;
  --update) action=update; wanted="" ;;
  --rollback) action=rollback; wanted="" ;;
esac
if [[ $action == auto && $studio == studio ]]; then exit 0; fi
container=$("${compose[@]}" ps -q forgeslice)
current=$(docker inspect --format '{{.Image}}' "$container")
before=$(pin "$current")
valid_pin "$before" || exit 1
# Unreachable or non-idle printers defer both scheduled and phone requests.
control idle || { rc=$?; if [[ $rc == 3 ]]; then echo 'Waiting for an idle workshop.'; exit 0; fi; exit "$rc"; }
switching=0
failed() {
  trap - ERR
  if [[ $switching == 1 ]]; then
    echo "Health check failed. Restoring prior image." >&2
    docker tag "$current" forgeslice:local
    write_pin "$before"
    restart
    control mark restored
  else
    control mark failed || true
  fi
  exit 1
}
trap failed ERR
if [[ $action == rollback ]]; then
  if [[ -z $previous || ( -n $wanted && $wanted != "${previous%% *}" ) ]]; then failed; fi
  control pause-auto
  candidate=$(docker image inspect --format '{{.Id}}' forgeslice:previous)
  next=$previous
else
  # A separate clean process reads the official feed with no volumes or app credentials.
  next=$(docker run --rm --entrypoint python "$current" -m app.updates latest)
  valid_pin "$next" || failed
  version=${next%% *}
  if [[ -n $wanted && $wanted != "$version" ]]; then
    echo 'The release changed. Check again before upgrading.' >&2
    failed
  fi
  if [[ $version == "${before%% *}" ]]; then
    echo "Already on OrcaSlicer $version."
    control mark done
    exit 0
  fi
  if [[ $(printf '%s\n' "${before%% *}" "$version" | sort -V | tail -n1) != "$version" ]]; then failed; fi
  control mark building
  docker build --target production --build-arg "ORCA_VERSION=$version" \
    --build-arg "ORCA_SHA256=${next#* }" -t forgeslice:candidate .
  candidate=$(docker image inspect --format '{{.Id}}' forgeslice:candidate)
  [[ $(pin "$candidate") == "$next" ]] || failed
fi
# The existing service stays live while building. Recheck immediately before the switch.
if [[ $mode == --poll && $(control plan "${previous%% *}" "$studio") != "$plan" ]]; then
  control mark waiting
  exit 0
fi
control reserve || { rc=$?; if [[ $rc == 3 ]]; then exit 0; fi; failed; }
docker tag "$current" forgeslice:prior
switching=1
docker tag "$candidate" forgeslice:local
restart
[[ $(docker inspect --format '{{.Image}}' "$("${compose[@]}" ps -q forgeslice)") == "$candidate" ]] || failed
write_pin "$next"
docker tag "$current" forgeslice:previous
control mark done "${before%% *}"
switching=0
echo "OrcaSlicer ${next%% *} is healthy. Retained ${before%% *} for rollback."
