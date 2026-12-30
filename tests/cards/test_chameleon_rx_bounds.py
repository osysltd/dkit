"""Compile actual Type A reader codec code with bounded buffers and fake registers."""
import os
import pathlib
import re
import subprocess
import tempfile
import unittest


def source():
    # A test-only preimage override reproduces the original canary violation.
    if os.environ.get('CHAMELEON_RX_PREIMAGE'):
        return pathlib.Path(os.environ['CHAMELEON_RX_PREIMAGE']).read_text()
    from test_write_mifare import images
    return images()['Codec/Reader14443-2A.c'].split('/* unavailable */', 1)[0]



HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define INLINE static inline
#define ISR_SHARED void
#define ISR(name) void name(void)
#define BITS_PER_BYTE 8
#define CODEC_BUFFER_SIZE 256
#define F_CPU 27120000
#define ISO14443A_BIT_RATE_CYCLES 128
#define CODEC_CARRIER_FREQ 13560000
#define LED_CODEC_TX 1
#define LED_CODEC_RX 2
#define LED_PULSE 1
#define LOG_INFO_CODEC_TX_DATA_W_PARITY 1
#define LOG_INFO_CODEC_RX_DATA_W_PARITY 2
struct {
    uint8_t before[16], data[CODEC_BUFFER_SIZE], after[16];
} guarded, scratch;
#define CodecBuffer guarded.data
#define CodecBuffer2 scratch.data
volatile uint16_t CodecCount16Register1;
volatile uint8_t Codec8Reg2, GPIOR6, GPIOR7, GPIOR8;
uint8_t *CodecPtrRegister2;
typedef struct {
    uint16_t PER, CCB, CCC, CTRLA, INTCTRLA, INTCTRLB, CNT, CTRLD,
             CCA, INTFLAGS, PERBUF, CNTL, AC1CTRL, STATUS, AC0CTRL,
             OUTTGL, CH0MUX, CH0CTRL, INTCTRL;
} Registers;
Registers CODEC_TIMER_SAMPLING, CODEC_TIMER_LOADMOD, CODEC_TIMER_TIMESTAMPS;
Registers ACA, PORTE, EVSYS, CODEC_DEMOD_IN_PORT;
void isr_Reader14443_2A_TCD0_CCC_vect(void);
void isr_Reader14443_2A_CODEC_TIMER_LOADMOD_CCA_VECT(void);
void isr_Reader14443_2A_CODEC_TIMER_TIMESTAMPS_CCA_VECT(void);
void (*isr_func_TCD0_CCC_vect)(void);
void (*isr_func_CODEC_TIMER_LOADMOD_CCA_VECT)(void);
void (*isr_func_CODEC_TIMER_TIMESTAMPS_CCA_VECT)(void);
static unsigned app_calls, logs, tx_logs;
static uint16_t delivered, next_tx;
static uint8_t received[CODEC_BUFFER_SIZE];
uint16_t Reader_FWT = 320;
static uint16_t tick;
#define SYSTICK_DIFF(start) ((uint16_t)(tick - (start)))
static uint16_t SystemGetSysTick(void) {return tick;}
static void CodecInitCommon(void) {}
static void CodecSetDemodPower(bool enabled) {(void)enabled;}
static void CodecReaderFieldStop(void) {}
static void CodecReaderFieldStart(void) {}
static bool CodecIsReaderToBeRestarted(void) {return false;}
static bool CodecIsReaderFieldReady(void) {return true;}
static void LEDHook(unsigned led, unsigned action) {(void)led; (void)action;}
static void _delay_loop_1(unsigned count) {(void)count;}
static void LogEntry(unsigned kind, const uint8_t *data, size_t count) {
    assert(count <= CODEC_BUFFER_SIZE);
    assert(data == CodecBuffer);
    ++logs;
    if (kind == LOG_INFO_CODEC_TX_DATA_W_PARITY) ++tx_logs;
}
static void *checked_memcpy(void *to, const void *from, size_t count) {
    assert(count <= CODEC_BUFFER_SIZE);
    return memcpy(to, from, count);
}
#define memcpy checked_memcpy
static uint16_t ApplicationProcess(uint8_t *data, uint16_t bits) {
    ++app_calls;
    delivered = bits;
    assert(bits <= CODEC_BUFFER_SIZE * 8);
    memcpy(received, data, (bits + 7) / 8);
    uint16_t result = next_tx;
    next_tx = 0;
    if (result) memset(data, 0, CODEC_BUFFER_SIZE);
    return result;
}
'''

FIXTURE = r'''
static void canaries(void) {
    for (unsigned i = 0; i < 16; ++i)
        assert(guarded.before[i] == 0xa5 && guarded.after[i] == 0xa5 &&
               scratch.before[i] == 0xa5 && scratch.after[i] == 0xa5);
}
static void reset(void) {
    memset(&guarded, 0xa5, sizeof(guarded));
    memset(&scratch, 0xa5, sizeof(scratch));
    memset(CodecBuffer, 0, CODEC_BUFFER_SIZE);
    Reader14443ACodecInit();
    Reader14443ACodecStart();
    CodecBufferPtr = CodecBuffer;
    SampleRegister = 0;
    Flags.Start = false;
    app_calls = logs = tx_logs = delivered = next_tx = tick = 0;
    State = STATE_IDLE;
    CODEC_TIMER_SAMPLING.INTCTRLB = 0;
}
static void finish_rx(void) {
    Reader14443A_EOC();
    CODEC_TIMER_LOADMOD.CNT = ISO14443A_PICC_TO_PCD_MIN_FDT;
    Reader14443ACodecTask();
}
static void insert_overflow(bool ones) {
    reset();
    for (unsigned i = 0; i < CODEC_BUFFER_SIZE * 8 + 8; ++i) {
        if (ones) Insert1(); else Insert0();
    }
    canaries();
    assert(BitCount == CODEC_BUFFER_SIZE * 8);
    finish_rx();
    canaries();
    assert(app_calls == 1 && delivered == 0 && logs == 0);
}
static void eoc_edges(void) {
    for (unsigned n = 2046; n <= 2049; ++n) {
        reset();
        BitCount = n;
        CodecBufferPtr = CodecBuffer + n / 8;
        SampleRegister = 0xff;
        Reader14443A_EOC();
        canaries();
        assert(BitCount == (n > 2048 ? 0 : n + (n & 1)));
        assert(Flags.RxDone && !Flags.RxPending);
    }
    for (unsigned n = 1; n < 16; ++n) {
        reset();
        for (unsigned i = 0; i < n; ++i) Insert1();
        Reader14443A_EOC();
        canaries();
        unsigned completed = n + (n & 1);
        assert(BitCount == completed);
        if (n & 1) assert(!(CodecBuffer[(completed - 1) / 8] & (1u << ((completed - 1) % 8))));
    }
}
static void copy_bound(void) {
    reset();
    BitCount = CODEC_BUFFER_SIZE * 8 + 1;
    Flags.RxDone = true;
    Reader14443ACodecTask();
    canaries();
    assert(app_calls == 1 && delivered == 0 && logs == 0);
}
static void normal_rx(void) {
    const unsigned sizes[] = {1, 26, 100};
    for (unsigned j = 0; j < sizeof(sizes) / sizeof(*sizes); ++j) {
        reset();
        Insert1(); Insert0(); // SOC, ignored by the actual decoder
        for (unsigned byte = 0; byte < sizes[j]; ++byte) {
            uint8_t value = (uint8_t)(byte * 37 + 0x53);
            for (unsigned bit = 0; bit < 8; ++bit) {
                if ((value >> bit) & 1) {Insert0(); Insert1();}
                else {Insert1(); Insert0();}
            }
        }
        Insert0(); Insert0(); // EOC
        finish_rx();
        canaries();
        assert(app_calls == 1 && delivered == sizes[j] * 8 && logs == 1);
        for (unsigned byte = 0; byte < sizes[j]; ++byte)
            assert(received[byte] == (uint8_t)(byte * 37 + 0x53));
    }
}
static void append(uint8_t *out, unsigned *n, bool bit) {
    if (bit) out[*n / 8] |= 1u << (*n % 8);
    ++*n;
}
static void normal_tx(void) {
    const unsigned sizes[] = {1, 7, 8, 9, 511, 1022, 1023};
    for (unsigned j = 0; j < sizeof(sizes) / sizeof(*sizes); ++j) {
        for (unsigned last = 0; last < 2; ++last) {
            if (sizes[j] == 1023 && !last) continue;
            reset();
            uint8_t expected[CODEC_BUFFER_SIZE] = {0};
            unsigned n = 0;
            append(expected, &n, true); append(expected, &n, false);
            bool previous = false;
            for (unsigned i = 0; i < sizes[j]; ++i) {
                bool bit = i + 1 == sizes[j] ? last : (i % 3 == 0);
                if (bit) CodecBuffer[i / 8] |= 1u << (i % 8);
                append(expected, &n, !bit && !previous);
                append(expected, &n, bit);
                previous = bit;
            }
            if (!previous) {append(expected, &n, true); append(expected, &n, false);}
            BitCount = sizes[j];
            BufferToSequence();
            canaries();
            assert(BitCount == n);
            if (memcmp(expected, CodecBuffer, (n + 7) / 8))
                fprintf(stderr, "Miller mismatch: %u input bits, last=%u\n", sizes[j], last);
            assert(!memcmp(expected, CodecBuffer, (n + 7) / 8));
        }
    }
}
static void reject_tx(void) {
    const unsigned sizes[] = {1023, 1024, 1025, 2049, 65535};
    for (unsigned j = 0; j < sizeof(sizes) / sizeof(*sizes); ++j) {
        reset(); // last bit zero: 1023 requires 2050 encoded bits
        uint8_t original[CODEC_BUFFER_SIZE];
        memcpy(original, CodecBuffer, sizeof(original));
        BitCount = sizes[j];
        BufferToSequence();
        canaries();
        assert(BitCount == 0 && !tx_logs);
        assert(!memcmp(original, CodecBuffer, sizeof(original)));
    }
}
static void task_reject_tx(void) {
    reset();
    Flags.Start = true;
    next_tx = 1024;
    Reader14443ACodecTask();
    canaries();
    assert(app_calls == 1 && BitCount == 0 && Flags.RxDone);
    assert(!CODEC_TIMER_SAMPLING.INTCTRLB && !tx_logs);
    Reader14443ACodecTask();
    assert(app_calls == 2 && delivered == 0 && !Flags.RxDone);
}
static void task_normal_tx(void) {
    reset();
    Flags.Start = true;
    next_tx = 8;
    Reader14443ACodecTask();
    canaries();
    assert(app_calls == 1 && BitCount == 20 && tx_logs == 1);
    assert(State == STATE_MILLER_SEND && CODEC_TIMER_SAMPLING.INTCTRLB);
}
static void overflow_reset(void) {
    reset();
    for (unsigned i = 0; i < 2056; ++i) Insert1();
    Reader14443ACodecReset();
    assert(BitCount == 0 && !Flags.RxDone && !Flags.Start && !Flags.RxPending);
    Reader14443ACodecStart();
    isr_Reader14443_2A_TCD0_CCC_vect();
    assert(BitCount == 1 && Flags.RxPending);
    for (unsigned i = 0; i < 9; ++i) Insert0();
    Reader14443A_EOC();
    canaries();
    assert(BitCount == 10); // a new frame is not tainted by previous overflow
}
static void scratch_lifetime(void) {
    reset();
    uint8_t original[CODEC_BUFFER_SIZE];memcpy(original,CodecBuffer2,sizeof(original));
    Reader14443ACodecTask();assert(!memcmp(original,CodecBuffer2,sizeof(original)));
    Reader14443ACodecReset();assert(!memcmp(original,CodecBuffer2,sizeof(original)));
    task_normal_tx();assert(!memcmp(original,CodecBuffer2,sizeof(original)));
    // Only completed raw RX claims the scratch. Next mode's init remains its owner.
    normal_rx();assert(memcmp(original,CodecBuffer2,sizeof(original)));
    canaries();
}
int main(int argc, char **argv) {
    assert(argc == 2);
    if (!strcmp(argv[1], "insert0")) insert_overflow(false);
    else if (!strcmp(argv[1], "insert1")) insert_overflow(true);
    else if (!strcmp(argv[1], "eoc")) eoc_edges();
    else if (!strcmp(argv[1], "copy")) copy_bound();
    else if (!strcmp(argv[1], "rx")) normal_rx();
    else if (!strcmp(argv[1], "tx")) normal_tx();
    else if (!strcmp(argv[1], "tx_reject")) reject_tx();
    else if (!strcmp(argv[1], "task_reject")) task_reject_tx();
    else if (!strcmp(argv[1], "task_tx")) task_normal_tx();
    else if (!strcmp(argv[1], "reset")) overflow_reset();
    else if (!strcmp(argv[1], "scratch")) scratch_lifetime();
    else assert(false);
    return 0;
}
'''


class Bounds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        folder = pathlib.Path(cls.temporary.name)
        actual = source()
        constants = sorted(set(re.findall(r'\b[A-Z][A-Z0-9_]*(?:_gc|_bm)\b', actual)))
        defines = ''.join('#define %s %d\n' % (name, 0 if name.endswith('_OFF_gc') else 1)
                          for name in constants)
        actual = re.sub(r'^#include .*\n', '', actual, flags=re.MULTILINE)
        (folder / 'fixture.c').write_text(HEADER + defines + actual + FIXTURE)
        cls.executable = folder / 'check'
        subprocess.run(['gcc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                        str(folder / 'fixture.c'), '-o', str(cls.executable)], check=True)

    def test_actual_codec_bounds_and_frame_outcomes(self):
        for case in ('insert0', 'insert1', 'eoc', 'copy', 'rx', 'tx', 'tx_reject', 'task_reject', 'task_tx', 'reset', 'scratch'):
            with self.subTest(case=case):
                result = subprocess.run([str(self.executable), case], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, case + ': ' + result.stderr)


if __name__ == '__main__':
    unittest.main()
