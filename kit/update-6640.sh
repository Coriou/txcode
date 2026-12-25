#!/bin/bash
# One pass only; a way back stopped before anything moved may start again. Use Terminal. The pinned Intel DMG must already be in Downloads.
set -eu; umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin LC_ALL=C
exec /usr/bin/caffeinate -i /usr/bin/perl - "$@" <<'PERL'
use strict; use warnings; use IO::Select; $SIG{PIPE}='IGNORE'; $|=1;
use Fcntl qw(:DEFAULT :mode :flock); use IO::Handle; use IPC::Open2; use Digest::SHA;
use Time::HiRes qw(time sleep lstat utime);
my $back = @ARGV && $ARGV[0] eq '--back' && shift; my $dry = @ARGV && $ARGV[0] eq '--dry-run' && shift;
die "À lancer sur le Mac, sans sudo : update-6640.sh ou back-to-5954.sh, avec --dry-run ou rien\n" if @ARGV || $^O ne 'darwin' || !$<;
my $home=$ENV{HOME}; my $apps='/Applications'; my $lib="$home/Library/Application Support";
my $root="$lib/txcode-5954-6640"; my $log="$root/record.txt";
my $app="$apps/Tx Code.app"; my ($old,$new)=('0.1.16-nightly.20261209.5954','0.1.18-nightly.20261222.6640');
my $dmg="$home/Downloads/Tx-Code-$new-x64.dmg";
my $sha='b7b31c98f68ab95e751d1df2d73dbd084f097f1b2c8a5ab319b841a1e939fade';
my ($live,$raw,$stage,$park)=('',"$root/5954","$root/restore","$root/6640");
my @live=("$home/.txcode/userdata","$lib/txcode-v2"); my $lock="$live[0]/server-owner.sqlite";
my ($direction,$src,$dst,$out,$in)=$back ? ('retour',$raw,$stage,'6640','5954') : ('aller',$live,$raw,'5954','6640');
my ($record,$watch,$reader,$writer,$owner,$digest,$baseline,$reserve,$begun,$touched,$again); my $main=$$;
sub bad { my $code=0+$!; die "$_[0] (code $code)\n" }
sub exists_at { return 1 if lstat $_[0]; bad("Lecture impossible : $_[0]") unless $!{ENOENT}; return 0 }
sub report {
    print "ARRÊT. Gardez Tx Code fermé. Relevé : $log (+ présent, - absent)\n";
    for ($app,"$root/5954.app","$root/6640.app","$root/mount",@live,map { ("$_/data","$_/desktop") } ($raw,$park,$stage)) {
        print((exists_at($_) ? " + " : " - "), "$_\n");
        if (-d $_ && !-l $_) { for my $n (qw(statev2.sqlite statev2.sqlite-wal statev2.sqlite-shm)) {
            print "   $n ",-s "$_/$n"," octets\n" if -f "$_/$n" && !-l "$_/$n";
        } }
    }
}
sub run {
    my $tool=$_[0] eq '/bin/sh' ? 'lsof' : $_[0];
    my $pid=open my $p,'-|',@_ or bad("Outil impossible à lancer : $tool"); my $ready=IO::Select->new($p); my $s='';
    while (1) {
        unless (eval { healthy(); 1 }) { kill 'TERM',$pid; die $@ }
        next unless $ready->can_read(1);
        my $n=sysread $p,my $buf,65536; bad("Réponse illisible : $tool") unless defined $n; last unless $n; $s.=$buf;
    }
    close $p or die "L'outil $tool a échoué (état ".($?>>8).")\n"; return $s;
}
sub note {
    # F_FULLFSYNC: the drive empties its own cache, not only the system's.
    (print $record "$_[0]\n") && $record->flush && $record->sync && fcntl($record,51,0) or bad('Relevé impossible à écrire');
    print "$_[0]\n";
}
sub dir { mkdir $_[0],0700 or bad("Création impossible : $_[0]") }
sub move {
    my ($a,$b)=@_; die "Emplacement déjà occupé : $b\n" if exists_at($b);
    # Darwin renameatx_np(AT_FDCWD, ..., RENAME_EXCL). No copying or replacement.
    syscall(488,-2,$a,-2,$b,4)==0 or bad("Déplacement impossible : $a");
}
my $dev=(lstat $lib)[0]; sub meta {
    my @s=lstat $_[0] or bad("Introuvable : $_[0]"); die "Lien, type de fichier ou disque inattendu : $_[0]\n" unless $s[0]==$dev &&
        (S_ISDIR($s[2]) || (S_ISREG($s[2]) && $s[3]==1) ||
        # 6640 may have made links for a Codex account. Going back only renames their parent, never follows them.
        (S_ISLNK($s[2]) && $back && $_[0] =~ m{^\Q$live[0]\E/[^/]+/}));
    return join '/',@s[1,2,7],map { sprintf '%.9f',$_ } @s[9,10];
}
sub folder { my ($base,$i)=@_; return !$base ? $live[$i] : $base.($i ? '/desktop' : '/data') }
sub walk {
    my ($h,$path,$key)=@_; $h->{$key}=meta($path); return unless -d _;
    opendir my $d,$path or bad("Dossier illisible : $path");
    while (1) {
        $!=0; my $n=readdir $d; bad("Dossier illisible : $path") if !defined($n) && $!; last unless defined $n;
        next if $n eq '.' || $n eq '..';
        next if $key eq '0' && $n =~ /\A(?:server-owner\.sqlite|logs|browser-artifacts|server-browser)\z/;
        next if $key eq '1' && $n !~ /\A(?:Local Storage|IndexedDB|WebStorage|Local State|Preferences|Cookies(?:-.*)?|Session Storage|Network)\z/;
        walk($h,"$path/$n","$key/$n");
    }
}
sub inventory { my %h; walk(\%h,folder($_[0],$_),"$_") for 0,1; return \%h }
sub stamp { my $h=shift; my $s=Digest::SHA->new(256); $s->add("$_\0$h->{$_}\0") for sort keys %$h; $s->hexdigest }
sub size {
    my $h=shift; my $n=0;
    for (values %$h) { my (undef,$mode,$bytes)=split '/'; $n+=4096+(S_ISREG($mode)?$bytes:0) } return $n;
}
sub require_data {
    my $u=folder(shift,0);
    for ("$u/statev2.sqlite","$u/settings.json") { die "Fichier absent ou vide : $_\n" unless -f && -s }
    for my $db ("$u/state.sqlite","$u/statev2.sqlite") {
        die "Base ou journal inattendu : $db\n" if -e "$db-journal" || ((-e $db || -e "$db-wal" || -e "$db-shm") && !(-f $db && -s $db));
    }
}
sub space {
    my $need=shift; my ($kb)=run('df','-Pk',$lib)=~/^\S+\s+\d+\s+\d+\s+(\d+)\s+/m;
    die sprintf("Espace libre insuffisant ou inconnu, il faut %.1f Go\n",$need/1e9) unless defined($kb) && $kb*1024 >= $need;
}
sub healthy {
    return unless $watch;
    die "Le disque ne répond plus assez vite\n" if waitpid($watch,1)!=0 || time-(lstat "$root/$direction.pulse")[9]>30;
}
sub quiet {
    healthy();
    my $services=run('launchctl','list'); die "Liste des services illisible\n" unless $services =~ /PID\s+Status\s+Label/;
    die "Service Tx Code chargé\n" if $services =~ /net\.coriou\.txcode\.service(?:\.|\s|$)/;
    my $ps=run('ps','-axww','-o','comm='); die "Liste des programmes illisible\n" unless $ps =~ /\S/;
    die "Tx Code ouvert\n" if $ps =~ m{(?:^\s*|/)Tx Code(?:[ /.(]|$)}m;
}
sub closed {
    quiet();
    if ($owner) { (print $writer "SELECT 1;\n") && (<$reader>//'') eq "1\n" or die "Verrou des données perdu\n" }
    my $h=inventory($live); my %ids=map { (split '/')[0] => 1 } values %$h;
    my ($id)=split '/',meta($lock); $ids{$id}=1;
    opendir my $anchor,$live[0] or bad("Dossier illisible : $live[0]"); my ($pid,$disk,$seen,$locked,@open,$odd,$who);
    # Another program may read a file for a moment. Only a try where nobody does counts.
    for my $try (1..3) {
        ($pid,$disk,$seen,$locked,$who)=();
        # Whole-line match: a warning may be printed in the middle of a normal line.
        # The descriptor's name is not used, so any name without a space will do: 12, cwd, *000 from 10000 up, fp. for a fileport.
        @open=split /\n/,run('/bin/sh','-c','exec lsof -nP -FpDfi 2>&1');
        ($odd)=grep { !/^(?:p\d+|f\S+|D0x[0-9a-f]+|i\d+)$/ } @open;
        for (@open) {
            $pid=$1 if /^p(\d+)/; undef $disk if /^f/; $disk=hex $1 if /^D(0x\w+)/;
            next unless /^i(\d+)$/ && defined($disk) && $disk==$dev && $ids{$1};
            if ($pid==$$) { $seen=1; next }
            if ($owner && $pid==$owner && $1==$id) { $locked=1; next }
            $who//=$pid;
        }
        last unless defined($odd) || defined $who;
        if (defined $who) {
            my $name=eval { run('ps','-p',$who,'-o','comm=') }//'';
            $who=($name =~ m{([^/\n]+)\n*\z} ? $1 : 'un programme déjà parti')." (PID $who)";
            print "Données lues ou écrites par $who, essai $try sur 3\n";
        }
        print "Réponse peu claire de lsof, essai $try sur 3 : $odd\n" if defined $odd;
        sleep 3 if $try<3;
    }
    die "Fichiers ouverts impossibles à vérifier\n" if defined $odd;
    die "Données ouvertes par $who\n" if defined $who;
    die "Contrôle des fichiers ouverts incomplet\n" unless $seen && (!$owner || $locked);
    quiet(); # A service or Tx Code may have started since the first try.
    # An earlier try was thrown away: whoever it named may have written, then left.
    die "Données modifiées pendant le contrôle\n" unless stamp(inventory($live)) eq stamp($h);
    healthy(); return $h;
}
sub step {
    my ($name,$need,$action)=@_; note("DÉBUT $direction $name"); healthy(); space($reserve+$need);
    $action->(); healthy(); note("FIN $direction $name");
}
sub pump {
    my ($fh,$to)=@_; my $hash=Digest::SHA->new(256); my $total=0;
    while (1) {
        healthy(); my $t=time; my $n=sysread $fh,my $buf,16<<20; bad('Lecture impossible') unless defined $n;
        die "Lecture trop lente\n" if time-$t>30; last unless $n;
        if ($to) { (syswrite($to,$buf)//-1)==$n && $to->sync or bad('Écriture incomplète') }
        $hash->add($buf); $total+=$n; die "Disque trop lent\n" if time-$t>30;
        print "  $total octets\n" unless $total % (1<<30);
        my $pause=$n/40e6-(time-$t); sleep $pause if $pause>0;
    }
    return "$total/".$hash->hexdigest;
}
sub copy_data {
    my ($files)=@_; my $tree=Digest::SHA->new(256); dir($dst);
    for my $key (sort keys %$files) {
        my ($i,$suffix)=$key =~ m{^(\d)(.*)}s;
        my ($a,$b)=map { folder($_,$i).$suffix } ($src,$dst);
        die "Données modifiées : $a\n" unless meta($a) eq $files->{$key};
        my (undef,$mode,$bytes)=split '/',$files->{$key}; $tree->add("$key\0$mode\0");
        if (S_ISDIR($mode)) { dir($b); next }
        sysopen my $f,$a,O_RDONLY|O_NOFOLLOW or bad("Ouverture impossible : $a");
        sysopen my $g,$b,O_RDWR|O_CREAT|O_EXCL,0600 or bad("Création impossible : $b");
        fcntl($_,48,1) or bad('Lecture directe du disque impossible') for $f,$g;
        my $s=pump($f,$g); sysseek($g,0,0) or bad("Relecture impossible : $b");
        die "Copie différente de l'original : $a\n" unless $s =~ m{^$bytes/} && $s eq pump($g,undef);
        close $g or bad("Fermeture impossible : $b"); $tree->add("$s\0");
    }
    for my $key (reverse sort keys %$files) {
        my (undef,$mode,undef,$mtime)=split '/',$files->{$key}; my ($i,$tail)=$key =~ m{^(\d)(.*)}s;
        my $b=folder($dst,$i).$tail; chmod($mode&0777,$b) && utime($mtime,$mtime,$b) or bad("Droits ou date refusés : $b");
    }
    die "Données modifiées pendant la copie\n" unless stamp(inventory($src)) eq stamp($files);
    my $sum=$tree->hexdigest; die "Sauvegarde modifiée, empreinte différente\n" if $back && $sum ne $digest;
    note("SHA256 $sum") unless $back;
}
# A read-only SQLite connection may still rewrite SHM. Give it a disposable index.
sub verify {
    print "Contrôle de la base : rien ne s'affiche pendant longtemps, 30 à 45 minutes. C'est normal, laissez faire.\n";
    for my $name (qw(statev2.sqlite state.sqlite)) {
        my $db="$dst/data/$name"; next unless -f $db;
        my $tmp="$root/$direction-$name"; my $shm="$db-shm"; my $has=-e $shm;
        move($shm,"$tmp.saved") if $has; my $wal=-e "$db-wal";
        for ($shm, $wal ? () : "$db-wal") { sysopen my $f,$_,O_CREAT|O_EXCL|O_WRONLY,0600 or bad("Création impossible : $_") }
        my $v2=$name eq 'statev2.sqlite';
        my $sql=$v2 ? "SELECT max(migration_id),(SELECT count(*) FROM scheduled_tasks WHERE enabled<>0),(SELECT count(*) FROM orchestration_v2_effect_outbox WHERE status IN ('pending','running')) FROM effect_sql_migrations;" : '';
        my $answer=run('sqlite3','-batch','-bail','-init','/dev/null','-readonly',$db,"PRAGMA quick_check; $sql");
        die "Contrôle refusé : $name abîmée, d'une autre version ou avec un travail en attente\n" unless $answer eq ($v2 ? "ok\n133|0|0\n" : "ok\n");
        move($shm,"$tmp.index"); move("$db-wal","$tmp.empty") unless $wal; move("$tmp.saved",$shm) if $has;
    }
}
sub genuine {
    # Once the attempt has begun a new download cannot save it.
    my $then=$begun ? 'Voyez avec le bureau' : 'Mettez-le à la corbeille et reprenez-le avec curl';
    die "DMG absent : $dmg\n" unless -f $dmg && !-l $dmg && -s $dmg;
    die "Ce DMG n'est pas le bon, empreinte différente. $then : $dmg\n" unless run('shasum','-a','256',$dmg) =~ /^$sha /;
    die "DMG pris avec un navigateur, macOS le bloquerait. $then : $dmg\n" if run('xattr',$dmg) =~ /com\.apple\.quarantine/;
}
sub version {
    my ($path,$v)=@_; die "Application absente ou inattendue : $path\n" unless -d $path && !-l $path;
    my @p=('plutil','-extract');
    for (['CFBundleIdentifier','net.coriou.txcode'],['CFBundleShortVersionString',$v]) {
        die "Version inattendue, il faut $v : $path\n" unless run(@p,$_->[0],'raw','-o','-',"$path/Contents/Info.plist") eq "$_->[1]\n";
    }
}
sub transfer {
    my ($from,$to,$h)=@_;
    for my $key (sort keys %$h) {
        next unless $key =~ m{^(\d)/([^/]+)$}; my ($i,$n)=($1,$2);
        my $a=folder($from,$i)."/$n"; die "Élément modifié : $a\n" unless meta($a) eq $h->{$key};
        move($a,folder($to,$i)."/$n");
    }
}
# What the stopped way back left goes under a new name. Nothing is deleted.
sub aside {
    my @t=localtime; my $to=sprintf "$root/arret-%04d%02d%02d-%02d%02d%02d",$t[5]+1900,$t[4]+1,@t[3,2,1,0];
    opendir my $d,$root or bad("Dossier illisible : $root"); my @left=grep { /\A(?:restore|retour[.-].+)\z/ } readdir $d;
    dir($to); move("$root/$_","$to/$_") for sort @left; print "Essai précédent mis de côté : $to\n";
}
my ($proof,$ready);
# What the copy was once read back. Moving it changes the two folders and the change time of what is renamed.
sub contents {
    my %h=%{shift()}; delete @h{0,1};
    for (keys %h) { $h{$_}=~s{/[^/]+$}{} if m{^\d/[^/]+$} }
    stamp(\%h)
}
sub intact { die "Copie modifiée\n" unless contents(shift) eq $proof }
sub unchanged { die "Données modifiées depuis le début\n" unless stamp(closed()) eq $baseline }
sub pulse {
    my $parent=$$; sysopen my $f,"$root/$direction.pulse",O_WRONLY|O_EXCL|O_CREAT,0600 or bad('Témoin du disque impossible');
    defined($watch=fork) or bad('Témoin du disque impossible'); return if $watch; close $record;
    while (getppid()==$parent) {
        my $t=time; sysseek($f,0,0) && syswrite($f,'x'x65536)==65536 && $f->sync && time-$t<=30 or exit 1;
        sleep 1;
    }
    exit;
}
for ($home,"$home/.txcode","$home/Library",$lib,@live,$apps) { meta($_); die "Ce n'est pas un dossier : $_\n" unless -d $_ }
if (exists_at($root)) {
    meta($root); unless (-f $log && !-l $log) { report(); die "Relevé absent\n" } meta($log);
    sysopen $record,$log,($dry ? O_RDONLY : O_RDWR|O_APPEND)|O_NOFOLLOW or bad('Relevé illisible');
    unless (flock($record,LOCK_EX|LOCK_NB)) { report(); die "Déjà en cours\n" }
    seek($record,0,0) or bad('Relevé illisible'); my @lines=<$record>; die "Relevé illisible\n" unless tell($record)==-s $record; print @lines;
    # DÉBUT alone: 6640 may already be in place. Its version, 5954 and the whole digest are checked below.
    # A stopped way back: the words only allow it, 6640 must also still be in Applications and nothing in its place here.
    $again=$back && @lines && $lines[-1] =~ /\A(?:(?:DÉBUT|FIN) retour (?:verrou|copie|contrôle)|DÉBUT retour retrait)\n\z/;
    unless ($again || $back && @lines && $lines[-1] =~ /\A(?:DÉBUT|FIN) aller installation\n\z/) { report(); die "Pas de nouvelle tentative\n" }
    ($digest)=map { /^SHA256 ([0-9a-f]{64})$/ } @lines; die "Empreinte absente du relevé\n" unless $digest;
} elsif ($back) { die "Sauvegarde introuvable\n" }
die "Dossier Applications protégé, ou Tx Code (Nightly) présent\n" if !-w $apps || exists_at("$apps/Tx Code (Nightly).app");
version($app,$back?$new:$old); meta($app);
if ($back) { meta($raw); meta("$root/5954.app"); version("$root/5954.app",$old); for ("$root/6640.app",$park) { die "Retour déjà commencé : $_\n" if exists_at($_) } }
else { genuine() }
my $current=closed();
die "Fichier de verrou inattendu : $lock\n" unless -f $lock && !grep { exists_at("$lock-$_") } qw(wal shm journal);
$baseline=stamp($current); require_data($live); require_data($src) if $back;
my $files=$back ? inventory($src) : $current; my $bytes=size($files); $reserve=2**30+($back ? 0 : 2*$bytes);
my ($appkb)=run('du','-sk',$app)=~/^(\d+)/ or die "Taille illisible : $app\n";
my $estimate=$reserve+$bytes+($back ? 0 : $appkb*1024); space($estimate);
printf "%s → %s, copie %.2f Go, espace requis estimé %.2f Go\n",$out,$in,$bytes/1e9,$estimate/1e9;
if ($dry) { print "Simulation réussie. Rien n'a été changé.\n"; exit }
open my $tty,'<','/dev/tty' or die "À lancer dans Terminal\n";
print "Tx Code fermé et tâches suspendues, passer à $in maintenant ? [oui/N] ";
die "Pas de « oui »\n" unless (<$tty>//'') eq "oui\n"; $begun=1;
unless ($back) { dir($root); sysopen $record,$log,O_RDWR|O_APPEND|O_CREAT|O_EXCL,0600 or bad('Relevé impossible à créer'); flock($record,LOCK_EX|LOCK_NB) or bad('Relevé déjà pris') }
END {
    my $rc=$?;
    if ($$==$main) {
        if ($watch && waitpid($watch,1)==0) { kill 'TERM',$watch; waitpid $watch,0 }
        if ($owner) { close $writer; waitpid $owner,0 }
        report() if $rc && $begun;
        print $touched ? "L'application ou les données ont pu être déplacées : la liste dit où."
            : $begun ? "L'application et les données n'ont pas été déplacées. Seul ce dossier a changé : $root"
            : "Ce lancement n'a rien changé.", " N'effacez rien et voyez avec le bureau avant tout nouvel essai.\n" if $rc;
    }
    $?=$rc;
}
aside() if $again;
# Going back, the first new line is DÉBUT: a cut on either side of it may start again.
unless ($back) {
    note("$direction $app -> $root/$out.app | $root/$in.app -> $app");
    note("données=$live[0] interface=$live[1] | 5954=$raw | 6640=$park | préparation=$stage");
}
note("DÉBUT $direction verrou"); pulse();
$owner=open2($reader,$writer,'sqlite3','-batch','-bail','-init','/dev/null',$lock);
print $writer "PRAGMA journal_mode=MEMORY; BEGIN EXCLUSIVE;\n"; die "Verrou des données refusé\n" unless (<$reader>//'') eq "memory\n";
unchanged(); note("FIN $direction verrou");
unless ($back) {
    step('image',$bytes,sub {
        genuine(); dir("$root/mount"); run('hdiutil','attach','-nobrowse','-readonly','-mountpoint',"$root/mount",$dmg);
    });
    my $bundle="$root/mount/Tx Code.app"; version($bundle,$new);
    my ($kb)=run('du','-sk',$bundle)=~/^(\d+)/ or die "Taille illisible : $bundle\n";
    step('préparation',$bytes+$kb*1024,sub {
        dir("$root/6640.app"); run('ditto',$bundle,"$root/6640.app"); run('hdiutil','detach',"$root/mount");
        version("$root/6640.app",$new); run('codesign','--verify','--deep','--strict',"$root/6640.app");
    });
}
step('copie',$bytes,sub { unchanged(); copy_data($files); $proof=contents(inventory($dst)) });
step('contrôle',0,sub { unchanged(); require_data($dst); verify(); require_data($dst) });
# The present app leaves first: no click may open it over missing or older data.
step('retrait',0,sub { $ready=inventory($dst); intact($ready); unchanged(); $touched=1; move($app,"$root/$out.app") });
if ($back) {
    step('rangement',0,sub { dir($park); dir(folder($park,$_)) for 0,1; unchanged(); transfer($live,$park,$current) });
    step('remise',0,sub {
        die "De nouvelles données sont apparues dans $live[0] ou $live[1]\n" if keys %{closed()} != 2;
        transfer($stage,$live,$ready); require_data($live); my $h=inventory($live); intact($h); $baseline=stamp($h);
    });
}
step('installation',0,sub { unchanged(); move("$root/$in.app",$app); version($app,$back?$old:$new); intact(inventory($raw)) unless $back; unchanged() });
print "Terminé : la version $in est dans Applications. Tx Code reste fermé, ouvrez-le quand le bureau le dit. Relevé : $log\n";
PERL
