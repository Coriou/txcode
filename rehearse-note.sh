#!/bin/bash
# Run only against small, disposable fixtures. Uses the Mac's SQLite, lsof and file system.
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin LC_ALL=C
unset PERL5OPT PERL5LIB FREE
umask 077
here=$(cd "$(dirname "$0")" && pwd -P)
# Without a part name, run every part, four at a time, longest first, each in its own folder.
parts='back go wrong alive paste'
if [ $# = 0 ]; then
  all=$(mktemp -d "${REHEARSE_DIR:-/private/tmp}/bureau-6640-$(date +%Y%m%d)-XXXXXXXX")
  trap 'rm -rf -- "$all"' EXIT
  export REHEARSE_DIR=$all
  if printf '%s\n' $parts | xargs -n 1 -P 4 /bin/bash "$here/rehearse-note.sh"; then echo "ALL PASS: $parts"; exit; fi
  echo 'FAILED, see the FAIL lines above' >&2; exit 1
fi
part=$1
case " $parts " in *" $part "*) ;; *) echo "Unknown part $part" >&2; exit 2 ;; esac
work=$(mktemp -d "${REHEARSE_DIR:-/private/tmp}/$part-XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
export HOME="$work/home" TMPDIR="$work"
export FAULT='' HALT='' WRITER='' MUTATION=''
bin="$work/bin"; lib="$HOME/Library/Application Support"; root="$lib/txcode-5954-6640"
user="$HOME/.txcode/userdata"; db="$user/statev2.sqlite"; desktop="$lib/txcode-v2"
app="$HOME/Applications/Tx Code.app"; log="$root/record.txt"
old=0.1.16-nightly.20261209.5954; new=0.1.18-nightly.20261222.6640
mkdir "$bin"; cp "$here/kit/back-to-5954.sh" "$work/"
printf 'oui\n' > "$work/yes"
printf 'sample\n' > "$work/image"
sha=$(shasum -a 256 "$work/image" | cut -d' ' -f1)
cat > "$bin/stub" <<'STUB'
#!/bin/bash
set -eu
case ${0##*/} in
  df) echo "fixture 999999999 0 ${FREE:-999999999} 0% /" ;;
  launchctl)
    echo 'PID Status Label'
    if [ "$FAULT" = service ] || [ -e "$HOME/service" ]; then echo '- 0 net.coriou.txcode.service'; fi ;;
  ps)
    if [ "$1" = -p ]; then exec /bin/ps "$@"; fi
    echo /bin/bash
    if [ "$FAULT" = helper ]; then echo '/Applications/Tx Code.app/Contents/Frameworks/Tx Code Helper'; fi ;;
  codesign) [ -f "$4/Contents/Info.plist" ] ;;
  hdiutil)
    if [ "$1" = attach ]; then cp -R "$HOME/release" "$5/Tx Code.app"; fi ;;
  lsof)
    if [ "$FAULT" = probe ]; then exit 2; fi
    if [ "$FAULT" = warning ]; then echo "lsof: WARNING incomplete" >&2; fi
    # A warning in the middle of an ordinary line, the first time only.
    if [ "$FAULT" = once ] && mkdir "$HOME/once" 2>/dev/null; then echo 'i12lsof: WARNING incomplete'; fi
    # A service that starts after the checks of the first try, which gave an unclear reply.
    if [ "$FAULT" = late ] && rmdir "$HOME/late" 2>/dev/null; then mkdir "$HOME/service"; echo 'lsof: WARNING incomplete'; exit 0; fi
    # A program that writes, is named only in an unclear reply, then leaves.
    if [ "$FAULT" = race ] && rmdir "$HOME/race" 2>/dev/null; then
      printf more >> "$HOME/.txcode/userdata/attachments/space test/file"
      printf 'p99999\nf9\nlsof: WARNING incomplete\n'; exit 0
    fi
    # A program that holds the database during the first reply only. "nudge" also writes before leaving.
    if [ "$FAULT" = brief ] || [ "$FAULT" = nudge ]; then
      if mkdir "$HOME/brief" 2>/dev/null; then
        exec 9<"$HOME/.txcode/userdata/statev2.sqlite"
        /usr/sbin/lsof "$@"
        if [ "$FAULT" = nudge ]; then printf more >> "$HOME/.txcode/userdata/attachments/space test/file"; fi
        exit 0
      fi
    fi
    exec /usr/sbin/lsof "$@" ;;
  *) exit 99 ;;
esac
STUB
chmod 700 "$bin/stub"
for name in df launchctl ps codesign hdiutil lsof; do ln -s stub "$bin/$name"; done
# Hook only this private script copy. Keep the application ownership lock and actual lsof probe.
cat > "$work/hooks" <<'HOOKS'
use POSIX ();
my ($testPid,$receive,$send,$slept);
sub hook {
    my $when=shift;
    POSIX::_exit(88) if $ENV{HALT} eq $when;
    if (!$testPid && $when eq $ENV{WRITER}) {
        $testPid=open2($receive,$send,'sqlite3','-batch','-bail','-init','/dev/null',"$live[0]/statev2.sqlite");
        print $send "BEGIN IMMEDIATE; SELECT 1;\n"; die "Fixture writer failed\n" unless <$receive> eq "1\n";
        # macOS moves the date of the -shm about 5 s after its program last wrote there. The removed guard must be the only thing tested.
        sleep 8 if $ENV{MUTATION} eq 'holder';
    }
    if ($when eq 'FIN aller verrou') {
        my $busy=qx{sqlite3 -batch -bail -init /dev/null "$lock" 'BEGIN EXCLUSIVE' 2>&1};
        die "No exclusive lock\n" unless $? && $busy =~ /locked/;
    }
    if ($when eq 'FIN aller copie' && $ENV{FAULT} eq 'lost') { rename "$raw/data/statev2.sqlite","$root/hide" or die }
    if ($when eq 'DÉBUT aller retrait' && $ENV{FAULT} eq 'collision') { mkdir "$root/5954.app" or die }
    if ($when eq 'swapped' && $ENV{FAULT} eq 'race') { mkdir "$home/race" or die }
    if ($when eq 'DÉBUT aller image' && $ENV{FAULT} eq 'quarantine') { system('xattr','-w','com.apple.quarantine','0081;00000000;Test;',$dmg)==0 or die }
    if ($when eq 'swapped' && $ENV{FAULT} eq 'late') { mkdir "$home/late" or die }
    # Another program writes in a copy already checked, or in what was just put back: "row:FOLDER:MOMENT" or "file:…".
    if ($ENV{FAULT} =~ /^(row|file):(\w+):(.+)$/ && $3 eq $when) {
        my $to={restore=>"$stage/data",archive=>"$raw/data",live=>$live[0]}->{$2};
        if ($1 eq 'row') { system('sqlite3','-batch','-bail','-init','/dev/null',"$to/statev2.sqlite","INSERT INTO messages VALUES('foreign')")==0 or die }
        else { open my $f,'>>',"$to/attachments/space test/file" or die; (print $f 'more') && close $f or die }
    }
    # One block that takes 7 s on a healthy disk.
    if ($when eq 'during' && $ENV{FAULT} eq 'slow' && !$slept++) { sleep 7 }
    if ($when eq 'before' && $ENV{FAULT} eq 'priority') {
        # Darwin iopolicysys: read this process's disk policy. 3 is the lowest, "throttle".
        my $policy=pack 'iii',0,0,0; syscall(322,1,$policy)==0 or die "Policy unreadable\n";
        die "Lowest disk priority\n" if (unpack 'iii',$policy)[2]==3;
    }
    $ENV{FREE}=0 if $when =~ /^DÉBUT \S+ copie$/ && $ENV{FAULT} eq 'space';
    if ($when =~ /^DÉBUT \S+ retrait$/ && $ENV{FAULT} eq 'stall') { kill 'TERM',$watch; waitpid $watch,0 }
    if ($when eq 'DÉBUT aller contrôle' && $ENV{FAULT} eq 'lockdeath') { kill 'KILL',$owner; sleep 0.5 }
    if ($when eq 'written' && $ENV{FAULT} eq 'damage' && $_[0] =~ m{/file$}) {
        open my $f,'+<',$_[0] or die; seek($f,3,0) && (print $f 'X') && close $f or die;
    }
}
END { my $status=$?; if ($testPid) { close $send; waitpid $testPid,0 } $?=$status }
HOOKS
make_script() {
  sed -e "s|export PATH=|export PATH=$bin:|" \
      -e "s|my \\\$apps='/Applications'|my \\\$apps=\\\"\\\$home/Applications\\\"|" \
      -e "s|my \\\$sha='[0-9a-f]*'|my \\\$sha='$sha'|" -e "s|/dev/tty|$work/yes|" \
      -e "/^my (\\\$record,/r $work/hooks" \
      -e '/^    (print \$record/a\
    hook($_[0]);
' -e '/^my \$current=closed/i\
hook("before");
' -e '/^        \$hash->add/i\
        hook("during");
' -e '/^        my \$s=pump(/s/sysseek/hook("written",$b); sysseek/' \
      -e "/^step('installation'/s/unchanged() })/hook('swapped'); unchanged() })/" \
      -e '/^        transfer(\$stage,/s/; /; hook("returned"); /' \
      -e '/^note("DÉBUT \$direction verrou")/i\
hook("started");
' "$here/kit/update-6640.sh" > "$work/original"
  case $MUTATION in
    '') cp "$work/original" "$work/update-6640.sh" ;;
    checksum) sed "/die \"Ce DMG n'est pas/d" "$work/original" > "$work/update-6640.sh" ;;
    quarantine) sed '/die "DMG pris avec/d' "$work/original" > "$work/update-6640.sh" ;;
    race) sed '/die "Données modifiées pendant le contrôle/d' "$work/original" > "$work/update-6640.sh" ;;
    holder) sed '/die "Données ouvertes/d' "$work/original" > "$work/update-6640.sh" ;;
    space) sed '/die sprintf("Espace libre/d' "$work/original" > "$work/update-6640.sh" ;;
    readback) sed '/die "Copie différente/d' "$work/original" > "$work/update-6640.sh" ;;
    # The next ones bring a corrected fault back.
    slow) sed '/Disque trop lent/s/>30;/>5;/' "$work/original" > "$work/update-6640.sh" ;;
    priority) sed 's|caffeinate -i |&/usr/sbin/taskpolicy -d throttle |' "$work/original" > "$work/update-6640.sh" ;;
    brief) sed 's/for my $try (1\.\.3)/for my $try (1..1)/' "$work/original" > "$work/update-6640.sh" ;;
    open) sed -e '/^die "Fichier de verrou/d' -e '/^my \$current=closed/i\
die "Fichier de verrou inattendu : $lock\\n" if exists_at("$lock-journal");
' "$work/original" > "$work/update-6640.sh" ;;
    again) sed 's/^    \$again=/    $again=0 \&\& /' "$work/original" > "$work/update-6640.sh" ;;
    aside) sed '/^aside() if/d' "$work/original" > "$work/update-6640.sh" ;;
    places) sed 's/ for ("$root\/6640.app",$park) {.*$/ }/' "$work/original" > "$work/update-6640.sh" ;;
    kept) sed '/^step(.retrait/s/ intact(\$ready);//' "$work/original" > "$work/update-6640.sh" ;;
    returned) sed 's/ intact(\$h);//' "$work/original" > "$work/update-6640.sh" ;;
    archive) sed 's/ intact(inventory(\$raw)) unless \$back;//' "$work/original" > "$work/update-6640.sh" ;;
    quiet) sed '/^    quiet(); # A service/d' "$work/original" > "$work/update-6640.sh" ;;
    star) sed 's/|f\\S+|/|f\\w+|/' "$work/original" > "$work/update-6640.sh" ;;
    port) sed 's/|f\\S+|/|f\\*?\\w+|/' "$work/original" > "$work/update-6640.sh" ;;
    unread) sed 's/^        (\$odd)=grep/        { my $cut; @open=grep { $cut=\/^ffp\\.\/ if \/^[pf]\/; !($cut \&\& \/^i\/) } @open }\
&/' "$work/original" > "$work/update-6640.sh" ;;
    header) sed 's/^unless (\$back) {$/{/' "$work/original" > "$work/update-6640.sh" ;;
    *) exit 1 ;;
  esac
  if [ -n "$MUTATION" ] && cmp -s "$work/original" "$work/update-6640.sh"; then fail "mutation $MUTATION did nothing"; fi
  [ "$(grep -c 'hook([$"'"'"']' "$work/update-6640.sh")" = 7 ] || fail 'a test hook is not in place'
  grep -Fq 'my $apps="$home/Applications"' "$work/update-6640.sh"
  grep -Fq 'sub hook {' "$work/update-6640.sh"
  grep -Fq "$bin:" "$work/update-6640.sh"
}
plist() {
  mkdir -p "$1/Contents"
  printf '{"CFBundleIdentifier":"net.coriou.txcode","CFBundleShortVersionString":"%s"}\n' "$2" > "$1/Contents/Info.plist"
}
fixture() {
  rm -rf -- "$work/home"
  mkdir -p "$user/attachments/space test" "$desktop/Local Storage" "$HOME/Downloads"
  chmod 755 "$user/attachments"
  plist "$app" "$old"; plist "$HOME/release" "$new"
  cp "$work/image" "$HOME/Downloads/Tx-Code-$new-x64.dmg"
  touch "$user/server-owner.sqlite"
  printf '{}\n' > "$user/settings.json"; echo v18 > "$user/usage-scan-cache-v18.json"
  printf 'opaque\0bytes' > "$user/attachments/space test/file"; echo draft > "$desktop/Local Storage/data"
  sqlite3 -batch -bail -init /dev/null "$db" > /dev/null <<'SQL'
PRAGMA journal_mode=WAL;
CREATE TABLE effect_sql_migrations(migration_id INTEGER);
INSERT INTO effect_sql_migrations VALUES(133);
CREATE TABLE scheduled_tasks(enabled INTEGER);
CREATE TABLE orchestration_v2_effect_outbox(status TEXT);
CREATE TABLE messages(body);
INSERT INTO messages VALUES('first');
SQL
  FAULT='' WRITER='' HALT='' MUTATION=''
  make_script
}
invoke() { /bin/bash "$work/$1.sh" "${@:2}" > "$work/out" 2>&1; }
fail() { echo "FAIL $*" >&2; cat "$work/out" >&2; exit 1; }
pass() { invoke "$@" || fail "$*"; }
reject() {
  local expected=$1; shift
  if invoke "$@"; then fail "unexpected success $*"; fi
  grep -Fq "$expected" "$work/out" || fail "expected $expected"
  # Every stop says what changed, and no bare Perl message is left.
  grep -Eq "n'a rien changé|n'ont pas été déplacées|ont pu être déplacées" "$work/out" || fail 'no conclusion for the owner'
  if grep -Eq ' at - line|uninitialized' "$work/out"; then fail 'bare Perl message'; fi
}
untouched() { [ ! -e "$root" ] && grep -Fq "n'a rien changé" "$work/out" || fail "$1: something was created"; }
upgraded() {
  fixture; pass "$up"
  sqlite3 "$db" "INSERT INTO messages VALUES('newer'); UPDATE effect_sql_migrations SET migration_id=178;"
  echo v22 > "$user/usage-scan-cache-v22.json"; echo updated > "$desktop/Local Storage/data"
  rm -rf -- "$work/upgraded"; cp -Rp "$HOME" "$work/upgraded"
}
reset_back() { fixture; rm -rf -- "$work/home"; cp -Rp "$work/upgraded" "$HOME"; }
exercise() {
  case $1 in
    checksum) echo bad > "$HOME/Downloads/Tx-Code-$new-x64.dmg" ;;
    holder) WRITER=before ;;
    readback) FAULT=damage ;;
    *) FAULT=$1 ;;
  esac
}
stops() {
  local what
  for what in "$@"; do
    fixture; exercise "${what%%:*}"; reject "${what#*:}" "$up"
    grep -q "$old" "$app/Contents/Info.plist" || fail "$what"
    echo "PASS stop ${what%%:*}"
  done
}
# Stop after every recorded phase. A second invocation must stop without changing a file.
snapshot() { (cd "$HOME" && find . -type f ! -name '*.pulse' -exec stat -f '%i %z %m %N' {} + | sort); }
interrupt() {
  local mode=$1 tool phase rc; shift
  for phase in "$@"; do
    if [ "$mode" = aller ]; then fixture; tool=$up; else reset_back; tool=$back; fi
    HALT="FIN $mode $phase"
    if invoke "$tool"; then fail "$HALT not interrupted"; else rc=$?; fi
    [ "$rc" = 88 ] && [ "$(tail -1 "$log")" = "$HALT" ] || fail "$HALT"
    # Going back, 6640 has left Applications before any data moves.
    case "$mode $phase" in
      'retour retrait') [ ! -e "$app" ] && [ -s "$db" ] || fail 'app not aside, or data already moved' ;;
      'retour rangement'|'retour remise') [ ! -e "$app" ] || fail '6640 still clickable' ;;
    esac
    HALT=''; cp "$log" "$work/before"; snapshot > "$work/tree"
    reject 'Pas de nouvelle tentative' "$tool"
    grep -Fq "$app" "$work/out" || fail 'missing state'
    cmp "$log" "$work/before"; snapshot | cmp "$work/tree" -
    echo "PASS interruption $mode $phase and refusal"
  done
}
restored() {
  grep -q "$old" "$app/Contents/Info.plist" || fail version
  [ "$(sqlite3 "$db" 'select group_concat(body) from messages')" = first ] || fail rows
}
stop_back() { HALT=$1; if invoke "$back"; then fail "$1 not interrupted"; fi; HALT=''; }
finished() {
  restored; cmp "$db" "$root/5954/data/statev2.sqlite"
  [ "$(sqlite3 "$root/6640/data/statev2.sqlite" 'select group_concat(body) from messages')" = first,newer ] || fail 'what 6640 wrote'
  [ "$(find "$root" -maxdepth 1 -name 'arret-*' | wc -l | tr -d ' ')" = "$1" ] || fail 'set aside'
}
without() { MUTATION=$1; make_script; MUTATION=''; }
# The block for the desk, as written. Only the place of the application, the image and the clock are invented.
recover() {
  sed -n '/^```bash$/,/^```$/p' "$here/after-a-stop.md" | sed -e '/^```/d' -e "s|/Applications/Tx Code.app|$app|" > "$work/block"
  if [ -n "${1:-}" ]; then
    cp "$work/block" "$work/whole"; sed -e "$1" "$work/whole" > "$work/block"
    if cmp -s "$work/whole" "$work/block"; then fail "nothing taken out by $1"; fi
  fi
  PATH="$work/desk:$PATH" "$shell" "$work/block" > "$work/out" 2>&1 && grep -Fq READY "$work/out"
}
stopped_go() { fixture; HALT='FIN aller image'; if invoke "$up"; then fail 'not interrupted'; fi; HALT=''; snapshot > "$work/tree"; }
kept_back() { snapshot | cmp "$work/tree" - && [ -d "$root" ] || fail "$1: the folder was touched"; echo "PASS $shell: $1"; }
up=update-6640; back=back-to-5954; dmg="$HOME/Downloads/Tx-Code-$new-x64.dmg"
# From here on: what a person does after a stop, with the written blocks. Everything above is the setup of the earlier rehearsal.
export WAIT=''
: > "$work/said"; : > "$work/out"
fail() { echo "FAIL $part, ${shell:-}: $*" >&2; cat "$work/said" >&2; echo '--- script:' >&2; cat "$work/out" >&2; exit 1; }
# More places to stop, between two recorded lines.
sed -i '' -e '/^    my \$when=shift;/a\
    if ($ENV{WAIT} eq $when) { mkdir "$home/waiting" or die; sleep 0.1 while -d "$home/waiting" }\
    POSIX::_exit(88) if $ENV{HALT} eq "SHA256" \&\& $when =~ /^SHA256 /;
' "$work/hooks"
eval "$(declare -f make_script | sed '1s/make_script/base_script/')"
make_script() {
  base_script
  sed -i '' -e 's/^unless (\$back) { dir(\$root); /&hook("folder"); /' \
    -e "s/or bad('Relevé déjà pris') }/or bad('Relevé déjà pris'); hook(\"created\") }/" \
    -e 's|move(\$app,"\$root/\$out.app") })|move($app,"$root/$out.app"); hook("left") })|' \
    -e 's/dir(folder(\$park,\$_)) for 0,1; /&hook("parked"); /' \
    -e 's|move(\$a,folder(\$to,\$i)."/\$n");|& hook($to eq $park ? "moving out" : "moving in");|' "$work/update-6640.sh"
  for h in '"folder"' '"created"' '"left"' '"parked"' '"moving out"'; do
    [ "$(grep -cF "$h" "$work/update-6640.sh")" = 1 ] || fail "hook $h is not in place"
  done
}
tools="$work/none"
# The block as written. Only the place of Applications and, where a case says so, one tool are invented.
use() {
  sed -e "s|/Applications/|$HOME/Applications/|g" -e "s|^export PATH=|export PATH=$tools:|" "$here/blocks/$1" > "$work/block"
  [ "$(grep -c "$HOME/Applications/" "$work/block")" -ge 1 ] && grep -Fq "PATH=$tools:" "$work/block" || fail "block $1 not adapted"
  if [ -n "${2:-}" ]; then sed -i '' -e "$2" "$work/block"; fi
  "$shell" "$work/block" > "$work/said" 2>&1
}
says() { grep -Fq -- "$1" "$work/said" || fail "expected « $1 »"; }
tree() { (cd "$HOME" && find . ! -name '*.pulse' -exec stat -f '%HT %i %z %m %N' {} + | sort); }
data() { (cd "$HOME" && find .txcode 'Library/Application Support/txcode-v2' -type f -exec stat -f '%i %z %m %N' {} + -exec shasum -a 256 {} + | sort); }
same_data() { data | cmp - "$work/data" || fail "$1: the data in place has changed"; }
refuses() {
  tree > "$work/tree"
  if use "$1"; then fail "block $1 went through"; fi
  says "REFUSED"; says "$2"
  tree | cmp - "$work/tree" || fail "block $1 refused but changed something"
}
halt() { HALT=$2; if invoke "$1"; then fail "$2: not interrupted"; fi; HALT=''; }
is() { grep -Fq "\"$2\"" "$1/Contents/Info.plist" || fail "$1 is not $2"; }
aside() { use 4 || fail 'block 4'; says 'READY: set aside as '; [ ! -e "$root" ] && ls -d "$root"-stopped-* > /dev/null || fail 'not set aside'; }
# where to stop | the last line then expected | the action of its row
go() {
  local at=$1 last=$2 action=$3
  fixture; data > "$work/data"; halt "$up" "$at"
  use 0 || fail 'block 0'; says "$last"; says 'Tx Code is closed'
  case $action in A|B|C) [ "$at" = folder ] || says 'RUN: OVER' ;; esac
  same_data "$at"
  case $action in
    A) says "+ $old  $app"; says "- $root/5954.app"
       case $at in folder) refuses 3 'no ordinary folder and record' ;; 'DÉBUT aller retrait') refuses 3 'Applications already has' ;; *) refuses 3 'does not call for block 3' ;; esac ;;
    B) says "- $app"; says "+ $old  $root/5954.app"; refuses 4 '5954 is not in Applications'
       use 3 || fail 'block 3'; says 'BACK: 5954 is in Applications'; [ ! -e "$root/5954.app" ] || fail 'still parked'
       refuses 3 'Applications already has' ;;
    C) says "+ $new  $app"; case $at in swapped) refuses 3 'Applications already has'; refuses 4 '5954 is not in Applications' ;; *) refuses 3 'does not call for block 3'; refuses 4 'does not call for block 4' ;; esac
       pass "$back" --dry-run; pass "$back"; restored; cmp "$db" "$root/5954/data/statev2.sqlite"
       echo "PASS $shell, update stopped at « $at »: $action, 5954 again"; return ;;
  esac
  is "$app" "$old"; same_data "$at, once put right"
  aside; is "$app" "$old"; same_data "$at, once set aside"
  pass "$up"; is "$app" "$new"
  echo "PASS $shell, update stopped at « $at »: $action, set aside, and a whole update passes after it"
}
ret() {
  local at=$1 last=$2 action=$3 reason=${4:-}
  reset_back; data > "$work/data"; halt "$back" "$at"
  use 0 || fail 'block 0'; says 'RUN: OVER'; says "LAST LINE: $last"
  case $action in
    D) says "+ $new  $app"; same_data "$at"; refuses 3 "$reason"; refuses 4 'block 4'
       pass "$back" --dry-run; pass "$back"; finished "${5:-1}" ;;
    out) says "- $app"; same_data "$at"; refuses 4 'block 4'
       use 3 || fail 'block 3'; says 'BACK: 6640 is in Applications'; is "$app" "$new"; same_data "$at, once put right"
       if [ "$reason" = again ]; then pass "$back"; finished 1
       else reject 'Pas de nouvelle tentative' "$back"; is "$app" "$new"; same_data "$at, after the refusal"; fi ;;
    F) says "- $app"; refuses 3 "$reason"; refuses 4 'block 4'
       cmp "$root/5954/data/statev2.sqlite" "$work/upgraded/Library/Application Support/txcode-5954-6640/5954/data/statev2.sqlite" ;;
    old) says "- $app"; data > "$work/data"; refuses 4 'block 4'
       use 3 || fail 'block 3'; says 'BACK: 5954 is in Applications'; is "$app" "$old"; same_data "$at"
       cmp "$db" "$root/5954/data/statev2.sqlite"; restored
       [ "$(sqlite3 "$root/6640/data/statev2.sqlite" 'select group_concat(body) from messages')" = first,newer ] || fail 'what 6640 wrote' ;;
    done) says "+ $old  $app"; refuses 3 "$reason"; refuses 4 'block 4'; restored ;;
  esac
  echo "PASS $shell, way back stopped at « $at »: $action"
}
stub() { mkdir -p "$work/desk"; printf '#!/bin/bash\n%s\n' "$2" > "$work/desk/$1"; chmod 700 "$work/desk/$1"; }
case $part in
go)
  for shell in /bin/bash /bin/zsh; do
    go folder 'RUN: a folder without a record' A
    go created 'LAST LINE: none, the record is empty' A
    go "aller $app -> $root/5954.app | $root/6640.app -> $app" 'LAST LINE: aller /' A
    go "données=$user interface=$desktop | 5954=$root/5954 | 6640=$root/6640 | préparation=$root/restore" 'LAST LINE: données=' A
    for step in verrou image préparation copie contrôle; do
      go "DÉBUT aller $step" "LAST LINE: DÉBUT aller $step" A; go "FIN aller $step" "LAST LINE: FIN aller $step" A
    done
    go SHA256 'LAST LINE: SHA256 ' A
    go 'DÉBUT aller retrait' 'LAST LINE: DÉBUT aller retrait' A
    go left 'LAST LINE: DÉBUT aller retrait' B
    go 'FIN aller retrait' 'LAST LINE: FIN aller retrait' B
    go 'DÉBUT aller installation' 'LAST LINE: DÉBUT aller installation' B
    go swapped 'LAST LINE: DÉBUT aller installation' C
    go 'FIN aller installation' 'LAST LINE: FIN aller installation' C
  done ;;
back)
  upgraded
  for shell in /bin/bash /bin/zsh; do
    ret started 'FIN aller installation' D 'does not call for block 3' 0
    for step in verrou copie contrôle; do for word in DÉBUT FIN; do ret "$word retour $step" "$word retour $step" D 'does not call for block 3'; done; done
    ret 'DÉBUT retour retrait' 'DÉBUT retour retrait' D 'Applications already has'
    ret left 'DÉBUT retour retrait' out again
    ret 'FIN retour retrait' 'FIN retour retrait' out
    ret 'DÉBUT retour rangement' 'DÉBUT retour rangement' out
    ret parked 'DÉBUT retour rangement' out
    ret 'moving out' 'DÉBUT retour rangement' F 'part of the data has been moved'
    ret 'FIN retour rangement' 'FIN retour rangement' F 'does not call for block 3'
    ret 'DÉBUT retour remise' 'DÉBUT retour remise' F 'does not call for block 3'
    ret 'moving in' 'DÉBUT retour remise' F 'does not call for block 3'
    ret returned 'DÉBUT retour remise' F 'does not call for block 3'
    ret 'FIN retour remise' 'FIN retour remise' old
    ret 'DÉBUT retour installation' 'DÉBUT retour installation' old
    ret swapped 'DÉBUT retour installation' done 'Applications already has'
    ret 'FIN retour installation' 'FIN retour installation' done 'does not call for block 3'
  done ;;
alive)
  # The real script, held still between two lines: seen alive, and nothing acts beside it. Then it goes on to its end.
  alive() {
    local tool=$1 at=$2 mode=${3:-}
    (export WAIT="$at"; invoke "$tool") & pid=$!
    for ((n=0; n<600; n++)); do [ ! -d "$HOME/waiting" ] || break; sleep 0.1; done
    [ -d "$HOME/waiting" ] || fail "$at: never reached"
    use 0 || fail 'block 0'; says 'RUN: STILL ACTIVE'
    refuses 3 'the run is still active'; refuses 4 'the run is still active'
    if [ "$mode" = unlocked ]; then
      use 3 '/flock/d' || fail 'the lock is not what stops block 3'; says BACK
      rmdir "$HOME/waiting"; wait "$pid" && fail 'the script went on over a moved application'; pid=''
    else rmdir "$HOME/waiting"; wait "$pid" || fail "$at: the run did not finish"; pid=''; use 0; says 'RUN: OVER'; fi
    echo "PASS $shell, alive at « $at »${mode:+, and without the lock line block 3 acts}"
  }
  upgraded
  for shell in /bin/bash /bin/zsh; do
    for at in 'DÉBUT aller verrou' 'DÉBUT aller contrôle' 'DÉBUT aller retrait' 'FIN aller retrait' 'DÉBUT aller installation'; do fixture; alive "$up" "$at"; done
    for at in 'DÉBUT retour copie' 'FIN retour retrait' 'DÉBUT retour rangement' 'FIN retour remise' 'DÉBUT retour installation'; do reset_back; alive "$back" "$at"; done
    fixture; alive "$up" 'FIN aller retrait' unlocked
  done ;;
wrong)
  shell=/bin/zsh
  out() { fixture; halt "$up" 'FIN aller retrait'; }
  early() { fixture; halt "$up" 'FIN aller copie'; }
  ok() { echo "PASS wrong state refused, nothing changed: $1"; }
  out; plist "$root/5954.app" "$new"; refuses 3 '5954.app is not version'; ok 'block 3, wrong version parked'
  out; mv "$root/5954.app" "$HOME/elsewhere"; refuses 3 'no ordinary 5954.app'; ln -s "$HOME/elsewhere" "$root/5954.app"; refuses 3 'no ordinary 5954.app'; ok 'block 3, parked application missing, or a link'
  out; mkdir "$app"; refuses 3 'Applications already has'; rmdir "$app"; ln -s nowhere "$app"; refuses 3 'Applications already has'; ok 'block 3, place taken, by a dead link too'
  out; mkdir "$HOME/Applications/Tx Code (Nightly).app"; refuses 3 '(Nightly)'; ok 'block 3, a Nightly'
  out; mv "$db" "$HOME/moved"; refuses 3 'the database is not in its place'; : > "$db"; refuses 3 'the database is not in its place'
  rm "$db"; ln -s "$HOME/moved" "$db"; refuses 3 'the database is not in its place'; ok 'block 3, database missing, empty, or a link'
  out; mkdir "$root/6640"; refuses 3 'an update never makes'; ok 'block 3, a 6640 folder after an update'
  out; mv "$log" "$HOME/record"; refuses 3 'no ordinary folder and record'; ln -s "$HOME/record" "$log"; refuses 3 'no ordinary folder and record'; ok 'block 3, record missing, or a link'
  out; mv "$root" "$HOME/real"; refuses 3 'no ordinary folder and record'; refuses 4 'no ordinary folder'; ln -s "$HOME/real" "$root"; refuses 3 'no ordinary folder and record'; refuses 4 'no ordinary folder'; ok 'both blocks, folder missing, or a link'
  out; printf 'DÉBUT aller inst' >> "$log"; use 0; says 'THE LAST LINE IS CUT SHORT'; refuses 3 'does not call for block 3'; refuses 4 'block 4'; ok 'both blocks, a last line cut short'
  out; chmod 555 "$HOME/Applications"; refuses 3 'macOS refused the move'; chmod 755 "$HOME/Applications"; use 3 || fail 'second go'; says BACK; ok 'block 3, move refused by the system, then allowed'
  tools="$work/desk"
  stub ps 'echo /bin/zsh; echo "/Applications/Tx Code.app/Contents/MacOS/Tx Code"'; out; use 0; says 'Tx Code is OPEN'; refuses 3 'Tx Code is open'
  stub ps 'exit 1'; refuses 3 'list of programs'; stub ps 'exit 0'; refuses 3 'list of programs'; rm "$work/desk/ps"; tools="$work/none"; ok 'block 3, Tx Code open, or the list unreadable'
  upgraded
  reset_back; halt "$back" 'FIN retour remise'; cp "$db" "$root/restore/data/statev2.sqlite"; refuses 3 'not where the record says'
  reset_back; halt "$back" 'FIN retour remise'; mv "$root/6640/data/statev2.sqlite" "$HOME/moved"; refuses 3 'not where the record says'; ok 'block 3, data not where the end of a way back leaves it'
  reset_back; halt "$back" 'FIN retour retrait'; mkdir "$HOME/other"; ln -s "$HOME/other" "$root/6640"; refuses 3 'not an ordinary one'; ok 'block 3, 6640 folder a link'
  early; plist "$app" "$new"; refuses 4 '5954 is not in Applications'; mv "$app" "$HOME/elsewhere"; refuses 4 '5954 is not in Applications'; ln -s "$HOME/elsewhere" "$app"; refuses 4 '5954 is not in Applications'; ok 'block 4, 5954 not in Applications'
  early; mkdir "$root/5954.app"; refuses 4 'a parked 5954.app'; rmdir "$root/5954.app"; mkdir "$root/6640"; refuses 4 '6640 folder'; ok 'block 4, something parked'
  early; : > "$log"; refuses 4 'files without a record'; rm "$log"; refuses 4 'files without a record'; ok 'block 4, files without a record'
  early; rm -rf -- "$root/mount"; ln -s "$HOME" "$root/mount"; refuses 4 'no ordinary folder'; ok 'block 4, mount a link'
  early; chmod 555 "$lib"; refuses 4 'macOS refused the move'; chmod 755 "$lib"; ok 'block 4, move refused by the system'
  tools="$work/desk"; stub date 'echo 20260101-000000'
  early; mkdir "$root-stopped-20260101-000000"; refuses 4 'its new name is taken'; ok 'block 4, new name taken'
  stub stat 'if [ -e "$HOME/attached" ] && [ "${3##*/}" = mount ]; then echo 999; else exec /usr/bin/stat "$@"; fi'
  early; touch "$HOME/attached"; stub hdiutil 'exit 1'; refuses 4 'does not detach'; stub hdiutil 'exit 0'; refuses 4 'still attached'
  stub hdiutil 'rm "$HOME/attached"'; use 4 || fail 'image'; says READY; [ ! -e "$HOME/attached" ] || fail 'left attached'; ok 'block 4, image that does not detach; detached when it can be' ;;
paste)
  # An interactive zsh whose usual commands are replaced by others: the blocks must not notice.
  shell="$work/paste"
  mkdir "$work/rc"; for c in mv ls grep tail stat date find; do echo "alias $c='echo replaced'"; done > "$work/rc/.zshrc"
  echo 'perl() { echo replaced; }; plutil() { echo replaced; }; ps() { echo replaced; }' >> "$work/rc/.zshrc"
  printf '#!/bin/bash\nZDOTDIR="%s" exec /bin/zsh -i < "$1"\n' "$work/rc" > "$shell"; chmod 700 "$shell"
  go 'FIN aller retrait' 'LAST LINE: FIN aller retrait' B
  go 'DÉBUT aller installation' 'LAST LINE: DÉBUT aller installation' B
  upgraded; ret 'FIN retour remise' 'FIN retour remise' old ;;
esac
