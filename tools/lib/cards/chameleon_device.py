# The concrete ChameleonMini/Tiny serial device: one owned connection and its framed protocol.
# The standalone Chameleon tool and the Cards reader transport each hold a Device explicitly;
# neither loads the application by file path nor mutates another module's globals to talk to it.
import os
import re
import time

import serial
from serial.tools import list_ports

from lib.cards import chameleon_slots

SOH, EOT, ACK, NAK, ESC = b'\x01', b'\x04', b'\x06', b'\x15', b'\x1b'
BLOCK = 128


class Failed(Exception):
    pass


def crc_a(data):
    crc = 0x6363
    for x in data:
        x ^= crc & 255
        x ^= x << 4 & 255
        crc = crc >> 8 ^ x << 8 ^ x << 3 ^ x >> 4
    return bytes((crc & 255, crc >> 8 & 255))


class Device:
    # The duck-typed surface the Cards transport configures and reads: port, OUT, serial, list_ports,
    # ESC, Failed, command/send/receive/frame/select_card and slot_manager. The transport owns the
    # instance it builds, so setting port, OUT or a bounded command on it changes no application state.
    serial = serial
    list_ports = list_ports
    ESC = ESC
    Failed = Failed

    def __init__(self, out=None, port=None):
        self.OUT = out
        self.port = port
        self._slot_manager = None

    def slot_manager(self):
        folder = os.path.join(self.OUT, 'auto')
        if self._slot_manager is None or self._slot_manager.folder != folder:
            def identity():
                name = getattr(self.port, 'port', None)
                return next((p.serial_number for p in list_ports.comports()
                             if p.device == name and getattr(p, 'serial_number', None)), None)
            self._slot_manager = chameleon_slots.Slots(lambda t: self.command(t), lambda t, d: self.send(t, d),
                                                       lambda t: self.receive(t), folder, Failed, identity)
        return self._slot_manager

    def command(self, text):  # the answer without its status, or None if there is only a status
        port = self.port
        port.reset_input_buffer()
        port.write(text.encode('ascii', 'replace') + b'\r')
        status = port.readline().decode('ascii', 'replace').strip()
        code, _, message = status.partition(':')
        if not code.isdigit():
            raise Failed('no answer to ' + text)
        if code == '101':
            answer = port.readline().decode('ascii', 'replace').strip()
            if answer.endswith('--TRUNCATED OUTPUT--'):  # a part of a list is not the list
                raise Failed(text + ': the device cut off its answer')
            return answer
        if int(code) >= 200:
            raise Failed('%s: %s' % (text, message.lower()))
        return message if code in ('110', '120', '121') else None

    def receive(self, text):  # XMODEM from the device
        port = self.port
        self.command(text)
        data, number = b'', 1
        port.write(NAK)
        while True:
            start = port.read(1)
            if start == EOT:
                port.write(ACK)
                return data
            frame = port.read(BLOCK + 3)
            block = frame[2:-1]
            # no NAK for a damaged block: the firmware would go on with the next one
            if start != SOH or len(block) < BLOCK or frame[0] != number or frame[1] != 255 - number or frame[-1] != sum(block) & 255:
                port.write(ESC)
                raise Failed('the transfer stopped after %d bytes, try again' % len(data))
            data += block
            number = number + 1 & 255
            port.write(ACK)

    def send(self, text, data):  # XMODEM to the device
        port = self.port
        self.command(text)
        if port.read(1) != NAK:
            port.write(ESC)
            raise Failed('the device does not take the file')
        port.reset_input_buffer()
        for i in range(0, len(data), BLOCK):
            block, number = data[i:i + BLOCK].ljust(BLOCK, b'\0'), i // BLOCK + 1 & 255
            for _ in range(5):
                port.write(SOH + bytes((number, 255 - number)) + block + bytes((sum(block) & 255,)))
                if port.read(1) == ACK:
                    break
            else:
                port.write(ESC)
                raise Failed('the transfer stopped after %d bytes' % i)
        port.write(EOT)
        if port.read(1) != ACK:
            raise Failed('the device did not confirm the end of the file')

    def frame(self, data, crc=True):  # the answer of the card or None
        answer = self.command('SEND ' + (data + crc_a(data) if crc else data).hex().upper())
        if not answer or not re.fullmatch('(?:[0-9A-F]{2})+', answer):
            return None
        self.port.readline()  # number of bits
        if self.port.readline().strip() != b'PARITY OK':
            return None
        answer = bytes.fromhex(answer)
        if not crc:
            return answer
        return answer[:-2] if len(answer) > 2 and crc_a(answer[:-2]) == answer[-2:] else None

    def select_card(self):  # True if a card is selected
        self.command('FIELD=0')
        time.sleep(0.02)
        self.command('FIELD=1')
        time.sleep(0.02)
        # the first frame goes out before the card has power
        if not any(self.frame(b'\x52', False) for _ in range(3)):
            return False
        for level in (0x93, 0x95, 0x97):
            part = self.frame(bytes((level, 0x20)), False)
            if not part or len(part) != 5:
                return False
            sak = self.frame(bytes((level, 0x70)) + part)
            if not sak:
                return False
            if not sak[0] & 4:
                return True
        return False
