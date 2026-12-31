"""The nfcd LocalHostApp interface used by its pinned ndef-share implementation."""
import signal
import time
from lib.cards import type4

DAEMON = 'org.sailfishos.nfc.daemon'
INTERFACE = 'org.sailfishos.nfc.LocalHostApp'
PATH = '/org/dkit/nfc/type4'
XML = '''<node><interface name="org.sailfishos.nfc.LocalHostApp">
<method name="GetInterfaceVersion"><arg type="i" direction="out"/></method>
<method name="Start"><arg type="o" direction="in"/></method>
<method name="Restart"><arg type="o" direction="in"/></method>
<method name="Stop"><arg type="o" direction="in"/></method>
<method name="ImplicitSelect"><arg type="o" direction="in"/></method>
<method name="Select"><arg type="o" direction="in"/></method>
<method name="Deselect"><arg type="o" direction="in"/></method>
<method name="Process"><arg type="o" direction="in"/>
<arg type="y" direction="in"/><arg type="y" direction="in"/>
<arg type="y" direction="in"/><arg type="y" direction="in"/>
<arg type="ay" direction="in"/><arg type="u" direction="in"/>
<arg type="ay" direction="out"/><arg type="y" direction="out"/>
<arg type="y" direction="out"/><arg type="u" direction="out"/></method>
<method name="ResponseStatus"><arg type="u" direction="in"/>
<arg type="b" direction="in"/></method></interface></node>'''

class Application:
    def __init__(self, connection, owner, tag, runtime=None, aid=None, label='dkit Type 4'):
        if runtime is None:
            from gi.repository import Gio, GLib
        else:
            Gio, GLib = runtime
        self.Gio, self.GLib = Gio, GLib
        self.connection, self.owner, self.tag = connection, owner, tag
        self.aid = type4.AID if aid is None else bytes(aid)
        self.label = label
        self.object_id = self.watch_id = self.timer_id = None
        self.signal_ids = []
        self.registered, self.loop, self.host, self.selected = False, None, None, False
        self.calls = self.sessions = self.selections = self.delivered = self.failed = self.sequence = 0
        self.pending, self.error = set(), None
        self.cancelled = False

    def call(self, method, signature, args):
        return self.connection.call_sync(self.owner, '/', 'org.sailfishos.nfc.Daemon', method,
                                         self.GLib.Variant(signature, args), None,
                                         self.Gio.DBusCallFlags.NO_AUTO_START, 3000, None)

    def start(self):
        info = self.Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0]
        self.object_id = self.connection.register_object(PATH, info, self.method, None, None)
        if not self.object_id:
            raise RuntimeError('cannot export the Type 4 application')
        self.registered = True # Cleanup also handles a lost registration reply.
        self.call('RegisterLocalHostApp', '(osayu)', (PATH, self.label, self.aid, 0))
        self.watch_id = self.connection.signal_subscribe('org.freedesktop.DBus', 'org.freedesktop.DBus',
            'NameOwnerChanged', '/org/freedesktop/DBus', DAEMON, self.Gio.DBusSignalFlags.NONE,
            self.owner_changed)

    def owner_changed(self, connection, sender, path, interface, signal, parameters, *_):
        name, old, new = parameters.unpack()
        if name == DAEMON and new != self.owner:
            self.stop('daemon_changed')

    def stop(self, error=None):
        self.error = self.error or error
        if self.loop is not None:
            self.loop.quit()

    def method(self, connection, sender, path, interface, method, parameters, invocation, *_):
        if sender != self.owner:
            invocation.return_dbus_error('org.dkit.NFC.AccessDenied', 'Only the registered NFC daemon may call this application')
            return
        try:
            args = parameters.unpack()
            if method == 'GetInterfaceVersion':
                invocation.return_value(self.GLib.Variant('(i)', (1,)))
                return
            if method in ('Start', 'Restart'):
                # nfcd keeps the selected application across same-host reactivation.
                self.selected = method == 'Restart' and self.host == args[0] and self.selected
                self.host = args[0]
                self.sessions += 1
                self.tag.reset()
            elif method == 'Select':
                if self.host != args[0]:
                    raise ValueError('unknown reader session')
                self.selected = True
                self.selections += 1
                self.tag.reset()
            elif method == 'ImplicitSelect':
                invocation.return_dbus_error('org.dkit.NFC.NotSupported', 'Select the NDEF application explicitly')
                return
            elif method in ('Stop', 'Deselect'):
                if self.host == args[0]:
                    self.selected = False
                    self.tag.reset()
                    if method == 'Stop':
                        self.host = None
            elif method == 'ResponseStatus':
                identifier, delivered = args
                if identifier in self.pending:
                    self.pending.remove(identifier)
                    if delivered:
                        self.delivered += 1
                    else:
                        self.failed += 1
            elif method == 'Process':
                host, cla, ins, p1, p2, data, le = args
                self.calls += 1
                if self.calls > 4096:
                    self.stop('request_limit')
                    response, status = b'', 0x6F00
                    identifier = 0
                else:
                    response, status = self.tag.process(cla, ins, p1, p2, data, le) if self.selected and host == self.host else (b'', 0x6985)
                    self.sequence += 1
                    identifier = self.sequence
                    self.pending.add(identifier)
                invocation.return_value(self.GLib.Variant('(ayyyu)', (response, status >> 8, status & 255, identifier)))
                return
            else:
                invocation.return_dbus_error('org.dkit.NFC.NotSupported', 'Unknown application method')
                return
            invocation.return_value(self.GLib.Variant('()', ()))
        except (ValueError, TypeError, IndexError):
            invocation.return_dbus_error('org.dkit.NFC.InvalidArguments', 'Invalid application arguments')
        except Exception:
            self.stop('callback_failed')
            invocation.return_dbus_error('org.dkit.NFC.Failed', 'Application callback failed')

    def run(self, seconds):
        if type(seconds) not in (int, float) or not 0 < seconds <= 1800:
            raise ValueError('emulation duration must be 1..1800 seconds')
        if self.timer_id is not None or self.signal_ids:
            raise RuntimeError('Type 4 runtime cleanup remains incomplete')
        self.loop = self.GLib.MainLoop()
        deadline = time.monotonic() + seconds
        def tick():
            if time.monotonic() >= deadline:
                self.timer_id = None
                self.stop()
                return False
            return True
        def cancel():
            self.cancelled = True
            self.stop()
            return True
        failure = None
        try:
            self.timer_id = self.GLib.timeout_add(100, tick)
            if hasattr(self.GLib, 'unix_signal_add'):
                for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                    self.signal_ids.append(self.GLib.unix_signal_add(0, number, cancel))
            if self.error is None and not self.cancelled:
                self.loop.run()
            if self.cancelled:
                raise KeyboardInterrupt
            if self.error:
                raise RuntimeError('Type 4 emulation stopped: ' + self.error)
        except BaseException as error:
            failure = error
        finally:
            cleanup_errors = self.remove_sources()
            self.loop = None
        if cleanup_errors:
            if failure is None:
                failure = RuntimeError('Type 4 runtime cleanup failed')
                failure.reader_cleanup_only = True
            failure.reader_cleanup = 'failed'
        if failure is not None:
            raise failure

    def remove_sources(self):
        """Retain failed owned handles so close() can retry their release."""
        errors = []
        if self.timer_id is not None:
            try:
                self.GLib.source_remove(self.timer_id)
            except Exception as error:
                errors.append(error)
            else:
                self.timer_id = None
        for identifier in self.signal_ids[:]:
            try:
                self.GLib.source_remove(identifier)
            except Exception as error:
                errors.append(error)
            else:
                self.signal_ids.remove(identifier)
        return errors

    def close(self):
        errors = self.remove_sources()
        self.stop()
        if self.watch_id is not None:
            try:
                self.connection.signal_unsubscribe(self.watch_id)
            except Exception as error:
                errors.append(error)
            self.watch_id = None
        if self.registered:
            try:
                self.call('UnregisterLocalHostApp', '(o)', (PATH,))
                self.registered = False
            except Exception as error:
                errors.append(error)
        if self.object_id is not None:
            try:
                self.connection.unregister_object(self.object_id)
            except Exception as error:
                errors.append(error)
            self.object_id = None
        if errors:
            raise RuntimeError('Type 4 application cleanup failed') from errors[0]
