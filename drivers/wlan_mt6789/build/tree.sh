# Private preparation and rollback for the paired kernel/source build trees.
tree_lock() {
	[ -d "$W" ] && [ ! -L "$W" ] || { echo "Unsafe build workspace: $W" >&2; return 1; }
	[ ! -L "$W/.build.lock" ] || { echo "Linked build lock" >&2; return 1; }
	if [ "$(readlink /proc/self/fd/9 2>/dev/null || :)" != "$W/.build.lock" ]; then exec 9>"$W/.build.lock"; fi
	flock -n 9 || { echo "Another build owns $W" >&2; return 1; }
}

tree_recover() {
	local path had_k had_src name had
	[ ! -L "$W/.tree-recovery" ] || return 1
	[ -f "$W/.tree-recovery" ] || return 0
	{ IFS= read -r path; IFS= read -r had_k; IFS= read -r had_src; } < "$W/.tree-recovery"
	case "$path" in "$W"/.tree.*) ;; *) echo "Invalid tree recovery record" >&2; return 1;; esac
	[ "$(dirname "$path")" = "$W" ] && [[ ${path##*/} =~ ^\.tree\.[A-Za-z0-9]+$ ]] || return 1
	[ -d "$path" ] && [ ! -L "$path" ] || return 1
	for name in k src; do
		had=$had_k; [ "$name" != src ] || had=$had_src
		case "$had" in yes|no) ;; *) return 1;; esac
		[ ! -L "$W/$name" ] && [ ! -L "$path/old-$name" ] || return 1
		if [ -d "$path/old-$name" ]; then
			[ ! -e "$W/$name" ] || mv -T "$W/$name" "$path/rejected-$name" || return 1
			mv -T "$path/old-$name" "$W/$name" || return 1
		elif [ "$had" = no ] && [ -e "$W/$name" ]; then
			mv -T "$W/$name" "$path/rejected-$name" || return 1
		fi
	done
	rm -f -- "$W/.tree-recovery" || return 1
	rm -rf -- "${path:?}"
}

tree_begin() {
	tree_lock
	tree_recover
	TREE_STAGE=$(mktemp -d "$W/.tree.XXXXXXXX")
	trap 'tree_finish $?' EXIT
	trap 'exit 130' HUP INT TERM
}

tree_finish() {
	local status=$1
	trap - EXIT
	if [ -f "$W/.tree-recovery" ]; then
		tree_recover || { echo "Tree recovery incomplete: $W/.tree-recovery" >&2; exit 1; }
	elif [ -n "${TREE_STAGE:-}" ] && [ -d "$TREE_STAGE" ]; then
		rm -rf -- "${TREE_STAGE:?}"
	fi
	exit "$status"
}

tree_publish() {
	local name had_k=no had_src=no
	for name in k src; do
		[ -d "$TREE_STAGE/$name" ] && [ ! -L "$W/$name" ] || return 1
	done
	[ ! -e "$W/k" ] || had_k=yes
	[ ! -e "$W/src" ] || had_src=yes
	printf '%s\n%s\n%s\n' "$TREE_STAGE" "$had_k" "$had_src" > "$W/.tree-recovery"
	sync "$W/.tree-recovery"
	for name in k src; do
		[ ! -e "$W/$name" ] || mv -T "$W/$name" "$TREE_STAGE/old-$name"
		mv -T "$TREE_STAGE/$name" "$W/$name"
	done
	sync "$W"
	rm -- "$W/.tree-recovery"
	rm -rf -- "${TREE_STAGE:?}"
	TREE_STAGE=
}
