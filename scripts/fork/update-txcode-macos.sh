#!/bin/bash
# Fork-only (Tx Code): updates the installed Tx Code macOS app from Coriou/txcode nightly
# prereleases. It is not scripts/install.sh and never installs official T3 Code.
set -euo pipefail

usage() {
  cat <<'HELP'
Usage: update-txcode-macos.sh [command] [options]

Installs the newest Tx Code nightly for this Mac after backing up your app data.

Commands:
  update          Default. Download, verify, quit Tx Code, back up, install, reopen.
  status          Show the installed and latest versions and the backups on disk.
  rollback [ID]   Restore an earlier app and its data. Current state is set aside first.
  prune-legacy    Delete backups made by older versions of this script (asks first).

Options:
  -y, --yes       Answer yes to every question.
  -n, --dry-run   Show what would happen without changing anything.
  --version TAG   Install this release tag instead of the newest nightly.
  --force         Reinstall even when already up to date.
  --accept-pending  Roll back even if the backup has enabled schedules or pending work.
  -h, --help      Show this help.

Backups live in ~/Library/Application Support/txcode-desktop-backups; the newest 3
are kept, and any backup of 2 GB or more stays until you remove it. They are slow,
checked full copies, and the update stops if the disk stalls. They hold databases, settings, secrets, attachments, usage history,
desktop storage and the previous app. Worktrees, logs and other caches are never
copied or changed.

Exit codes: 0 done or up to date, 1 error, 2 usage, 3 cancelled, 4 Tx Code still
running, 5 download or checksum failed, 6 safety check failed, 7 not enough space.
HELP
}

readonly bundle_id=net.coriou.txcode
readonly backup_format=txcode-backup-v3
readonly keep_backups=3
# Cloning or deleting a multi-GB database may have frozen a Mac, so the updater does neither.
readonly copy_mb_s=40
big_kb=2097152 stall_limit=5
readonly E_FAIL=1 E_USAGE=2 E_CANCEL=3 E_RUNNING=4 E_NETWORK=5 E_SAFETY=6 E_SPACE=7
# What first-launch migrations can change. Worktrees, logs, caches and browser artifacts are excluded.
readonly databases=(statev2.sqlite state.sqlite)
readonly userdata_entries=(settings.json client-settings.json tx-alerts.json desktop-settings.json
  connection-catalog.json saved-environments.json environment-id keybindings.json
  keybindings-migrations secrets themes attachments)
# Each version reads its own usage cache and deletes older ones. It is the only record of usage
# whose transcripts are gone, so an older app needs its own file back.
usage_caches() {
  local path
  for path in "$1"/usage-scan-cache*.json "$1"/usage-scan-cache*.json.changes; do
    [ ! -f "$path" ] || printf '%s\n' "${path##*/}"
  done
}
# Electron storage the web client migrates: IndexedDB caches and localStorage drafts.
readonly desktop_entries=("Local Storage" IndexedDB WebStorage "Local State" Preferences Cookies)

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ] && [ "${TERM:-}" != dumb ]; then
  c_bold=$'\033[1m' c_red=$'\033[31m' c_green=$'\033[32m' c_yellow=$'\033[33m' c_off=$'\033[0m'
else
  c_bold='' c_red='' c_green='' c_yellow='' c_off=''
fi
step() { printf '%s==>%s %s\n' "$c_bold" "$c_off" "$*"; }
info() { printf '    %s\n' "$*"; }
row() { printf '  %-10s %s\n' "$1" "$2"; }
success() { printf '%s%s%s\n' "$c_green" "$*" "$c_off"; }
warn() { printf '%swarning:%s %s\n' "$c_yellow" "$c_off" "$*" >&2; }
die() {
  local code=$1
  shift
  printf '%serror:%s %s\n' "$c_red" "$c_off" "$*" >&2
  exit "$code"
}

command=update yes=0 dry_run=0 force=0 accept_pending=0 want_tag='' rollback_id='' command_given=0
script_path="$(cd "$(dirname "$0")" && pwd -P)/${0##*/}"
invocation="/bin/bash $(printf '%q' "$script_path")"
for arg in "$@"; do invocation+=" $(printf '%q' "$arg")"; done
is_id() { [[ $1 =~ ^[0-9]{8}T[0-9]{6}Z$ ]]; }
while [ $# -gt 0 ]; do
  case $1 in
    update | status | rollback | prune-legacy)
      [ "$command_given" = 0 ] || die $E_USAGE "Only one command is allowed. See --help."
      command=$1 command_given=1
      ;;
    -y | --yes) yes=1 ;;
    -n | --dry-run) dry_run=1 ;;
    --force) force=1 ;;
    --accept-pending) accept_pending=1 ;;
    --version)
      [ $# -ge 2 ] || die $E_USAGE '--version needs a release tag, for example v0.1.6-nightly.20261030.3919.'
      want_tag=$2
      shift
      ;;
    --version=*) want_tag=${1#*=} ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      if [ "$command" = rollback ] && [ -z "$rollback_id" ] && is_id "$1"; then
        rollback_id=$1
      else
        die $E_USAGE "Unknown argument: $1. See --help."
      fi
      ;;
  esac
  shift
done
if [ -n "$want_tag" ] && ! [[ $want_tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; then
  die $E_USAGE "Not a release tag: $want_tag"
fi

[ "$(uname -s)" = Darwin ] || die $E_FAIL 'This updater runs on macOS only.'
case "$(uname -m)" in
  x86_64) arch=x64 machine=x86_64 ;;
  arm64) arch=arm64 machine=arm64 ;;
  *) die $E_FAIL 'Unsupported Mac architecture.' ;;
esac

api=https://api.github.com/repos/Coriou/txcode
web=https://github.com/Coriou/txcode
apps=/Applications
root="$HOME/Library/Application Support/txcode-desktop-backups"
data1="$HOME/.txcode"
data2="$HOME/Library/Application Support/txcode-v2"
process_file='' quit_timeout=30 ancestry_file='' start_pid=$PPID
if [ "${TXCODE_UPDATE_FIXTURE:-}" = 1 ]; then
  sandbox=${TXCODE_UPDATE_FIXTURE_ROOT:?Fixture root required}
  [ -d "$sandbox" ] && [ ! -L "$sandbox" ] || die $E_FAIL 'Invalid fixture root.'
  sandbox=$(cd "$sandbox" && pwd -P)
  case "$sandbox" in /private/tmp/* | /tmp/* | /var/folders/* | /private/var/folders/*) ;; *) die $E_FAIL 'Fixture root must be temporary.' ;; esac
  apps=${TXCODE_UPDATE_APPS:?Fixture apps required}
  root=${TXCODE_UPDATE_BACKUPS:?Fixture backups required}
  process_file=${TXCODE_UPDATE_PS:?Fixture process listing required}
  data1="$sandbox/home/.txcode"
  data2="$sandbox/home/Library/Application Support/txcode-v2"
  for path in "$apps" "$root" "$process_file" "$data1" "$data2"; do
    case "$path" in "$sandbox"/*) ;; *) die $E_FAIL 'Unsafe fixture path.' ;; esac
    [ ! -L "$path" ] || die $E_FAIL 'Fixture symlink refused.'
  done
  api=${TXCODE_UPDATE_API:-$api}
  big_kb=${TXCODE_UPDATE_BIG_KB:-$big_kb}
  stall_limit=${TXCODE_UPDATE_STALL:-$stall_limit}
  quit_timeout=${TXCODE_UPDATE_QUIT_TIMEOUT:-$quit_timeout}
  ancestry_file=${TXCODE_UPDATE_ANCESTRY:-/dev/null}
  start_pid=${TXCODE_UPDATE_START_PID:-$PPID}
fi

mutating=0
if [ "$dry_run" = 0 ] && [ "$command" != status ]; then mutating=1; fi
if [ "$mutating" = 1 ] && [ "$yes" = 0 ] && [ ! -t 0 ]; then
  die $E_USAGE 'No terminal to ask questions on. Run this in Terminal, or pass --yes.'
fi

umask 077
created=$(mktemp -d "${TMPDIR:-/tmp}/txcode-update.XXXXXXXX") || die $E_FAIL 'Cannot create a temporary directory.'
tmp=$(cd "$created" && pwd -P)
mounted=0 locked=0 stage='' backup='' watch_pid='' check_pid=''
# Only ever remove the directory mktemp just created.
workdir_ok() {
  [ -d "$tmp" ] && [ ! -L "$tmp" ] || return 1
  case "${tmp##*/}" in txcode-update.*) return 0 ;; *) return 1 ;; esac
}
as_needed() { if [ -w "$apps" ]; then "$@"; else sudo "$@"; fi; }
app_move() { as_needed mv "$1" "$2"; }
cleanup() {
  local status=$?
  trap - EXIT
  local pid
  for pid in $check_pid $watch_pid; do
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  done
  if [ "$mounted" = 1 ]; then
    hdiutil detach "$tmp/mount" -quiet 2>/dev/null || hdiutil detach "$tmp/mount" -force -quiet 2>/dev/null || true
    if mount | grep -F " on $tmp/mount " >/dev/null 2>&1; then
      warn "The disk image is still mounted. Detach it with: hdiutil detach \"$tmp/mount\""
    else
      mounted=0
    fi
  fi
  if [ -n "$stage" ] && { [ -e "$stage" ] || [ -L "$stage" ]; }; then as_needed rm -rf "$stage" || true; fi
  if [ "$status" != 0 ] && [ "$command" = rollback ] && [ -f "$root/.rollback-in-progress" ]; then
    warn "The rollback stopped midway. Keep Tx Code closed and run 'rollback ${rollback_id:-ID}' again to finish it."
  elif [ "$status" != 0 ] && [ -n "$backup" ] && [ -d "$backup" ] && [ ! -f "$backup/complete" ]; then
    warn "Incomplete backup ${backup##*/} cannot be restored. It was left in $root."
  fi
  if [ "$mounted" = 0 ] && workdir_ok; then rm -rf "$tmp"; fi
  if [ "$locked" = 1 ]; then rm -f "$root/.updater-lock/pid" && rmdir "$root/.updater-lock" || true; fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM

# ---- helpers ---------------------------------------------------------------

json() { plutil -extract "$2" raw -o - "$1" 2>/dev/null; }
plist() { plutil -extract "$2" raw -o - "$1/Contents/Info.plist" 2>/dev/null; }
bundle_version() { [ "$(plist "$1" CFBundleIdentifier)" = "$bundle_id" ] && plist "$1" CFBundleShortVersionString; }
human_kb() { awk -v k="$1" 'BEGIN { if (k >= 1048576) printf "%.1f GB", k / 1048576; else if (k >= 1024) printf "%.0f MB", k / 1024; else printf "%d KB", k }'; }
size_kb() { du -sk "$1" | awk '{print $1}'; }
fetch() {
  local mode=$1
  shift
  curl "$mode" -fL --connect-timeout 15 --speed-limit 1024 --speed-time 60 --max-time 1800 \
    --max-filesize 2147483648 -H 'User-Agent: Tx-Code-macOS-updater' "$1" -o "$2"
}
ask() {
  local answer
  [ "$yes" = 0 ] || return 0
  if [ "$2" = y ]; then printf '%s [Y/n] ' "$1"; else printf '%s [y/N] ' "$1"; fi
  IFS= read -r answer || return 1
  case $answer in
    '') [ "$2" = y ] ;;
    [yY] | [yY][eE][sS]) return 0 ;;
    *) return 1 ;;
  esac
}

# The bundled server keeps running after the window closes, so match every process in the bundle.
app_commands() {
  awk -v a="$apps/Tx Code.app/" -v b="$apps/Tx Code (Nightly).app/" \
    -v c="$apps/Tx Code.app.aside/" -v d="$apps/Tx Code (Nightly).app.aside/" -v e="$apps/.txcode-update." '
    { sub(/^[ \t]+/, ""); if (index($0, a) == 1 || index($0, b) == 1 || index($0, c) == 1 || index($0, d) == 1 || index($0, e) == 1) print }'
}
app_processes() {
  if [ -n "$process_file" ]; then app_commands <"$process_file"; else ps -axww -o command= | app_commands; fi
}
is_running() { [ -n "$(app_processes)" ]; }
# Prints "<ppid> <command>" for one process.
process_parent() {
  if [ -n "$ancestry_file" ]; then
    awk -v p="$1" '$1 == p { sub(/^[0-9]+ /, ""); print; exit }' "$ancestry_file"
  else
    ps -o ppid=,command= -p "$1" 2>/dev/null | sed 's/^[[:space:]]*//'
  fi
}
# True in Tx Code's integrated terminal, where quitting the app would kill this script mid-update.
inside_app() {
  local pid=$start_pid line hops=0
  while [[ $pid =~ ^[0-9]+$ ]] && [ "$pid" -gt 1 ] && [ "$hops" -lt 64 ]; do
    line=$(process_parent "$pid")
    [ -n "$line" ] || return 1
    if [ -n "$(printf '%s\n' "${line#* }" | app_commands)" ]; then return 0; fi
    pid=${line%% *}
    hops=$((hops + 1))
  done
  return 1
}
hand_off_to_terminal() {
  local script
  warn 'This is running inside Tx Code, which the update has to quit.'
  if ask 'Open Terminal and continue there?' y; then
    script=${invocation//\\/\\\\}
    script=${script//\"/\\\"}
    if osascript -e "tell application \"Terminal\" to do script \"$script\"" -e 'tell application "Terminal" to activate' >/dev/null 2>&1; then
      success 'Opened Terminal; continue there.'
      exit 0
    fi
  fi
  die $E_RUNNING "Not started. Run this from Terminal instead: $invocation"
}
ensure_stopped() {
  if launchctl list | awk '$3 == "net.coriou.txcode.service" && $1 ~ /^[0-9]+$/ { f = 1 } END { exit !f }'; then
    die $E_RUNNING 'The Tx Code background service (net.coriou.txcode.service) is running. Stop it, then run this again.'
  fi
  is_running || return 0
  step 'Quitting Tx Code'
  osascript -e "quit app id \"$bundle_id\"" >/dev/null 2>&1 || true
  local waited=0
  while is_running; do
    [ "$waited" -lt "$quit_timeout" ] || die $E_RUNNING "Tx Code did not quit within ${quit_timeout}s; a dialog may be waiting, or Terminal lacks permission to control it. Quit Tx Code with Cmd+Q, then run this again. Nothing was changed."
    sleep 1
    waited=$((waited + 1))
  done
}

find_app() {
  local path
  old='' installed_version=''
  for path in "$apps/Tx Code.app" "$apps/Tx Code (Nightly).app"; do
    [ -e "$path" ] || [ -L "$path" ] || continue
    [ ! -L "$path" ] || die $E_SAFETY "Refusing a symlinked app: $path"
    [ -z "$old" ] || die $E_SAFETY "Both $apps/Tx Code.app and $apps/Tx Code (Nightly).app exist. Move the one you do not use to the Trash, then run this again."
    old=$path
  done
  [ -z "$old" ] || installed_version=$(bundle_version "$old") || die $E_SAFETY "$old is not a Tx Code app."
}

identity() {
  local bundle=$1 expected=$2 executable description
  [ -d "$bundle" ] && [ ! -L "$bundle" ] || return 1
  [ "$(bundle_version "$bundle")" = "$expected" ] || return 1
  executable=$(plist "$bundle" CFBundleExecutable) || return 1
  case "$executable" in '' | */* | . | ..) return 1 ;; esac
  description=$(file -b "$bundle/Contents/MacOS/$executable") || return 1
  [[ $description == *Mach-O* && $description == *"$machine"* ]] || return 1
  [ -z "$(find "$bundle/Contents" \( -name app-update.yml -o -name dev-app-update.yml \) -print)" ] || return 1
  [ -f "$bundle/Contents/Resources/app.asar" ] || return 1
  # The packaged commit hash sits near the end of app.asar, so the whole archive is scanned.
  LC_ALL=C grep -aqE '"t3codeCommitHash"[[:space:]]*:[[:space:]]*"[0-9a-fA-F]{7,40}"' "$bundle/Contents/Resources/app.asar"
}

# ---- backups ---------------------------------------------------------------

backup_ids() {
  local path id
  [ -d "$root" ] || return 0
  for path in "$root"/*; do
    id=${path##*/}
    if is_id "$id" && [ -d "$path" ] && [ ! -L "$path" ]; then printf '%s\n' "$id"; fi
  done | sort -r
}
mget() { awk -F '\t' -v k="$2" '$1 == k { print $2; exit }' "$root/$1/manifest"; }
is_v3() { [ -f "$root/$1/manifest" ] && [ ! -L "$root/$1/manifest" ] && [ "$(mget "$1" format)" = "$backup_format" ]; }
is_complete() { is_id "$1" && [ -d "$root/$1" ] && [ ! -L "$root/$1" ] && is_v3 "$1" && [ -f "$root/$1/complete" ]; }
complete_ids() { backup_ids | while IFS= read -r id; do if is_complete "$id"; then printf '%s\n' "$id"; fi; done; }
legacy_ids() { backup_ids | while IFS= read -r id; do if ! is_v3 "$id"; then printf '%s\n' "$id"; fi; done; }
# Fails, keeping the backup, when it is too big to delete in one go.
remove_backup() {
  local kb
  is_id "$1" && [ ! -L "$root/$1" ] || die $E_SAFETY "Refusing to remove $root/$1."
  kb=$(size_kb "$root/$1")
  if [ "$kb" -ge "$big_kb" ]; then
    info "Kept backup $1 ($(human_kb "$kb")): deleting this much at once may stall the disk."
    return 1
  fi
  rm -rf "${root:?}/$1" 2>/dev/null || as_needed rm -rf "${root:?}/$1"
}
prune() {
  local protected=$1 kept=0 id
  while IFS= read -r id; do
    if [ "$kept" -lt "$keep_backups" ]; then
      kept=$((kept + 1))
    elif [ "$id" != "$protected" ]; then
      if remove_backup "$id"; then info "Removed old backup $id"; fi
    fi
  done < <(complete_ids)
}

# Copies a file or folder at a steady pace, reads the copy back and compares both SHA-256 sums.
# It never overwrites and never deletes; it stops at the first slow step or stall mark.
IFS= read -r -d '' slow_copy_perl <<'PERL' || true
use strict; use warnings;
use Digest::SHA; use Fcntl qw(:DEFAULT :mode); use IO::Handle; use Time::HiRes ();
my ($from, $to, $mb_s, $limit, $mark) = @ARGV;
$| = 1;
sub pump {
  my ($in, $out, $name, $total, $verb) = @_;
  my ($sum, $size, $shown) = (Digest::SHA->new(256), 0, 0);
  while (1) {
    my $start = Time::HiRes::time();
    my $got = sysread $in, my $data, 16 << 20;
    defined $got or die "cannot read $name: $!\n";
    last unless $got;
    for (my $sent = 0; $out && $sent < $got;) {
      my $n = syswrite $out, $data, $got - $sent, $sent;
      defined $n or die "cannot write the copy of $name: $!\n";
      $sent += $n;
    }
    !$out || $out->sync or die "cannot flush the copy of $name: $!\n";
    my $took = Time::HiRes::time() - $start;
    die sprintf("the disk took %.1f s for one step of %s\n", $took, $name) if $took > $limit;
    die "the disk stalled during the copy of $name\n" if -e $mark;
    $sum->add($data);
    $size += $got;
    if ($size - $shown >= 1 << 30) {
      printf "    %s: %.0f of %.0f GB %s\n", $name =~ s{.*/}{}r, $size / (1 << 30), $total / (1 << 30), $verb;
      $shown = $size;
    }
    my $rest = $got / ($mb_s * 1e6) - (Time::HiRes::time() - $start);
    Time::HiRes::sleep($rest) if $rest > 0;
  }
  return ($sum->hexdigest, $size);
}
sub copy {
  my ($src, $dst) = @_;
  my @was = lstat $src or die "cannot read $src: $!\n";
  if (S_ISLNK($was[2])) {
    symlink readlink($src), $dst or die "cannot create $dst: $!\n";
    return;
  }
  if (S_ISDIR($was[2])) {
    mkdir $dst, 0700 or die "cannot create $dst: $!\n";
    opendir my $dir, $src or die "cannot read $src: $!\n";
    copy("$src/$_", "$dst/$_") for sort grep { !/\A\.\.?\z/ } readdir $dir;
  } elsif (S_ISREG($was[2])) {
    sysopen my $in, $src, O_RDONLY or die "cannot read $src: $!\n";
    sysopen my $out, $dst, O_RDWR | O_CREAT | O_EXCL, 0600 or die "cannot create $dst: $!\n";
    # 48 is F_NOCACHE: read the copy back from the disk, not from memory.
    if ($^O eq "darwin") { fcntl $_, 48, 1 or die "fcntl: $!\n" for $in, $out }
    my ($sent, $size) = pump($in, $out, $src, $was[7], "copied");
    my @now = lstat $src or die "cannot read $src: $!\n";
    die "$src changed during the copy\n" if $size != $was[7] || $now[7] != $was[7] || $now[9] != $was[9];
    sysseek $out, 0, 0 or die "cannot read the copy of $src: $!\n";
    my ($back) = pump($out, undef, $src, $size, "checked");
    die "the copy of $src does not match (SHA-256)\n" if $back ne $sent;
    close $out or die "cannot close $dst: $!\n";
  } else {
    die "unexpected kind of file: $src\n";
  }
  chmod $was[2] & 07777, $dst or die "cannot set the mode of $dst: $!\n";
  utime $was[8], $was[9], $dst;
}
eval { copy($from, $to); 1 } or do { print STDERR "    Copy stopped: $@"; exit 1 };
PERL
# Times a small write every 5 s while the updater runs, and leaves a mark at the first slow one.
IFS= read -r -d '' stall_watch_perl <<'PERL' || true
use strict; use warnings; use IO::Handle; use Time::HiRes ();
my ($file, $limit, $mark, $parent) = @ARGV;
while (kill 0, $parent) {
  my $start = Time::HiRes::time();
  if (open my $out, ">", $file) { print $out "x" x 65536; $out->flush; $out->sync; close $out }
  if (Time::HiRes::time() - $start > $limit) { open my $out, ">", $mark; exit }
  sleep 5;
}
PERL
start_watch() {
  perl -e "$stall_watch_perl" "$tmp/stall-watch" "$stall_limit" "$tmp/stalled" "$$" >/dev/null 2>&1 &
  watch_pid=$!
  # Sleep would look like a stall.
  caffeinate -i -w "$$" >/dev/null 2>&1 &
}
# $1 says what state the updater leaves behind.
no_stall() { [ ! -e "$tmp/stalled" ] || die $E_SAFETY "The disk stopped answering for more than ${stall_limit}s. $1 Nothing was deleted. Do not retry before finding out why."; }
slow_copy() {
  perl -e "$slow_copy_perl" "$1" "$2" "$copy_mb_s" "$stall_limit" "$tmp/stalled" ||
    die $E_SAFETY "Copying ${1##*/} stopped. Nothing was replaced or deleted, and Tx Code is closed. Do not retry before finding out why."
}
same_disk() { [ ! -e "$1" ] || [ "$(df -P "$1" | awk 'NR == 2 { print $1 }')" = "$(df -P "$root" | awk 'NR == 2 { print $1 }')" ]; }
sources() {
  local name
  for name in "${databases[@]}"; do
    [ ! -f "$data1/userdata/$name" ] || printf '%s\n' "$data1/userdata/$name"
    [ ! -f "$data1/userdata/$name-wal" ] || printf '%s\n' "$data1/userdata/$name-wal"
  done
  for name in "${userdata_entries[@]}" $(usage_caches "$data1/userdata"); do [ ! -e "$data1/userdata/$name" ] || printf '%s\n' "$data1/userdata/$name"; done
  for name in "${desktop_entries[@]}"; do [ ! -e "$data2/$name" ] || printf '%s\n' "$data2/$name"; done
}
measure_backup() {
  local path
  for path in "$data1" "$data1/userdata" "$data2"; do [ ! -L "$path" ] || die $E_SAFETY "Refusing symlinked app data: $path"; done
  data_kb=$(sources | while IFS= read -r path; do size_kb "$path"; done | awk '{ s += $1 } END { print s + 0 }')
  # As much again as the copy: the first launch may rewrite the database.
  backup_kb=$((data_kb * 2 + 524288))
}
# Copying and reading back both run at copy_mb_s; SQLite's own check comes on top.
copy_label() { printf '%s, slow full copy (%s min or more)' "$(human_kb "$1")" "$(($1 * 2 / 1024 / copy_mb_s / 60 + 1))"; }
need_space() {
  local available
  available=$(df -Pk "$1" | awk 'NR == 2 { print $4 }')
  [[ $available =~ ^[0-9]+$ ]] || die $E_FAIL "Cannot read free space for $1."
  [ "$available" -ge "$2" ] || die $E_SPACE "Not enough free space for $3: need $(human_kb "$2"), have $(human_kb "$available"). Nothing was changed. Free some space (prune-legacy may help), then run this again."
}

new_backup() {
  local id
  id=$(date -u +%Y%m%dT%H%M%SZ)
  backup="$root/$id"
  mkdir "$backup" || die $E_FAIL 'A backup with this timestamp already exists; run this again in a second.'
  {
    printf 'format\t%s\nkind\t%s\ncreated\t%s\n' "$backup_format" "$1" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    printf 'app-name\t%s\napp-version\t%s\ntarget\t%s\n' "${old##*/}" "$installed_version" "$2"
    printf 'clone\tno\n'
  } >"$backup/manifest"
}
live_databases() {
  local name
  for name in "${databases[@]}"; do
    if [ -f "$data1/userdata/$name" ]; then
      printf '%s\n' "$name"
    elif [ -s "$data1/userdata/$name-wal" ]; then
      # Its WAL can hold committed changes.
      die $E_SAFETY "$name is missing but its write-ahead log is not. Nothing was replaced. Keep Tx Code closed and investigate before going on."
    fi
  done
}
# Runs SQLite's check on a copy, and stops it when the disk stalls.
check_copy() {
  # The checkpoint folds the copied WAL into the snapshot; Apple's SQLite keeps the emptied files.
  sqlite3 "$1" 'PRAGMA quick_check; PRAGMA wal_checkpoint(TRUNCATE);' >"$tmp/check" 2>&1 &
  check_pid=$!
  while kill -0 "$check_pid" 2>/dev/null; do
    no_stall 'Nothing was replaced and Tx Code is closed.'
    sleep 1
  done
  wait "$check_pid" || true
  check_pid=''
}
# Runs only while Tx Code is stopped, so each database and its WAL form a consistent pair.
snapshot_data() {
  local name names result
  step 'Backing up app data (slowly on purpose)'
  names=$(live_databases)
  mkdir "$backup/userdata" "$backup/desktop"
  for name in $names; do
    slow_copy "$data1/userdata/$name" "$backup/userdata/$name"
    # -shm is a rebuildable index and is not part of the database.
    [ ! -f "$data1/userdata/$name-wal" ] || slow_copy "$data1/userdata/$name-wal" "$backup/userdata/$name-wal"
    info "$name: copy read back, SHA-256 identical."
  done
  for name in "${userdata_entries[@]}" $(usage_caches "$data1/userdata"); do [ ! -e "$data1/userdata/$name" ] || slow_copy "$data1/userdata/$name" "$backup/userdata/$name"; done
  for name in "${desktop_entries[@]}"; do [ ! -e "$data2/$name" ] || slow_copy "$data2/$name" "$backup/desktop/$name"; done
  ! is_running || die $E_RUNNING 'Tx Code was opened during the backup. Quit it and run this again; nothing was replaced.'
  info 'Checking the backup with SQLite (reads every page; a large database can stay silent for 25 minutes).'
  for name in $names; do
    check_copy "$backup/userdata/$name"
    result=$(cat "$tmp/check")
    [[ $result == $'ok\n0|'* ]] && [ ! -s "$backup/userdata/$name-wal" ] ||
      die $E_SAFETY "The backup of $name failed SQLite's integrity check (${result%%$'\n'*}). Nothing was installed and your app is unchanged. The live database may be damaged: keep Tx Code closed and investigate before updating."
    rm -f "$backup/userdata/$name-wal" "$backup/userdata/$name-shm"
  done
  no_stall 'Nothing was replaced and Tx Code is closed.'
  date -u +%Y-%m-%dT%H:%M:%SZ >"$backup/complete"
  info "Backup ${backup##*/} verified."
}

# A rollback copies the chosen backup first, then only renames: current data moves into its own
# backup and the checked copy takes its place. No database is deleted or copied twice.
stage_restore() {
  local from=$1 name
  mkdir -p "$backup/userdata" "$backup/desktop" "$backup/restoring/userdata" "$backup/restoring/desktop"
  for name in "${databases[@]}" "${userdata_entries[@]}" $(usage_caches "$from/userdata"); do
    [ ! -e "$from/userdata/$name" ] || slow_copy "$from/userdata/$name" "$backup/restoring/userdata/$name"
  done
  for name in "${desktop_entries[@]}"; do
    [ ! -e "$from/desktop/$name" ] || slow_copy "$from/desktop/$name" "$backup/restoring/desktop/$name"
  done
  # Copied, not moved: a backup without usage history leaves the current one in place.
  for name in $(usage_caches "$data1/userdata"); do slow_copy "$data1/userdata/$name" "$backup/userdata/$name"; done
}
move_new() { if { [ -e "$1" ] || [ -L "$1" ]; } && [ ! -e "$2" ] && [ ! -L "$2" ]; then mv "$1" "$2"; fi; }
# Also finishes an interrupted run: whatever backup $1 does not hold yet is still in place.
set_aside() {
  local into="$root/$1" source=$2 name names result
  names=$(live_databases)
  for name in $names; do
    result=$(sqlite3 "$data1/userdata/$name" 'PRAGMA schema_version; PRAGMA wal_checkpoint(TRUNCATE);' 2>&1) || true
    [[ $result == *$'\n0|'* ]] && [ ! -s "$data1/userdata/$name-wal" ] ||
      die $E_SAFETY "The write-ahead log of $name could not be folded in (${result%%$'\n'*}). The current data is still in place. Keep Tx Code closed and investigate."
  done
  printf '%s\t%s\n' "$1" "$source" >"$root/.rollback-in-progress"
  for name in $names; do
    move_new "$data1/userdata/$name" "$into/userdata/$name"
    # Only the emptied log and the rebuildable index are left. If the backup already held this name, keep both.
    [ -e "$data1/userdata/$name" ] || rm -f "$data1/userdata/$name-wal" "$data1/userdata/$name-shm" "$data1/userdata/$name-journal"
  done
  for name in "${userdata_entries[@]}"; do move_new "$data1/userdata/$name" "$into/userdata/$name"; done
  for name in "${desktop_entries[@]}"; do move_new "$data2/$name" "$into/desktop/$name"; done
  date -u +%Y-%m-%dT%H:%M:%SZ >"$into/complete"
}
restore_data() {
  local from="$backup/restoring" name path
  mkdir -p "$data1/userdata" "$data2"
  if [ -n "$(usage_caches "$from/userdata")" ]; then
    for name in $(usage_caches "$data1/userdata"); do rm -f "$data1/userdata/$name"; done
  fi
  for path in "$from/userdata"/*; do move_new "$path" "$data1/userdata/${path##*/}"; done
  for path in "$from/desktop"/*; do move_new "$path" "$data2/${path##*/}"; done
  # Fails, and stops the rollback, if something was in the way.
  rmdir "$from/userdata" "$from/desktop" "$from"
}
# Restored data is older than the worktrees on disk, so the older app must not clean them up.
rollback_settings() {
  local jq_bin
  jq_bin=$(command -v jq || true)
  [ -n "$jq_bin" ] || die $E_FAIL 'Rollback needs jq (built into macOS 15 and later) to turn off worktree cleanup. Nothing was changed.'
  { if [ -f "$1" ]; then cat "$1"; else echo '{}'; fi; } | "$jq_bin" '
    def cleanup_off: . + {continueThreadsAfterServerUpdate: false, worktreeCleanup: {mode: "off"}};
    if type != "object" then error("not an object") else . end
    | cleanup_off
    | . + {worktreeAfterDays: null, worktreeSettledAfterDays: null, worktreeOnMerge: false, worktreeOnDelete: false, worktreeUnchanged: false}
    | .projectSettingsOverrides = ((.projectSettingsOverrides // {})
      | if type != "object" then error("invalid overrides") else . end
      | map_values(if type != "object" then error("invalid override") else cleanup_off end))
  ' >"$2" 2>/dev/null || die $E_SAFETY "The settings.json in backup $rollback_id is not valid, so worktree cleanup cannot be turned off. Nothing was changed."
}
snapshot_rows() {
  sqlite3 -readonly "file:$(printf '%s' "$1" | sed 's/%/%25/g; s/ /%20/g; s/?/%3f/g; s/#/%23/g')?immutable=1" "$2" 2>/dev/null
}
# Prints "<count> <label>" when a backup table has rows matching the predicate.
pending_count() {
  local count
  [ -n "$(snapshot_rows "$1" "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '$2'")" ] || return 0
  count=$(snapshot_rows "$1" "SELECT count(*) FROM $2 WHERE $3") || count=''
  if ! [[ $count =~ ^[0-9]+$ ]]; then
    printf '%s: could not be read\n' "$4"
  elif [ "$count" != 0 ]; then
    printf '%s %s\n' "$count" "$4"
  fi
}
# Work the restored database would run again when Tx Code opens.
pending_work() {
  local name db names
  for name in "${databases[@]}"; do
    db="$1/userdata/$name"
    [ -f "$db" ] || continue
    pending_count "$db" scheduled_tasks 'enabled != 0' 'enabled schedule(s)'
    names=$(snapshot_rows "$db" "SELECT group_concat(title, ', ') FROM (SELECT title FROM scheduled_tasks WHERE enabled != 0 ORDER BY title LIMIT 5)" || true)
    [ -z "$names" ] || printf '  %s\n' "$names"
    pending_count "$db" orchestration_v2_effect_outbox "status IN ('pending', 'running')" 'pending or running effect(s)'
  done
}
# Moves $stage into place and the previous app into the backup. Renames only; nothing is copied.
swap_in() {
  local destination=$1
  ! is_running || die $E_RUNNING 'Tx Code was opened again before the swap. Quit it and run this again; the app was not replaced.'
  if [ -n "$old" ]; then app_move "$old" "$old.aside"; fi
  if ! app_move "$stage" "$destination"; then
    if [ -n "$old" ]; then app_move "$old.aside" "$old"; fi
    die $E_SAFETY 'Moving the new app into place failed; the previous app was put back.'
  fi
  stage=''
  if [ -n "$old" ]; then
    mkdir -p "$backup/app"
    app_move "$old.aside" "$backup/app/${old##*/}"
  fi
}

# ---- leftovers from interrupted runs ---------------------------------------

take_lock() {
  local lock="$root/.updater-lock" pid
  [ ! -L "$root" ] || die $E_SAFETY "Refusing a symlinked backup folder: $root"
  mkdir -p "$root"
  root=$(cd "$root" && pwd -P)
  lock="$root/.updater-lock"
  if ! mkdir "$lock" 2>/dev/null; then
    pid=$(cat "$lock/pid" 2>/dev/null || true)
    if [[ $pid =~ ^[0-9]+$ ]] && ! kill -0 "$pid" 2>/dev/null; then
      if ! { rm -f "$lock/pid" && rmdir "$lock" && mkdir "$lock"; }; then die $E_SAFETY "Cannot clear the stale lock $lock."; fi
      info 'Cleared the lock of an interrupted run.'
    else
      die $E_SAFETY "Another updater run holds $lock. If none is running, remove that folder and run this again."
    fi
  fi
  locked=1
  printf '%s\n' "$$" >"$lock/pid"
}
recover_aside() {
  local base aside version newest
  for base in "$apps/Tx Code.app" "$apps/Tx Code (Nightly).app"; do
    aside="$base.aside"
    [ -e "$aside" ] || [ -L "$aside" ] || continue
    [ -d "$aside" ] && [ ! -L "$aside" ] || die $E_SAFETY "Unexpected $aside. Move it to the Trash, then run this again."
    if [ ! -e "$apps/Tx Code.app" ] && [ ! -e "$apps/Tx Code (Nightly).app" ]; then
      app_move "$aside" "$base"
      info "Put back ${base##*/} after an interrupted update."
      continue
    fi
    # The new app (possibly under the other name) is in place; only the move into the backup was lost.
    version=$(bundle_version "$aside" || true)
    newest=$(complete_ids | sed -n 1p)
    if [ -n "$version" ] && [ -n "$newest" ] && [ ! -e "$root/$newest/app" ] &&
      [ "$(mget "$newest" app-name)" = "${base##*/}" ] && [ "$(mget "$newest" app-version)" = "$version" ]; then
      mkdir "$root/$newest/app"
      app_move "$aside" "$root/$newest/app/${base##*/}"
      info "Finished an interrupted update: moved the previous app into backup $newest."
    else
      die $E_SAFETY "An interrupted update left $aside next to the installed app. Nothing was changed. Move it to the Trash if you no longer need it, then run this again."
    fi
  done
}
recover_leftovers() {
  local leftover quarantine source
  [ ! -e "$root/.restore-journal.json" ] || die $E_SAFETY "An older version of this updater left an unfinished rollback ($root/.restore-journal.json). Recover it by hand first; nothing was changed."
  if [ -f "$root/.rollback-in-progress" ] && [ "$command" != rollback ]; then
    IFS=$'\t' read -r quarantine source <"$root/.rollback-in-progress"
    die $E_SAFETY "A rollback was interrupted. Run 'rollback $source' to finish it, or 'rollback $quarantine' to return to the state before it."
  fi
  for leftover in "$apps"/.txcode-update.*.app; do
    [ -e "$leftover" ] || [ -L "$leftover" ] || continue
    as_needed rm -rf "$leftover"
    info "Removed leftover staging copy ${leftover##*/}"
  done
  recover_aside
  if [ -f "$root/.rollback-in-progress" ]; then
    IFS=$'\t' read -r quarantine source <"$root/.rollback-in-progress"
    if is_id "$quarantine" && is_v3 "$quarantine" && [ ! -f "$root/$quarantine/complete" ]; then
      ensure_stopped
      set_aside "$quarantine" "$source"
      info "Finished setting the previous state aside as backup $quarantine."
    fi
  fi
  while IFS= read -r leftover; do
    if is_v3 "$leftover" && [ ! -f "$root/$leftover/complete" ]; then
      if remove_backup "$leftover"; then info "Removed incomplete backup $leftover from an earlier run."; fi
    fi
  done < <(backup_ids)
}
legacy_note() {
  local count
  count=$(legacy_ids | awk 'END { print NR }')
  [ "$count" = 0 ] || row Note "$count backup(s) from an older updater use disk space; see prune-legacy."
}

# ---- releases --------------------------------------------------------------

find_release() {
  local file="$tmp/releases.json" rel='' i=0 j=0 name stamp build best_stamp=0 best_build=0 ambiguous=0 sums=0
  if [ -n "$want_tag" ]; then
    fetch -sS "$api/releases/tags/$want_tag" "$file" || die $E_NETWORK "Could not find release $want_tag. Check the tag at $web/releases."
    [ "$(json "$file" draft)" = false ] && [ "$(json "$file" tag_name)" = "$want_tag" ] || die $E_NETWORK "Release $want_tag is not published."
    tag=$want_tag
  else
    fetch -sS "$api/releases?per_page=100" "$file" || die $E_NETWORK 'Could not look up releases on GitHub. Check your connection, then run this again.'
    tag=''
    while name=$(json "$file" "$i.tag_name"); do
      if [[ $name =~ ^v[0-9]+\.[0-9]+\.[0-9]+-nightly\.([0-9]{8})\.([0-9]+)$ ]] &&
        [ "$(json "$file" "$i.draft")" = false ] && [ "$(json "$file" "$i.prerelease")" = true ]; then
        stamp=$((10#${BASH_REMATCH[1]})) build=$((10#${BASH_REMATCH[2]}))
        if [ "$stamp" -gt "$best_stamp" ] || { [ "$stamp" -eq "$best_stamp" ] && [ "$build" -gt "$best_build" ]; }; then
          tag=$name rel="$i." best_stamp=$stamp best_build=$build ambiguous=0
        elif [ "$stamp" -eq "$best_stamp" ] && [ "$build" -eq "$best_build" ]; then
          ambiguous=1
        fi
      fi
      i=$((i + 1))
    done
    [ -n "$tag" ] || die $E_NETWORK 'No published Tx Code nightly was found.'
    [ "$ambiguous" = 0 ] || die $E_SAFETY "Two releases claim to be the newest nightly ($tag). Pick one with --version."
  fi
  release_version=${tag#v}
  archive="Tx-Code-$release_version-$arch.dmg"
  release_date=$(json "$file" "${rel}published_at" || true)
  release_date=${release_date%%T*}
  dmg_size=''
  while name=$(json "$file" "${rel}assets.$j.name"); do
    if [ "$name" = "$archive" ]; then dmg_size=$(json "$file" "${rel}assets.$j.size"); fi
    if [ "$name" = SHA256SUMS ]; then sums=1; fi
    j=$((j + 1))
  done
  if [ -z "$dmg_size" ] || [ "$sums" != 1 ]; then
    [ "$arch" != arm64 ] || die $E_NETWORK "$tag has no $archive. Apple Silicon builds are not published yet."
    die $E_NETWORK "$tag lacks $archive or SHA256SUMS. Try again after the release finishes uploading."
  fi
  [[ $dmg_size =~ ^[0-9]+$ ]] && [ "$dmg_size" -gt 0 ] && [ "$dmg_size" -le 2147483648 ] || die $E_NETWORK 'The release lists an invalid download size.'
}

download_and_mount() {
  local sha actual path id
  need_space "$tmp" $((dmg_size / 1024 + 65536)) 'the download'
  step "Downloading $archive ($(human_kb $((dmg_size / 1024))))"
  if [ -t 2 ]; then
    fetch --progress-bar "$web/releases/download/$tag/$archive" "$tmp/$archive" || die $E_NETWORK 'The download failed. Check your connection, then run this again.'
  else
    fetch -sS "$web/releases/download/$tag/$archive" "$tmp/$archive" || die $E_NETWORK 'The download failed. Check your connection, then run this again.'
  fi
  fetch -sS "$web/releases/download/$tag/SHA256SUMS" "$tmp/SHA256SUMS" || die $E_NETWORK 'Downloading SHA256SUMS failed. Check your connection, then run this again.'
  [ "$(wc -c <"$tmp/$archive" | tr -d ' ')" = "$dmg_size" ] || die $E_NETWORK 'The download is incomplete. Run this again.'
  sha=$(awk -v name="$archive" '$1 ~ /^[0-9a-fA-F]{64}$/ { line = $0; sub(/^[^ ]+[ ]+/, "", line); sub(/^\*/, "", line); if (line == name) { print tolower($1); n++ } } END { if (n != 1) exit 1 }' "$tmp/SHA256SUMS") ||
    die $E_NETWORK "SHA256SUMS has no single entry for $archive."
  actual=$(shasum -a 256 "$tmp/$archive" | cut -d ' ' -f1)
  [ "$sha" = "$actual" ] || die $E_NETWORK 'Checksum mismatch: the download is corrupt or was tampered with. Nothing was changed.'
  info 'Checksum verified.'
  mkdir "$tmp/mount"
  hdiutil attach -readonly -nobrowse -mountpoint "$tmp/mount" "$tmp/$archive" >/dev/null || die $E_SAFETY 'Could not open the disk image.'
  mounted=1
  chosen=''
  while IFS= read -r path; do
    id=$(plist "$path" CFBundleIdentifier) || die $E_SAFETY 'The disk image contains an unreadable app.'
    case "$id" in com.t3tools.t3code | net.coriou.txcode.dev.*) die $E_SAFETY "The disk image contains a forbidden app ($id)." ;; esac
    if [ "$id" = "$bundle_id" ]; then
      [ -z "$chosen" ] || die $E_SAFETY 'The disk image contains more than one Tx Code app.'
      chosen=$path
    fi
  done < <(find "$tmp/mount" -name '*.app' -prune -print)
  [ -n "$chosen" ] || die $E_SAFETY 'The disk image contains no Tx Code app.'
  case "${chosen##*/}" in 'Tx Code.app' | 'Tx Code (Nightly).app') ;; *) die $E_SAFETY "Unexpected app name ${chosen##*/}." ;; esac
  identity "$chosen" "$release_version" || die $E_SAFETY "The app in the disk image is not a valid Tx Code $release_version build for this Mac."
}

# ---- commands --------------------------------------------------------------

run_update() {
  if [ "$mutating" = 1 ]; then
    take_lock
    recover_leftovers
  fi
  find_app
  find_release
  if [ "$installed_version" = "$release_version" ] && [ "$force" = 0 ]; then
    success "Already up to date ($release_version)."
    exit 0
  fi
  measure_backup
  printf '%sTx Code update%s\n' "$c_bold" "$c_off"
  row Installed "${installed_version:-not installed}"
  row Available "$release_version${release_date:+ (released $release_date)}"
  row Download "$(human_kb $((dmg_size / 1024)))"
  row Backup "$(copy_label "$data_kb")"
  legacy_note
  if [ "$dry_run" = 1 ]; then
    success 'Dry run: would download, verify, quit Tx Code, back up, install and reopen. Nothing was changed.'
    exit 0
  fi
  ask "Install $release_version?" y || die $E_CANCEL 'Cancelled. Nothing was changed.'
  download_and_mount
  app_kb=$(size_kb "$chosen")
  need_space "$root" $((backup_kb + app_kb)) 'the backup and the new app'
  need_space "$apps" $((app_kb + 65536)) 'the new app'
  ensure_stopped
  start_watch
  new_backup update "$release_version"
  snapshot_data
  step "Installing $release_version"
  destination="$apps/${chosen##*/}"
  stage="$apps/.txcode-update.${tmp##*/}.app"
  if [ -w "$apps" ]; then
    ditto "$chosen" "$stage" || die $E_FAIL 'Copying the new app failed. Nothing was replaced.'
  else
    ditto "$chosen" "$tmp/staged.app" || die $E_FAIL 'Copying the new app failed. Nothing was replaced.'
    app_move "$tmp/staged.app" "$stage"
  fi
  identity "$stage" "$release_version" || die $E_SAFETY 'The copied app failed its identity check. Nothing was replaced.'
  no_stall 'Nothing was replaced and Tx Code is closed.'
  swap_in "$destination"
  prune ''
  no_stall "$release_version is installed but was not opened; backup ${backup##*/} is complete."
  step 'Opening Tx Code'
  open "$destination" || die $E_FAIL "Installed $release_version, but macOS could not open it. Open $destination yourself; backup ${backup##*/} is kept."
  success "Updated ${installed_version:-Tx Code} -> $release_version. Backup: ${backup##*/}"
}

run_status() {
  local id app_version kind label
  find_app
  row Installed "${installed_version:-not installed}${old:+ ($old)}"
  local latest
  if latest=$(find_release >/dev/null 2>&1 && printf '%s\t%s' "$release_version" "$release_date"); then
    IFS=$'\t' read -r release_version release_date <<<"$latest"
    if [ "$release_version" = "$installed_version" ]; then label='up to date'; else label='update available'; fi
    row Latest "$release_version${release_date:+ (released $release_date)}, $label"
  else
    row Latest 'unavailable (could not reach GitHub)'
  fi
  row Backups "$root"
  while IFS= read -r id; do
    app_version=$(mget "$id" app-version)
    kind=$(mget "$id" kind)
    label="$(human_kb "$(size_kb "$root/$id")")"
    [ "$(mget "$id" clone)" != yes ] || label="$label, cloned"
    [ -d "$root/$id/app" ] || label="$label, data only"
    printf '    %s  %-8s app %-32s %s\n' "$id" "$kind" "${app_version:-none}" "$label"
  done < <(complete_ids)
  [ -n "$(complete_ids)" ] || info 'No backups yet.'
  legacy_note
}

run_rollback() {
  local ids count choice source_dir target_name target_version has_app=0 index=0 id restore_kb pending line path
  if [ "$mutating" = 1 ]; then
    take_lock
    recover_leftovers
  fi
  ids=$(complete_ids)
  [ -n "$ids" ] || die $E_FAIL 'There are no backups to roll back to.'
  if [ -z "$rollback_id" ]; then
    [ "$yes" = 0 ] && [ -t 0 ] || die $E_USAGE 'Name the backup to restore: rollback <ID>. See status for IDs.'
    count=$(printf '%s\n' "$ids" | awk 'END { print NR }')
    while IFS= read -r id; do
      index=$((index + 1))
      printf '  %d) %s  app %s\n' "$index" "$id" "$(mget "$id" app-version)"
    done <<<"$ids"
    printf 'Restore which backup? [1-%s, Enter to cancel] ' "$count"
    IFS= read -r choice || choice=''
    [[ $choice =~ ^[0-9]+$ ]] && [ "$choice" -ge 1 ] && [ "$choice" -le "$count" ] || die $E_CANCEL 'Cancelled. Nothing was changed.'
    rollback_id=$(printf '%s\n' "$ids" | sed -n "${choice}p")
  fi
  is_complete "$rollback_id" || die $E_USAGE "No complete backup named $rollback_id. See status."
  source_dir="$root/$rollback_id"
  target_name=$(mget "$rollback_id" app-name)
  target_version=$(mget "$rollback_id" app-version)
  find_app
  if [ -n "$target_name" ] && [ -d "$source_dir/app/$target_name" ]; then
    has_app=1
    identity "$source_dir/app/$target_name" "$target_version" || die $E_SAFETY "The app in backup $rollback_id failed its identity check."
  elif [ -z "$target_version" ] || [ "$installed_version" != "$target_version" ]; then
    die $E_SAFETY "Backup $rollback_id holds data for app ${target_version:-none} but no app copy, and ${installed_version:-no app} is installed. Install that version first, then roll back."
  fi
  for path in "$data1" "$data1/userdata" "$data2"; do
    [ ! -L "$path" ] || die $E_SAFETY "Refusing symlinked app data: $path"
    same_disk "$path" || die $E_SAFETY "$path and the backups are on different disks, so a rollback cannot just rename them. Nothing was changed."
  done
  restore_kb=$(size_kb "$source_dir")
  rollback_settings "$source_dir/userdata/settings.json" "$tmp/settings.json"
  pending=$(pending_work "$source_dir")
  printf '%sTx Code rollback%s\n' "$c_bold" "$c_off"
  row Restore "backup $rollback_id: $([ "$has_app" = 1 ] && echo "app $target_version and its data" || echo 'data only')"
  row Current "${installed_version:-not installed}; set aside first, as a backup, so you can undo"
  row Copy "$(copy_label "$restore_kb")"
  row Cleanup 'automatic worktree cleanup will be turned off in the restored settings'
  if [ -n "$pending" ]; then
    row Pending 'this backup has work that runs again when Tx Code opens:'
    while IFS= read -r line; do info "$line"; done <<<"$pending"
  fi
  if [ "$dry_run" = 1 ]; then
    success 'Dry run: would quit Tx Code, copy that backup, set the current state aside and restore. Nothing was changed.'
    exit 0
  fi
  ask "Roll back to $target_version from $rollback_id?" n || die $E_CANCEL 'Cancelled. Nothing was changed.'
  # --yes alone never accepts replaying schedules or effects.
  if [ -n "$pending" ] && [ "$accept_pending" = 0 ]; then
    [ -t 0 ] || die $E_SAFETY 'The backup has enabled schedules or pending work (listed above). Run in Terminal to confirm, or pass --accept-pending. Nothing was changed.'
    printf '%s [y/N] ' 'Roll back anyway? The work listed above may run again when you open Tx Code.'
    IFS= read -r line || line=''
    [[ $line =~ ^[yY]([eE][sS])?$ ]] || die $E_CANCEL 'Cancelled. Nothing was changed.'
  fi
  need_space "$root" $((restore_kb + restore_kb / 10 + 524288)) 'the restored copy'
  ensure_stopped
  start_watch
  new_backup rollback "$rollback_id"
  step "Copying backup $rollback_id (slowly on purpose)"
  stage_restore "$source_dir"
  if [ "$has_app" = 1 ]; then
    stage="$apps/.txcode-update.${tmp##*/}.app"
    as_needed cp -Rp "$source_dir/app/$target_name" "$stage"
    identity "$stage" "$target_version" || die $E_SAFETY 'The restored app copy failed its identity check. Nothing was replaced.'
  fi
  ! is_running || die $E_RUNNING 'Tx Code was opened during the copy. Quit it and run this again; nothing was replaced.'
  no_stall 'Nothing was replaced and Tx Code is closed.'
  step "Restoring $rollback_id"
  set_aside "${backup##*/}" "$rollback_id"
  restore_data
  cp "$tmp/settings.json" "$data1/userdata/.settings.json.rollback"
  mv "$data1/userdata/.settings.json.rollback" "$data1/userdata/settings.json"
  if [ "$has_app" = 1 ]; then swap_in "$apps/$target_name"; fi
  rm -f "$root/.rollback-in-progress"
  prune "$rollback_id"
  success "Rolled back to $target_version. The previous state is backup ${backup##*/}; roll back to it to undo."
  info 'Automatic worktree cleanup is off until you re-enable it in Settings; reconcile surviving worktrees first.'
  if [ -n "$pending" ]; then
    info 'Before opening Tx Code, review the restored schedules and pending work:'
    while IFS= read -r line; do info "$line"; done <<<"$pending"
  fi
  info 'Tx Code was left closed. Reconcile worktrees, schedules and pending work, then open it; worktree files were not changed.'
}

run_prune_legacy() {
  local ids id total=0 kb label
  if [ "$mutating" = 1 ]; then take_lock; fi
  ids=$(legacy_ids)
  if [ -z "$ids" ]; then
    success 'No legacy backups.'
    exit 0
  fi
  printf '%sBackups from older versions of this updater (rollback cannot use them):%s\n' "$c_bold" "$c_off"
  while IFS= read -r id; do
    kb=$(size_kb "$root/$id")
    label=$(human_kb "$kb")
    if [ "$kb" -lt "$big_kb" ]; then total=$((total + kb)); else label="$label, kept (too big to delete at once)"; fi
    [ -f "$root/$id/complete" ] || label="$label, incomplete"
    printf '  %s  %s\n' "$id" "$label"
  done <<<"$ids"
  if [ "$dry_run" = 1 ]; then
    success "Dry run: would delete $(human_kb "$total"). Nothing was changed."
    exit 0
  fi
  ask "Delete them and free $(human_kb "$total")?" n || die $E_CANCEL 'Cancelled. Nothing was deleted.'
  while IFS= read -r id; do remove_backup "$id" || true; done <<<"$ids"
  success "Deleted. Freed $(human_kb "$total")."
}

if [ "$mutating" = 1 ] && inside_app; then hand_off_to_terminal; fi
case $command in
  update) run_update ;;
  status) run_status ;;
  rollback) run_rollback ;;
  prune-legacy) run_prune_legacy ;;
esac
