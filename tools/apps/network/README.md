# Network tools

See the [tool catalog](../../README.md#network) for command names and privileges.
Use these tools on your own devices and networks or with the owner's permission.

## Terminal and graphical network tools

`dkit nmap` opens a menu and saves its result as a text file in `~/dkit-data`.
If the run fails, the terminal shows the path to any partial output.
The **Zenmap** icon opens a separate graphical window.

Nmap lists service inspection first, followed by the broader TCP assessment
and local host discovery:

| Choice | Operation | Result |
| --- | --- | --- |
| 1 | TCP service scan (`-sV`) | Open ports and service versions for one host |
| 2 | All TCP ports (`-A -p-`) | Ports, service versions, OS detection, default script output and traceroute |
| 3 or Enter | Local IPv4 discovery (`-sn`) | Responding hosts in the connected Wi-Fi subnet |

Bettercap presents LAN host discovery and Bluetooth LE advertisement discovery
before its interactive console. The discovery choices update a device table;
the console choice starts no discovery module automatically.

Use `dkit <tool> --help` (or `-h`) for Nmap, Zenmap, mitmproxy, Bettercap
and `bettercap-switch` to read each wrapper's scope and outputs without
starting scans, opening windows or changing the background service.
Menu rows stay short; the introduction and help explain scan modes and outputs.

## Background Bettercap

Use the **Bcap on/off** icon or `dkit bettercap-switch` to toggle dkit's
background service. The start message gives the log path under `~/dkit-data`.
The service keeps running after the terminal closes. To stop it, use the same
icon or command and wait for confirmation. `dkit bettercap` is the foreground
tool and has a separate terminal session.

If a start or stop does not finish successfully, check the service state
with `systemctl status dkit-bettercap.service` before using the toggle again.
The toggle can stop an invocation whose identity and unit configuration match
what it recorded when it started. If the service or unit changed or its
ownership is unknown, the tool reports the problem and leaves it for the
service owner to review.

## Local proxy diagnostics

For a test app on the phone, start `dkit mitmproxy` and choose
**Inspect HTTP(S) flows - phone**. This listens on `127.0.0.1:8080`;
the Wi-Fi client choice listens on the phone's Wi-Fi address at port 8080.
Record the app's original proxy settings, then use the address
and port printed by the tool. Install a test certificate only in a client
you control when the test requires HTTPS inspection.

Press **q** and confirm with **y** to finish. The tool prints the path to
the saved `.flows` file, or to partial output after a failed run. Restore
the client's previous proxy settings and remove any test certificate you
added. Treat the captured flows as private.
