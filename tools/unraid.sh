#!/bin/bash
# Host-only commands. The app cannot execute this script or access Docker.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
compose=(docker compose --profile studio)
usage() {
  printf '%s\n' \
    'bash tools/unraid.sh install [--bind 192.168.1.50] [--web-only] [--timer]' \
    'bash tools/unraid.sh restore-empty /absolute/path/to/verified/snapshot' \
    'bash tools/unraid.sh timer-on | timer-off | status' \
    'bash tools/unraid.sh backup /absolute/private/backup/directory'
}
die() { echo "$*" >&2; exit 1; }
acquire_lock() {
  exec 9> .forge-update.lock
  flock -n 9 || die "An image change or backup is running."
}
require_local_build() {
  local target
  target=$("${compose[@]}" config --images forgeslice)
  [[ $target == forgeslice:local ]] || die "This project uses a prebuilt image. Update it through your container manager. See docs/registry.md."
}
control() { "${compose[@]}" exec -T forgeslice python -m app.updates "$@"; }
timer_dir=/boot/config/plugins/forgeslice
cron_file=$timer_dir/forgeslice.cron
refresh=/usr/local/sbin/update_cron
timer() {
  local action=$1
  [[ $EUID == 0 && -f /etc/unraid-version && -x $refresh && -d /boot/config/plugins ]] || die "Use this option on the Unraid host. Other Linux servers can schedule tools/update-orca.sh --poll with cron."
  [[ ! -L $timer_dir && ! -L $cron_file && ! -L $cron_file.disabled ]] || die "Unexpected link at timer location."
  local marker='# ForgeSlice managed Orca timer v1'
  if [[ -e $cron_file && $(head -n 1 "$cron_file") != "$marker" ]]; then
    die "There is already an unrelated schedule at $cron_file. No changes made."
  fi
  if [[ $action == off ]]; then
    if [[ -f $cron_file ]]; then
      mv "$cron_file" "$cron_file.disabled"
      if ! "$refresh"; then mv "$cron_file.disabled" "$cron_file"; "$refresh"; die "Timer removal failed."; fi
    fi
    echo "The managed timer is off. Any separately configured User Scripts entry is unchanged."
    return
  fi
  require_local_build
  [[ $root =~ ^/mnt/[a-zA-Z0-9_./-]+$ ]] || die "For cron use a private path under /mnt with letters, digits, dots, dashes and underscores."
  # Do not register a privileged scheduled script from a writable public checkout.
  local path
  for path in . tools tools/update-orca.sh docker Dockerfile compose.yaml .env compose.override.yaml; do
    if [[ $path == .env || $path == compose.override.yaml ]]; then
      [[ -e $path || -L $path ]] || continue
    fi
    [[ -O $path && ! -L $path && $(stat -c %a "$path") =~ [0145][0145]$ ]] || die "Use a private, root-owned checkout without group or other write access. Check $path."
  done
  command -v flock >/dev/null
  docker compose version >/dev/null
  mkdir -p "$timer_dir"
  local temp
  temp=$(mktemp "$timer_dir/.forge-XXXXXX")
  printf '%s\n' "$marker" "*/5 * * * * test -f '$root/tools/update-orca.sh' && (cd '$root' && /bin/bash tools/update-orca.sh --poll) 2>&1 | logger -t forgeslice" > "$temp"
  if [[ -f $cron_file ]] && ! cmp -s "$temp" "$cron_file"; then
    rm -f "$temp"
    die "Timer points to a different checkout. Run timer-off there before moving it."
  fi
  if [[ -f $cron_file ]]; then
    rm -f "$temp"
    "$refresh"
  else
    mv "$temp" "$cron_file"
    if ! "$refresh"; then mv "$cron_file" "$cron_file.disabled"; "$refresh"; die "Timer activation failed."; fi
  fi
  echo 'Unraid will check the phone queue every five minutes. Choose the update policy in Settings.'
  bash tools/update-orca.sh --poll
}
private_ip() {
  local v=$1 part
  [[ $v =~ ^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|127\.) ]] || return 1
  [[ $v =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || return 1
  for part in ${v//./ }; do (( 10#$part <= 255 )) || return 1; done
}
install_app() {
  local addr=127.0.0.1 gui=yes poll=no
  while (( $# )); do
    case $1 in
      --studio) gui=yes ;; # compatible with earlier installs
      --web-only) gui=no ;;
      --timer) poll=yes ;;
      --bind) shift; addr=${1:-}; private_ip "$addr" || die "Provide a private IPv4 address after --bind." ;;
      *) usage; exit 2 ;;
    esac
    shift
  done
  docker compose version >/dev/null
  acquire_lock
  if [[ ! -e .env ]]; then
    (umask 077; set -C; sed "s/^FORGESLICE_BIND=.*/FORGESLICE_BIND=$addr/" .env.example > .env)
  else
    echo 'Keeping the existing .env, including the server address and volume.'
  fi
  "${compose[@]}" config --quiet
  require_local_build
  local services=(forgeslice) prior_services=(forgeslice)
  if [[ -n $("${compose[@]}" ps -q studio) ]]; then
    [[ $gui == yes ]] || die 'Save work and stop studio before installing in web-only mode.'
    prior_services+=(studio)
  fi
  if [[ $gui == yes ]]; then services+=(studio); fi
  local previous=""
  if [[ -n $("${compose[@]}" ps -q forgeslice) ]]; then
    previous=$(docker inspect --format '{{.Image}}' "$("${compose[@]}" ps -q forgeslice)")
    if control idle >/dev/null 2>&1; then :
    elif "${compose[@]}" exec -T forgeslice test -f app/updates.py; then
      die 'Check the printer queue, active desktop and jobs. Retry when idle.'
    else
      echo 'Upgrading an older release. Verify that your printers are idle.'
    fi
  fi
  "${compose[@]}" build forgeslice
  if [[ -n $previous ]]; then
    if "${compose[@]}" exec -T forgeslice test -f app/updates.py; then
      control reserve || { docker tag "$previous" forgeslice:local; die "Printer or queue busy. Try again when idle."; }
    fi
    docker tag "$previous" forgeslice:prior
  fi
  if ! "${compose[@]}" up -d --no-build --pull never --wait --wait-timeout 240 "${services[@]}"; then
    if [[ -n $previous ]]; then
      docker tag "$previous" forgeslice:local
      if [[ "${#prior_services[@]}" == 1 && "${#services[@]}" -gt 1 ]]; then "${compose[@]}" stop studio || true; fi
      "${compose[@]}" up -d --no-build --pull never --wait --wait-timeout 240 "${prior_services[@]}"
      control mark restored || true
    fi
    die "New deployment failed its health check. Inspect docker compose ps."
  fi
  if [[ -n $previous ]]; then control mark done; fi
  "${compose[@]}" ps
  echo 'On a fresh install, read the generated key privately with docker compose exec forgeslice cat /data/access-key'
  flock -u 9
  if [[ $poll == yes ]]; then timer on; fi
}
resume_services() {
  "${compose[@]}" start "${running[@]}" >/dev/null || return 1
  for _ in {1..60}; do
    if control release >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  echo 'Check docker compose ps and restart ForgeSlice.' >&2
  return 1
}
backup() {
  local dest=${1:-}
  [[ $dest == /* && -d $dest ]] || die "Supply an existing private absolute backup directory outside the checkout and app data."
  dest=$(realpath "$dest")
  [[ "$dest/" != "$root/"* ]] || die 'Keep backups outside the source directory.'
  acquire_lock
  local web desk image source mounts container
  web=$("${compose[@]}" ps -q forgeslice)
  desk=$("${compose[@]}" ps --all -q studio)
  [[ -n $web ]] || die 'Start ForgeSlice before using the backup command.'
  image=$(docker inspect --format '{{.Image}}' "$web")
  for container in "$web" "$desk"; do
    [[ -n $container ]] || continue
    mounts=$(docker inspect --format '{{range .Mounts}}{{println .Source}}{{end}}' "$container")
    [[ -n $mounts ]] || die 'Cannot identify storage mounts.'
    while IFS= read -r source; do
      [[ -n $source ]] || continue
      source=$(realpath -m "$source")
      [[ "$dest/" != "$source/"* ]] || die 'Choose a destination outside all application volumes.'
    done <<< "$mounts"
  done
  running=(forgeslice)
  if [[ -n $("${compose[@]}" ps -q studio) ]]; then running+=(studio); fi
  umask 077
  local out
  out=$(mktemp -d "$dest/ForgeSlice-$(date +%Y%m%d-%H%M%S)-XXXXXX")
  control reserve || { rmdir "$out"; die 'Wait for an idle workshop and close the desktop before backing up.'; }
  trap 'resume_services' EXIT
  "${compose[@]}" stop "${running[@]}"
  docker run --rm --network none --volumes-from "$web:ro" --entrypoint tar "$image" -czf - -C / data exchange > "$out/workshop.tar.gz"
  if [[ -n $desk ]]; then
    docker run --rm --network none --volumes-from "$desk:ro" --entrypoint tar "$image" --exclude='studio/.cache' -czf - -C / studio > "$out/desktop.tar.gz"
  fi
  if [[ -f .env ]]; then cp .env "$out/environment"; fi
  if [[ -f compose.override.yaml ]]; then cp compose.override.yaml "$out/compose.override.yaml"; fi
  docker run --rm --network none --entrypoint cat "$image" /opt/orca/forge.lock > "$out/orca.local"
  trap - EXIT
  resume_services
  (cd "$out"; for archive in *.tar.gz; do tar -tzf "$archive" >/dev/null; done
   sha256sum -- * > .checksums; mv .checksums SHA256SUMS; sha256sum -c SHA256SUMS)
  echo "Private snapshot verified at $out. Protect it like a password."
}
restore_empty() {
  local snap=${1:-} web desk image container state
  [[ $snap == /* && -d $snap && -s $snap/SHA256SUMS ]] || die 'Supply a completed private snapshot directory.'
  acquire_lock
  snap=$(realpath "$snap")
  (cd "$snap"
   sha256sum -c --strict SHA256SUMS
   for file in workshop.tar.gz desktop.tar.gz; do
     if [[ $file == desktop.tar.gz && ! -e $file ]]; then continue; fi
     [[ -f $file && ! -L $file ]] || die "Missing archive or unexpected link."
     grep -Fxq -- "$(sha256sum -- "$file")" SHA256SUMS || die 'Archive is not covered by the manifest.'
     tar -tzf "$file" >/dev/null
   done)
  web=$("${compose[@]}" ps --all -q forgeslice)
  desk=$("${compose[@]}" ps --all -q studio)
  [[ -n $web && ( -n $desk || ! -e $snap/desktop.tar.gz ) ]] || die 'Create the stopped containers first.'
  for container in "$web" "$desk"; do
    [[ -n $container ]] || continue
    state=$(docker inspect --format '{{.State.Status}}' "$container")
    [[ $state == created || $state == exited ]] || die 'Restore requires stopped services and empty storage.'
  done
  image=$(docker inspect --format '{{.Image}}' "$web")
  local restore=(docker run -i --rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only)
  local empty='for d do test -d "$d" && test -r "$d" && test -w "$d" && test -z "$(ls -A "$d")" || exit 1; done'
  "${restore[@]}" --volumes-from "$web" --entrypoint sh "$image" -ec "$empty" sh /data /exchange </dev/null || die 'Data and exchange storage must be empty and writable.'
  if [[ -f $snap/desktop.tar.gz ]]; then
    "${restore[@]}" --volumes-from "$desk" --entrypoint sh "$image" -ec "$empty" sh /studio </dev/null || die 'Desktop storage must be empty and writable.'
  fi
  "${restore[@]}" --volumes-from "$web" --entrypoint tar "$image" -xkzf - -C / data exchange < "$snap/workshop.tar.gz"
  if [[ -f $snap/desktop.tar.gz ]]; then
    "${restore[@]}" --volumes-from "$desk" --entrypoint tar "$image" -xkzf - -C / studio < "$snap/desktop.tar.gz"
  fi
  echo 'Files restored. Services remain stopped. Review your settings and follow the startup steps in docs/updates.md.'
}
case "${1:-}" in
  install) shift; install_app "$@" ;;
  timer-on) timer on ;;
  timer-off) timer off ;;
  status) "${compose[@]}" ps; if [[ -e $cron_file ]]; then echo "Managed timer installed"; else echo "No managed timer"; fi ;;
  restore-empty) restore_empty "${2:-}" ;;
  backup) backup "${2:-}" ;;
  *) usage; exit 2 ;;
esac
