# The Tab key for the commands dkit and mon in bash. bash-completion reads this file at the first
# Tab, through the links that the installer puts into its folder. The short names are left out.

_dkit_dir="$(readlink -f "${BASH_SOURCE[0]}")"
_dkit_dir="${_dkit_dir%/lib/*}"

_dkit() {
	local IFS=$' \t\n' words file
	case "${COMP_WORDS[0]##*/}:$COMP_CWORD:${COMP_WORDS[1]}" in
	mon:1:*|dkit:2:mon) words="on off";;
	dkit:2:update) words="keys lists wordlists";;
	dkit:2:keys) words="flipper update";;
	dkit:2:doctor) words="info usb backup sd status crash cleanup bluetooth nfc";;
	dkit:3:doctor)
		case "${COMP_WORDS[2]}" in sd) words="--backup --restore";; status) words="--wait";; *) return;; esac;;
	dkit:1:*) # only the names, because reading every tool would take too long for a key
		words="mon update"
		for file in "$_dkit_dir"/apps/*/*.sh; do
			file="${file##*/}"
			words="$words ${file%.sh}"
		done;;
	*) return;; # the names of files
	esac
	compopt +o default
	mapfile -t COMPREPLY < <(compgen -W "$words" -- "${COMP_WORDS[COMP_CWORD]}")
}
complete -o default -F _dkit dkit mon
