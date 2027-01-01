# Finds the tools: apps/<category>/<name>.sh. Used by the installer, the command dkit and
# Doctor, each with the folder it means: the repository, a prepared copy or /usr/local/lib/dkit.
# Reading this file does nothing.
#
#   app_list ROOT_DIR          the names of all tools, in the order of their icons. It checks
#                              the whole folder first and prints nothing if something is wrong
#   app_path ROOT_DIR NAME     the file of a tool
#   app_dir ROOT_DIR NAME      the folder with its files
#   app_exists ROOT_DIR NAME   only the status
#   app_load ROOT_DIR NAME     reads the file into the calling shell and sets APP_DIR. For one
#                              field or function of another tool, call it in a subshell
#
# ROOT_DIR is absolute and is the folder above apps and lib. The variable ROOT is something else:
# whether a tool needs sudo. Status: 0 found, 1 not there, 2 the name or the folder is wrong,
# then the reason is on stderr. No tool is started here, and run, setup and remove are only defined.

APP_CATEGORIES="wifi network bluetooth cards phone"

app_error() { echo "dkit: $*" >&2; }

app_root() { # folder: 0 if it can be searched, 1 if it does not exist
	case "$1" in /*) ;; *) app_error "'$1' is not an absolute path"; return 2;; esac
	[ -e "$1" ] || [ -L "$1" ] || return 1
	[ -d "$1" ] || { app_error "$1 is not a folder"; return 2; }
	[ ! -L "$1/apps" ] || { app_error "$1/apps is a link"; return 2; }
}

app_category() { [[ "$1" != *[!a-z]* && " $APP_CATEGORIES " == *" ${1:-none} "* ]]; }

app_name() ( # name
	LC_ALL=C
	[[ "$1" =~ ^[a-z0-9][a-z0-9-]*$ ]] || exit 1
	case "$1" in mon|lists|update|pm|ch|sc|km|bcap|bcap-sw) exit 1;; esac # commands and aliases of dkit.sh
)

app_path() ( # in a subshell, so that the options of the caller stay as they are
	set +f; shopt -u failglob nullglob nocaseglob dotglob
	app_root "${1:-}" || exit
	app_name "${2:-}" || { app_error "'${2:-}' cannot be the name of a tool"; exit 2; }
	found=""
	for f in "$1/apps/$2.sh" "$1"/apps/*/"$2.sh"; do
		[ -e "$f" ] || [ -L "$f" ] || continue
		c="${f#"$1/apps/"}"; c="${c%"$2.sh"}"; c="${c%/}"
		app_category "$c" || { app_error "$f is not in a category: $APP_CATEGORIES"; exit 2; }
		if [ -L "$f" ] || [ -L "${f%/*}" ] || [ ! -f "$f" ]; then app_error "$f is a link or no file"; exit 2; fi
		[ -z "$found" ] || { app_error "the tool $2 is there twice: $found and $f"; exit 2; }
		found="$f"
	done
	[ -n "$found" ] || exit 1
	printf '%s\n' "$found"
)

app_dir() {
	local path
	path="$(app_path "$@")" || return
	printf '%s\n' "${path%/*}"
}

app_exists() { app_path "$@" > /dev/null; }

app_load() {
	local app_file
	app_file="$(app_path "$@")" || return
	unset -v NAME COMMENT COLOR ICON ORDER PACKAGES ROOT MANAGED EXTERNAL SETTINGS SERVICES
	unset -f run setup integrate reload remove remove_runtime app_help
	APP_DIR="${app_file%/*}"
	. "$app_file"
	app_check "$2"
}

app_check() { # name: are the fields complete that app_load has read?
	local field bad=""
	for field in NAME COMMENT COLOR ICON; do
		case "${!field:-}" in ''|*$'\n'*) bad="$bad $field";; esac
	done
	case "${ORDER:-}" in ''|*[!0-9]*|??????????*) bad="$bad ORDER";; esac
	[ -n "${PACKAGES+set}" ] || bad="$bad PACKAGES"
	case "${ROOT:-}" in yes|no|never) ;; *) bad="$bad ROOT";; esac
	[ "$(type -t run)" = function ] || bad="$bad run()"
	[ -z "$bad" ] || { app_error "$1: missing or wrong:$bad"; return 2; }
}

app_list() (
	set +f; shopt -u failglob nullglob nocaseglob dotglob; IFS=$' \t\n'
	app_root "${1:-}" || exit
	[ -e "$1/apps" ] || exit 0
	[ -d "$1/apps" ] || { app_error "$1/apps is not a folder"; exit 2; }
	# hidden files and the cache of Python are nobody's tool, everything else has to fit
	list="$(cd "$1/apps" && find . -mindepth 1 \( -name '.*' -o -name __pycache__ \) -prune -o \
		\( -type l -o -name '*.sh' -o -type d -path './*' \) -printf '%y %P\n')" || { app_error "$1/apps cannot be read"; exit 2; }
	names=() wrong=""
	while IFS=' ' read -r kind path; do
		[ -n "$kind" ] || continue
		category="${path%%/*}"; name="${path#*/}"; name="${name%.sh}"
		case "$kind:$path" in
		l:*) app_error "$1/apps/$path is a link"; wrong=yes; continue;;
		d:*/*.sh) app_error "$1/apps/$path is no file"; wrong=yes; continue;;
		d:*/*) continue;; # without a tool in it, or that one is reported
		esac
		app_category "$category" || { app_error "$1/apps/$path is not in a category: $APP_CATEGORIES"; wrong=yes; continue; }
		[ "$kind" != d ] || continue
		case "$path" in */*/*) app_error "$1/apps/$path is too deep"; wrong=yes; continue;; esac
		app_name "$name" || { app_error "$1/apps/$path: '$name' cannot be the name of a tool"; wrong=yes; continue; }
		names+=("$name")
	done <<< "$list"
	[ -z "$wrong" ] || exit 2
	order=() # the numbers are the places, so it is sorted by itself
	for name in "${names[@]}"; do
		n="$(app_load "$1" "$name" > /dev/null < /dev/null && printf '%s' "$ORDER")" && [ -n "$n" ] ||
			{ app_error "the tool $name cannot be used"; wrong=yes; continue; }
		n=$((10#$n))
		[ -z "${order[n]:-}" ] || { app_error "${order[n]} and $name have the same ORDER $n"; wrong=yes; continue; }
		order[n]="$name"
	done
	[ -z "$wrong" ] || exit 2
	[ "${#order[@]}" = 0 ] || printf '%s\n' "${order[@]}"
)
