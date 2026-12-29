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
        try:
            head = self.process.stdout.read(len(privileged.PCAP)) # sudo may ask for the password before this
            if head != privileged.PCAP:
                raise Unavailable('The recording did not start. It needs sudo.', 'capture_not_started')
            self.file, self.path = store.stream(os.path.join(run.folder, 'local-hci.pcap'))
            self.file.write(head)
        except OSError as e:
            self.end()
            raise StorageFailed('The recording cannot be saved: %s' % e.strerror) from e
        except BaseException:
            self.end()
            raise
        self.thread = threading.Thread(target=self.work, daemon=True)
        self.thread.start()
        run.close_with('local_capture', self.stop)

    def work(self):
        source = self.process.stdout
        try:
            while len(head := source.read(16)) == 16:
                body = source.read(struct.unpack_from('<I', head, 8)[0])
                self.file.write(head + body)
                self.packets += 1
                self.size += 16 + len(body)
        except (OSError, ValueError) as e:
            self.error = e

    def running(self):
        return self.thread.is_alive()

    def end(self):
        for pipe in (self.process.stdin, self.process.stdout):
            try:
                pipe.close()
            except OSError:
                pass
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired as e:
            raise Problem('The recording does not end.', 'capture_not_ended') from e

    def stop(self):
        if self.stopping:
            return
        self.stopping = True
        early = not self.running()
        try:
            self.process.stdin.close() # this ends it, and the rest still comes
        except OSError:
            pass
        self.thread.join(10)
        self.end()
        try:
            self.file.flush()
            os.fsync(self.file.fileno())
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

    def stop():
        if process.poll() is None:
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
    if not os.path.exists(path):
        run.limit('nothing_was_recorded')
        return
    os.chmod(path, 0o600)
    run.artifact(path)
    judge(run, path, {p['address'].lower() for p in plan['peers']})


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
    run.say('For its encryption: dkit nrf52840 analyze ' + path)
