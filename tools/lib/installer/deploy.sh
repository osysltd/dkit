# Used by tools/install.sh: builds the folder for the phone in private, checks it, and only then
# puts it in the place of the one that is there. If anything fails or is interrupted until the
# end of deploy(), the former folder and every file that points into it come back.
#
# SRC is the folder tools of the repository, DEST the one on the phone, BIN the folder of the
# commands, COMPLETIONS the one for their Tab key. A tool that has files outside of DEST with a
# path into it lists them in MANAGED and writes them in integrate(), with the path $APP_DEST.
# reload() makes the system read them again.

WORK=""    # new, old and saved: everything of one installation, next to DEST
SAVED=()   # the files outside of DEST, their copies are saved/<number>
CHANGED="" # yes: there is something to put back

effects() { OWNER="$OWNER" OWNER_ID="$OWNER_ID" python3 "$HELPERS/inventory.py" "$@"; }
setting_owned() { effects allowed "$WORK/effects" setting "$1"; }

capture_desktop() {
	local schema=org.gnome.desktop.app-folders key
	{
		printf 'setting %s|folder-children\n' "$schema"
		for key in apps name translate categories excluded-apps; do
			printf 'setting %s.folder:/org/gnome/desktop/app-folders/folders/dkit/|%s\n' "$schema" "$key"
		done
	} | effects remember-many "$WORK/effects" desktop || die "cannot save the app folder settings"
}

capture_effects() { # declared resources of one app, before any hook can change them
	local t="$1" kind value resources
	resources="$(app_load "$SRC" "$t" || exit 1
		for value in $MANAGED; do printf 'path %s\n' "$value"; done
		for value in $EXTERNAL; do printf 'external %s\n' "$value"; done
		for value in $SETTINGS; do printf 'setting %s\n' "$value"; done
		for value in $SERVICES; do printf 'service %s\n' "$value"; done)" || die "cannot read the resources of $t"
	effects remember-many "$WORK/effects" "$t" $GONE_TOOLS <<< "$resources" || die "cannot save the resources of $t"
}

hook() { # tool, function: runs this function of the tool in the repository if it has one
	(
		app_load "$SRC" "$1" || exit 1
		APP_DEST="$DEST/${APP_DIR#"$SRC/"}"
		[ "$(type -t "$2")" != function ] || "$2"
	)
}

among() { case " $(echo $2) " in *" $1 "*) ;; *) return 1;; esac; } # word, list of words

check_place() { # before anything is changed: is all this ours?
	local n old pending
	for n in dkit mon; do
		[ -e "$BIN/$n" ] || [ -L "$BIN/$n" ] || continue
		[ "$(readlink "$BIN/$n")" = "$DEST/dkit.sh" ] || die "$BIN/$n belongs to something else, nothing was changed"
	done
	for n in dkit mon; do
		[ -e "$COMPLETIONS/$n" ] || [ -L "$COMPLETIONS/$n" ] || continue
		[ "$(readlink "$COMPLETIONS/$n")" = "$DEST/lib/completion.sh" ] || die "$COMPLETIONS/$n belongs to something else, nothing was changed"
	done
	[ ! -L "$DEST" ] && { [ ! -e "$DEST" ] || [ -d "$DEST" ]; } || die "$DEST is not a folder, nothing was changed"
	for pending in "$DEST".??????/pending; do
		[ ! -f "$pending" ] || die "an installation needs recovery; run: sudo bash $SRC/install.sh --recover ${pending%/pending}"
	done
	for old in "$DEST".??????/old; do
		[ -d "$old" ] || continue
		[ -e "$DEST" ] || die "an installation was cut off. Bring back the former one, then start again: sudo mv $old $DEST"
		say "An installation was cut off, the version from before it is still in $old"
	done
}

stage() { # new folder, tools: only what belongs on the phone
	local tree="$1" t f kind path ext files=() have
	shift
	(cd "$SRC" && find dkit.sh devices lib \( -name '.*' -o -name __pycache__ -o -path lib/installer \) -prune -o \
		! -type d -printf '%y %p\0') > "$WORK/files" || die "cannot read $SRC"
	while IFS=' ' read -r -d '' kind path; do
		case "$kind:$path" in
		f:dkit.sh|f:devices/*.sh|f:lib/*.sh|f:lib/*.py|f:lib/cards/*.so) files+=("$path");;
		f:lib/cards/*.c) [ -f "$SRC/${path%.c}.so" ] && [ ! -L "$SRC/${path%.c}.so" ] || die "$path needs its built native library";;
		f:*) ;;
		*) die "$SRC/$path is a link or no normal file";;
		esac
	done < "$WORK/files"
	for t in "$@"; do
		path="$(app_path "$SRC" "$t")" || die "there is no tool $t"
		path="${path#"$SRC/"}"
		for ext in sh py c so; do
			f="${path%.sh}.$ext"
			[ ! -L "$SRC/$f" ] || die "$SRC/$f is a link"
			[ ! -e "$SRC/$f" ] || files+=("$f")
		done
	done
	mkdir "$tree" && (cd "$SRC" && cp --parents -- "${files[@]}" "$tree/") || die "cannot copy the commands"
	for f in "${files[@]}"; do
		case "$f" in *.sh) bash -n "$tree/$f" || die "$f is damaged";; esac
	done
	python3 -I -B "$SRC/lib/installer/check.py" "$tree" || die "the files of the tools do not fit together"
	have="$(app_list "$tree")" && [ "$(sort <<< "$have")" = "$(printf '%s\n' "$@" | sort)" ] || die "the tools were not copied completely"
	# the version for the records of the tools: the same files have the same one
	(set -o pipefail; cd "$tree" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -c 1-12 > "$WORK/version") &&
		mv "$WORK/version" "$tree/version" || die "cannot write the version"
	find "$tree" -type d -exec chmod 755 {} + && find "$tree" -type f -exec chmod 644 {} + && chmod 755 "$tree/dkit.sh" ||
		die "cannot set the rights"
	[ -z "$(find "$tree" ! -uid "$(stat -c %u "$WORK")")" ] || die "the copied files belong to somebody else"
}

save() { # files outside of DEST, before they are changed
	local f
	for f in "$@"; do
		[ -L "$f" ] || [ ! -d "$f" ] || die "$f is a folder"
		if [ -L "$f" ] || [ -e "$f" ]; then cp -a -- "$f" "$WORK/saved/${#SAVED[@]}" || die "cannot save $f"; fi
		SAVED+=("$f")
		printf '%s\n' "$f" >> "$WORK/saved-paths" || die "cannot record the saved path"
		effects remember "$WORK/effects" "${SAVED_OWNER:-launcher}" path "$f" || die "cannot record the interface ownership"
	done
}

put_back() { # false if one of the files is not as before
	local i f failed=0
	for i in "${!SAVED[@]}"; do
		f="${SAVED[i]}"
		if [ -L "$WORK/saved/$i" ] || [ -e "$WORK/saved/$i" ]; then
			mkdir -p "${f%/*}" && rm -f -- "$f" && cp -a -- "$WORK/saved/$i" "$f" || { echo "ERROR: $f is not as before, its copy is $WORK/saved/$i" >&2; failed=1; }
		elif [ -L "$f" ] || [ -e "$f" ]; then
			rm -f -- "$f" && { rmdir -- "${f%/*}" 2>/dev/null || true; } || { echo "ERROR: $f is new and could not be removed" >&2; failed=1; }
		fi
	done
	return $failed
}

restore_deployment() { # idempotent after a failed restore or interrupted tree move
	local t failed=0 current before new discarded
	current="$(effects tree "$DEST")" && before="$(cat "$WORK/tree-before")" && new="$(cat "$WORK/tree-new")" || return 1
	if [ "$current" != "$before" ] || [ -d "$WORK/old" ]; then
		[ "$current" = absent ] || [ "$current" = "$new" ] || { echo "ERROR: installed files changed after the interrupted operation; review $WORK" >&2; return 1; }
		if [ "$before" != absent ]; then
			[ -d "$WORK/old" ] && [ "$(effects tree "$WORK/old")" = "$before" ] || { echo "ERROR: the original tree cannot be verified in $WORK" >&2; return 1; }
		fi
		if [ -e "$DEST" ]; then
			discarded="$(mktemp -d "$WORK/failed.XXXXXX")" && mv -T "$DEST" "$discarded/tree" || return 1
		fi
		[ "$before" = absent ] || mv -T "$WORK/old" "$DEST" || { echo "ERROR: the former version is retained in $WORK/old" >&2; return 1; }
	fi
		put_back || failed=1
		[ ! -d "$WORK/effects" ] || effects rollback "$WORK/effects" || failed=1
		[ ! -f "$WORK/modules-changed" ] || depmod -a || failed=1
		if [ -f "$WORK/activated" ]; then
			for t in $DEPLOYED; do hook "$t" reload || { echo "ERROR: the system did not read the files of $t again" >&2; failed=1; }; done
		fi
		if [ $failed != 0 ]; then
			echo "ERROR: not everything is as before, look above. The copies are in $WORK" >&2
			return 1
		fi
		say "The commands and icons are as before"
	rm -rf "${WORK:?}"
	return 0
}

undeploy() { # at every end of deploy() before it is complete
	local code=$?
	trap - EXIT
	trap '' HUP INT TERM
	[ "$code" != 0 ] || code=1
	if [ -n "$CHANGED" ]; then restore_deployment || true
	else rm -rf "${WORK:?}"
	fi
	exit "$code"
}

recover_deployment() {
	local path="$1" f
	case "$path" in "$DEST".??????) ;; *) die "not an installation recovery directory";; esac
	[ ! -L "$path" ] && [ -d "$path" ] && [ "$(stat -c %u "$path")" = "$(id -u)" ] || die "not an owned installation recovery directory"
	for f in pending tree-before tree-new deployed saved-paths; do
		[ -f "$path/$f" ] && [ ! -L "$path/$f" ] || die "incomplete recovery record: $f"
	done
	WORK="$path"
	mapfile -t SAVED < "$WORK/saved-paths"
	DEPLOYED="$(cat "$WORK/deployed")"
	restore_deployment
}

prepare_deploy() { # capture original state before the package manager can start services
	local t stale="" icons
	REQUESTED="$1"; GONE_TOOLS="$3"
	DEPLOYED="$1 $2"
	mkdir -p "${DEST%/*}" "$BIN" && WORK="$(mktemp -d "$DEST.XXXXXX")" || die "cannot write to ${DEST%/*}"
	SAVED=() CHANGED=""
	trap undeploy EXIT
	trap 'exit 1' HUP INT TERM
	mkdir "$WORK/saved" || die "cannot write to $WORK"
	stage "$WORK/new" $DEPLOYED
	effects tree "$DEST" > "$WORK/tree-before" && effects tree "$WORK/new" > "$WORK/tree-new" || die "cannot identify installation trees"
	effects begin "$WORK/effects" "$DEST" || die "cannot read the installation ownership"
	capture_desktop
	icons="$DEPLOYED"
	if among doctor "$DEPLOYED"; then icons="$icons doctor-usb doctor-crash"; fi
	for t in $(icon_names); do among "$t" "$icons" || stale="$stale $t"; done
	save "$BIN/dkit" "$BIN/mon" "$COMPLETIONS/dkit" "$COMPLETIONS/mon"
	for t in $icons; do save_icon "$t"; done
	for t in $DEPLOYED; do capture_effects "$t"; done
	CHANGED=yes
	printf '%s\n' "$DEPLOYED" > "$WORK/deployed" && touch "$WORK/pending" || die "cannot record the pending installation"
	STALE="$stale"
}

save_icon() {
	local SAVED_OWNER="$1"
	[ "$1" != doctor-usb ] || SAVED_OWNER=doctor
	[ "$1" != doctor-crash ] || SAVED_OWNER=doctor
	save "$APPS/dkit-$1.desktop" "$ICONS/$1.svg"
}

activate_deploy() {
	local t
	[ ! -e "$DEST" ] || mv -T "$DEST" "$WORK/old" || die "cannot replace $DEST"
	mv -T "$WORK/new" "$DEST" || die "cannot write to $DEST"
	touch "$WORK/activated" || die "cannot record activated installation"
	ln -sfn "$DEST/dkit.sh" "$BIN/dkit" && ln -sfn "$DEST/dkit.sh" "$BIN/mon" || die "cannot write to $BIN"
	(umask 022; mkdir -p "$COMPLETIONS") && ln -sfn "$DEST/lib/completion.sh" "$COMPLETIONS/dkit" && ln -sfn "$DEST/lib/completion.sh" "$COMPLETIONS/mon" ||
		die "cannot write to $COMPLETIONS"
	for t in $DEPLOYED; do hook "$t" integrate || die "the system does not use the new files of $t"; done
	for t in $REQUESTED; do
		(app_load "$SRC" "$t" && icon "$t" "$NAME" "$COMMENT" "$COLOR" "$ICON" "$BIN/dkit $t") || die "cannot write the icon of $t"
	done
	if among doctor "$DEPLOYED"; then doctor_usb_icon || die "cannot write the USB ports icon"; fi
	if among doctor "$DEPLOYED"; then doctor_crash_icon || die "cannot write the Crash logs icon"; fi
	[ -z "$GONE_TOOLS" ] || effects retire "$WORK/effects" $GONE_TOOLS || die "the retired tools could not be restored"
}

deploy() { # direct file-only deployment, used by focused cutover checks
	prepare_deploy "$@"
	activate_deploy
	[ "${DEPLOY_DEFER:-no}" = yes ] || commit_deploy
}

commit_deploy() {
	effects commit "$WORK/effects" "$DEST" || die "cannot commit the installation ownership"
	CHANGED=""
	rm -rf "${WORK:?}"
	trap - EXIT HUP INT TERM
}

remove_deployment() { # the same recovery record covers removal, including icons and settings
	local t
	DEPLOYED="$1"
	WORK="$(mktemp -d "$DEST.XXXXXX")" || die "cannot create the removal recovery record"
	SAVED=() CHANGED=""
	trap undeploy EXIT
	trap 'exit 1' HUP INT TERM
	mkdir "$WORK/saved" || die "cannot save removal state"
	effects tree "$DEST" > "$WORK/tree-before" && echo absent > "$WORK/tree-new" || die "cannot identify the installed tree"
	effects begin "$WORK/effects" "$DEST" || die "cannot read the installation ownership"
	save "$BIN/dkit" "$BIN/mon" "$COMPLETIONS/dkit" "$COMPLETIONS/mon"
	for t in $DEPLOYED; do save_icon "$t"; done
	if among doctor "$DEPLOYED"; then save_icon doctor-usb; save_icon doctor-crash; fi
	for t in $DEPLOYED; do SRC="$DEST" capture_effects "$t"; done
	printf '%s\n' "$DEPLOYED" > "$WORK/deployed" && touch "$WORK/pending" || die "cannot record the pending removal"
	CHANGED=yes
	effects remove "$WORK/effects" || die "the installed resources could not be restored; the tools were kept"
	mv -T "$DEST" "$WORK/old" || die "the installed tree could not be retained"
	for t in $DEPLOYED; do SRC="$WORK/old" hook "$t" remove_runtime || die "the owned runtime of $t could not be stopped"; done
	CHANGED=""
	rm -rf "${WORK:?}" || die "removal completed, but its private recovery copy could not be removed: $WORK"
	trap - EXIT HUP INT TERM
}
