"""Recordings that belong to a run. Two kinds, which are never mixed up:

  local_hci   what goes between this phone and its own adapter, for its own connections only
  radio       what the dongle hears between two other devices

Both can hold names, contents and keys. Nothing is taken out of them, and they are never exported."""
import os
import signal
import struct
import subprocess
import threading
import time

from lib import store
from lib.bluetooth import ble_record, lifecycle, privileged
from lib.bluetooth.problems import Problem, StorageFailed, Unavailable
from lib.bluetooth.radio import INTERFACE, dongle_there

SNIFFER = '/opt/whad/bin/wsniff'


class LocalRecorder:
    """Records beside a run, until stop(). The part with root rights only hands over the packets"""
    def __init__(self, run, adapter, limits, start=privileged.start_capture):
        self.run, self.limits, self.packets, self.size, self.error, self.stopping = run, limits, 0, 0, None, False
        self.process = start(adapter.name, limits['capture_seconds'], limits['capture_bytes'])
        self.file = self.thread = self.stop_error = None
        try:
            head = self.process.stdout.read(len(privileged.PCAP)) # sudo may ask for the password before this
            if head != privileged.PCAP:
                raise Unavailable('The recording did not start. It needs sudo.', 'capture_not_started')
            self.file, self.path = store.stream(os.path.join(run.folder, 'local-hci.pcap'))
            self.file.write(head)
            self.thread = threading.Thread(target=self.work, daemon=True)
            self.thread.start()
        except BaseException as error:
            primary = StorageFailed('The recording cannot be saved: %s' % error.strerror) if isinstance(error, OSError) else error
            try:
                self.abort()
            except Exception as cleanup:
                primary.bluetooth_cleanup_failure = 'local_capture'
                cause = error if primary is not error else cleanup
                raise primary from cause
            if primary is not error:
                raise primary from error
            raise
        run.close_with('local_capture', self.stop)

    def work(self):
        source = self.process.stdout
        try:
            while head := source.read(16):
                if len(head) != 16:
                    raise ValueError('incomplete PCAP record header')
                size, original = struct.unpack_from('<II', head, 8)
                if size > 65535 or original < size or len(privileged.PCAP) + self.size + 16 + size > self.limits['capture_bytes']:
                    raise ValueError('invalid PCAP record length')
                body = source.read(size)
                if len(body) != size:
                    raise ValueError('incomplete PCAP record body')
                self.file.write(head + body)
                self.packets += 1
                self.size += 16 + len(body)
        except (OSError, ValueError) as e:
            self.error = e

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def close_idle_file(self):
        """A reader that timed out may still be writing to the stream."""
        if self.file is not None and not self.running():
            self.file.close()

    def abort(self, timeout=10):
        """Release resources without finalizing an unsuccessful recording."""
        try:
            self.end(timeout)
        finally:
            self.close_idle_file()

    def end(self, timeout=10):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        if self.running():
            self.thread.join(timeout)
            if self.running():
                raise Problem('The recording worker does not end.', 'capture_not_ended')
        self.process.stdout.close()
        try:
            if self.process.wait(timeout):
                self.error = self.error or ValueError('capture helper failed')
        except subprocess.TimeoutExpired as e:
            raise Problem('The recording does not end.', 'capture_not_ended') from e

    @lifecycle.undisturbed()
    def stop(self):
        if self.stopping:
            if self.stop_error is None:
                return
            # Run.restore may find that the writer has since exited. Do not wait again.
            if not self.running():
                try:
                    self.abort(0)
                except Exception as failure:
                    raise self.stop_error from failure
            raise self.stop_error
        self.stopping = True
        early = not self.running()
        try:
            self.end()
        except BaseException as error:
            # Re-raise cancellation now, but give Run.restore an ordinary cleanup failure.
            self.stop_error = error if isinstance(error, Exception) else Problem(
                'Recording cleanup was interrupted.', 'capture_not_ended')
            try:
                self.close_idle_file()
            except Exception as failure:
                raise error from failure
            raise
        try:
            try:
                self.file.flush()
                os.fsync(self.file.fileno())
            finally:
                self.file.close()
        except OSError as e:
            self.error = self.error or e
        if self.error:
            self.run.limit('capture_incomplete')
            self.run.unsaved = True
        elif early:
            self.run.limit('capture_ended_before_the_run')
        self.run.artifact(self.path)
        self.run.value['events'].append({'event': 'local_hci', 'result': 'saved', 'packets': self.packets, 'size': self.size})
        self.run.say('Recorded: %d messages between this phone and its adapter' % self.packets)


def local(run, adapter, plan, wait=time.sleep):
    """capture local: only the recording. It can run beside another test in a second window"""
    recorder = LocalRecorder(run, adapter, plan['limits'])
    run.say('\nRecording what this phone and its adapter say to each other, up to %d seconds. Ctrl+C ends it.' % plan['limits']['capture_seconds'])
    try:
        while recorder.running():
            wait(0.5)
        ended = 'the limit is reached'
    except KeyboardInterrupt: # the normal end of a recording
        lifecycle.WANTED.clear()
        ended = None
    if ended:
        run.say('The recording has ended, ' + ended + '.')
        run.limit('capture_limit_reached')
    recorder.stop()
    if not recorder.packets:
        run.limit('nothing_was_recorded')


def radio(run, plan, sniffer=SNIFFER, there=dongle_there):
    """capture radio: waits for a new connection, follows it, and says how much of it was heard"""
    if not there():
        raise Unavailable('No dongle with the firmware ButteRFly was found.', 'no_dongle')
    limits, path = plan['limits'], os.path.join(run.folder, 'radio.pcap')
    os.umask(0o077)
    process = subprocess.Popen([sniffer, '-i', INTERFACE, '-o', path, 'ble', '-f'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    requested_stop = False

    def stop():
        nonlocal requested_stop
        if process.poll() is None:
            requested_stop = True
            process.send_signal(signal.SIGINT)
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(5)
    run.close_with('radio_capture', stop)
    run.say('\nWaiting for a new connection, up to %d seconds. Now connect the two devices. Ctrl+C ends it.' % limits['capture_seconds'])
    end = time.monotonic() + limits['capture_seconds']
    try:
        while process.poll() is None and time.monotonic() < end and size_of(path) < limits['capture_bytes']:
            time.sleep(0.5)
        if process.poll() is not None:
            run.limit('sniffer_ended_by_itself')
        elif time.monotonic() >= end or size_of(path) >= limits['capture_bytes']:
            run.limit('capture_limit_reached')
    except KeyboardInterrupt:
        lifecycle.WANTED.clear()
    stop()
    status = process.poll()
    failed = status != 0 and not (requested_stop and status in (-signal.SIGINT, 128 + signal.SIGINT))
    if not os.path.exists(path):
        run.limit('nothing_was_recorded')
    else:
        os.chmod(path, 0o600)
        run.artifact(path)
        judge(run, path, {p['address'].lower() for p in plan['peers']})
    if failed:
        raise Problem('The radio sniffer failed; any available recording was retained.', 'sniffer_failed')


def size_of(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def judge(run, path, wanted):
    """What the recording can say about the devices of the plan. What was missed makes the result weaker"""
    try:
        with open(path, 'rb') as f:
            count, talks = ble_record.evaluate(f.read())
    except (OSError, ValueError):
        run.limit('recording_not_readable')
        return
    good = [t for t in talks if t.client and (not wanted or wanted & {t.client, t.host})]
    run.value['events'].append({'event': 'radio', 'result': 'saved', 'packets': count, 'connections': len(talks), 'of_the_plan': len(good),
                                'followed': sum(bool(t.packets) for t in good)})
    if not good:
        run.limit('start_of_the_connection_missed' if talks else 'no_connection_heard')
    elif not any(t.packets for t in good):
        run.limit('connection_not_followed')
    run.say('Heard: %d packets, %d connections, %d of the devices in the plan' % (count, len(talks), len(good)))
    run.say('For its encryption: dkit ble-radio analyze ' + path)
