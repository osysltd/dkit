# Settings help must describe its effect without applying the setting.
cd "$(dirname "$0")/../.." || exit 1
FAILED=0
for tool in ssh ssh-autostart ssh-network power-saver; do
	output="$(
		. "tools/apps/phone/$tool.sh"
		systemctl() { echo 'UNEXPECTED systemctl'; return 97; }
		gsettings() { echo 'UNEXPECTED gsettings'; return 97; }
		mkdir() { echo 'UNEXPECTED mkdir'; return 97; }
		stop() { echo "$*"; exit 97; }
		run --help
	)"; status=$?
	if [ "$status" = 0 ] && [[ "$output" == *"Use: dkit $tool"* ]] && [[ "$output" != *UNEXPECTED* ]]; then
		echo "ok   $tool help describes the action without changing settings"
	else echo "FAILED $tool help: status=$status $output"; FAILED=1; fi
done
reports_order="$(. tools/apps/phone/reports.sh; echo "$ORDER")"
doctor_order="$(. tools/apps/phone/doctor.sh; echo "$ORDER")"
for tool in ssh ssh-autostart ssh-network power-saver; do
	order="$(. "tools/apps/phone/$tool.sh"; echo "$ORDER")"
	if [ "$reports_order" -lt "$doctor_order" ] && [ "$doctor_order" -lt "$order" ]; then
		echo "ok   Reports and Doctor precede $tool settings"
	else echo "FAILED settings order: $tool"; FAILED=1; fi
done
exit "$FAILED"
