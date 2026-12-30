"""ISO-DEP framing over a reader's frame and select callbacks, with APDU evidence."""
from lib.cards import apdu

class Card:
    def __init__(self, frame, select, failure):
        self.frame, self.failure = frame, failure
        for _ in range(30):
            self.ats = frame(b'\xE0\x40') if select() else None
            if self.ats:
                break
        else:
            raise failure('the card does not answer to ISO 14443-4 commands')
        self.number = 0
        size = self.ats[1] & 15 if len(self.ats) > 1 else 2
        self.size = (16, 24, 32, 40, 48, 64)[min(size, 5)] - 3

    def block(self, data):
        answer = self.frame(data)
        for _ in range(4):
            while answer and answer[0] & 0xF7 == 0xF2:
                answer = self.frame(answer[:1] + bytes((answer[-1] & 0x3F,)))
            if answer:
                return answer
            answer = self.frame(bytes((0xB2 | self.number,)))
            if answer and answer[0] == 0xA2 | (self.number ^ 1):
                answer = self.frame(data)
        raise self.failure('the card was moved')

    def transfer(self, data):
        while len(data) > self.size:
            answer = self.block(bytes((0x12 | self.number,)) + data[:self.size])
            if answer[0] != 0xA2 | self.number:
                raise self.failure('the card does not take a long command')
            data = data[self.size:]
            self.number ^= 1
        answer, out = self.block(bytes((0x02 | self.number,)) + data), b''
        while True:
            if answer[0] & 0xEE != 0x02 or answer[0] & 1 != self.number:
                raise self.failure('the card answers out of order')
            out += answer[1:]
            self.number ^= 1
            if not answer[0] & 0x10:
                return out
            answer = self.block(bytes((0xA2 | self.number,)))

    def apdu(self, data):
        return apdu.exchange(data, lambda: self.transfer(data))

    def __call__(self, data):
        out = self.apdu(data)
        if len(out) == 2 and out[0] == 0x6C:
            out = self.apdu(data[:-1] + out[1:])
        while len(out) >= 2 and out[-2] == 0x61:
            out = out[:-2] + self.apdu(b'\x00\xC0\x00\x00' + out[-1:])
        return out
