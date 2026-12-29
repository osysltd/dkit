# Used by tools/install.sh: builds the folder for the phone in private, checks it, and only then
# puts it in the place of the one that is there. If anything fails or is interrupted until the
# end of deploy(), the former folder and every file that points into it come back.
#
# SRC is the folder tools of the repository, DEST the one on the phone, BIN the folder of the
# commands. A tool that has files outside of DEST with a path into it lists them in MANAGED and
# writes them in integrate(), with the path $APP_DEST. reload() makes the system read them again.

WORK=""    # new, old and saved: everything of one installation, next to DEST
SAVED=()   # the files outside of DEST, their copies are saved/<number>
CHANGED="" # yes: there is something to put back

hook() { # tool, function: runs this function of the tool in the repository if it has one
	(
		app_load "$SRC" "$1" || exit 1
		APP_DEST="$DEST/${APP_DIR#"$SRC/"}"
		[ "$(type -t "$2")" != function ] || "$2"
	)
}

among() { case " $(echo $2) " in *" $1 "*) ;; *) return 1;; esac; } # word, list of words

check_place() { # before anything is changed: is all this ours?
	local n old
	for n in dkit mon; do
		[ -e "$BIN/$n" ] || [ -L "$BIN/$n" ] || continue
		[ "$(readlink "$BIN/$n")" = "$DEST/dkit.sh" ] || die "$BIN/$n belongs to something else, nothing was changed"
	done
	[ ! -L "$DEST" ] && { [ ! -e "$DEST" ] || [ -d "$DEST" ]; } || die "$DEST is not a folder, nothing was changed"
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
		f:dkit.sh|f:devices/*.sh|f:lib/*.sh|f:lib/*.py) files+=("$path");;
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

undeploy() { # at every end of deploy() before it is complete
	local code=$? t failed=0
	trap - EXIT
	trap '' HUP INT TERM
	[ "$code" != 0 ] || code=1
	if [ -n "$CHANGED" ]; then
		if [ ! -e "$WORK/new" ] && [ -e "$DEST" ]; then mv -T "$DEST" "$WORK/failed" || failed=1; fi
		if [ -e "$WORK/old" ]; then mv -T "$WORK/old" "$DEST" || { echo "ERROR: the former version is in $WORK/old and not in $DEST" >&2; failed=1; }; fi
		put_back || failed=1
		for t in $DEPLOYED; do hook "$t" reload || { echo "ERROR: the system did not read the files of $t again" >&2; failed=1; }; done
		if [ $failed != 0 ]; then
			echo "ERROR: not everything is as before, look above. The copies are in $WORK" >&2
			exit "$code"
		fi
		say "The commands and icons are as before"
	fi
	rm -rf "${WORK:?}"
	exit "$code"
}

deploy() { # requested tools, tools that stay, tools that are gone from the repository
	local requested="$1" gone="$3" t f stale=""
	DEPLOYED="$1 $2"
	mkdir -p "${DEST%/*}" "$BIN" && WORK="$(mktemp -d "$DEST.XXXXXX")" || die "cannot write to ${DEST%/*}"
	SAVED=() CHANGED=""
	trap undeploy EXIT
	trap 'exit 1' HUP INT TERM
	mkdir "$WORK/saved" || die "cannot write to $WORK"
	stage "$WORK/new" $DEPLOYED
	for t in $(icon_names); do among "$t" "$DEPLOYED" || stale="$stale $t"; done
	save "$BIN/dkit" "$BIN/mon"
	for t in $DEPLOYED $stale; do save "$APPS/dkit-$t.desktop" "$ICONS/$t.svg"; done
	for t in $DEPLOYED; do
		f="$(app_load "$SRC" "$t" && echo "$MANAGED")" || die "$t cannot be read"
		save $f
	done

	CHANGED=yes
	[ ! -e "$DEST" ] || mv -T "$DEST" "$WORK/old" || die "cannot replace $DEST"
	mv -T "$WORK/new" "$DEST" || die "cannot write to $DEST"
	ln -sfn "$DEST/dkit.sh" "$BIN/dkit" && ln -sfn "$DEST/dkit.sh" "$BIN/mon" || die "cannot write to $BIN"
	for t in $DEPLOYED; do hook "$t" integrate || die "the system does not use the new files of $t"; done
	for t in $requested; do
		(app_load "$SRC" "$t" && icon "$t" "$NAME" "$COMMENT" "$COLOR" "$ICON" "$BIN/dkit $t") || die "cannot write the icon of $t"
	done
	for t in $stale; do remove_icon "$t"; done
	CHANGED=""

	STALE="$stale" # for the folder Tools
	for t in $gone; do
		(app_load "$WORK/old" "$t" && { [ "$(type -t remove)" != function ] || remove; }) || say "$t was not set back"
	done
	rm -rf "${WORK:?}"
	trap - EXIT HUP INT TERM
}
