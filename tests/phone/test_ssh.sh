# The icons SSH and SSH autostart with a stand-in for systemctl: each changes only its own part
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)"; trap 'rm -rf "${T:?}"' EXIT
FAILED=0
for t in ssh ssh-autostart; do for state in "active enabled" "inactive disabled" "active disabled" "inactive enabled"; do
	got="$(
		set -- $state; A=$1; E=$2; OWNER=droidian
		ip() { :; }; stop() { echo "$*"; exit 1; }
		systemctl() {
			local c x; for x in "$@"; do case "$x" in -*|*.service|*.socket|ssh) ;; *) c=$x;; esac; done
			case "$c" in is-active) [ $A = active ] || return 3;; is-enabled) [ $E = enabled ];; stop) A=inactive;; start) A=active;; enable) E=enabled;; disable) E=disabled;; esac
		}
		. tools/apps/phone/$t.sh
		LINK="$T/ssh.service"; rm -f "$LINK"; [ $E = disabled ] || ln -s /nowhere "$LINK" # never the real one
		run > /dev/null 2>&1
		[ $t = ssh ] || { [ -L "$LINK" ] && E=enabled || E=disabled; }
		echo "$A $E")"
	set -- $state
	case "$t $1" in ssh\ active) want="inactive $2";; ssh\ *) want="active $2";; esac
	if [ $t = ssh-autostart ]; then case "$2" in enabled) want="$1 disabled";; *) want="$1 enabled";; esac; fi
	if [ "$got" = "$want" ]; then echo "ok   $t: $state -> $got"; else echo "FAILED $t: $state -> $got, expected $want"; FAILED=1; fi
done; done
exit $FAILED
