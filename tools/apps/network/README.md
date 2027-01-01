# Network tools

See the [tool catalog](../../README.md#network) for command names and privileges.
Use these tools on your own devices and networks or with the owner's permission.

## Terminal and graphical network tools

`dkit nmap` opens a menu and saves its result as a text file in `~/dkit-data`.
If the run fails, the terminal shows the path to any partial output.
The **Zenmap** icon opens a separate graphical window.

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

For a test app on the phone, start `dkit mitmproxy` and choose the local
option. Record the app's original proxy settings, then use the address
and port printed by the tool. Install a test certificate only in a client
you control when the test requires HTTPS inspection.

Press **q** and confirm with **y** to finish. The tool prints the path to
the saved `.flows` file, or to partial output after a failed run. Restore
the client's previous proxy settings and remove any test certificate you
added. Treat the captured flows as private.
