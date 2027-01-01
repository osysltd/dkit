"""The ISO 15693 and PicoPass code of the firmware on simulated timers, one library for each device.

The C sources come from the patches. This file adds what they expect from the controller: timers with
compare interrupts, the event of a pause, the comparator that sees the pulses of a card, FRAM and flash.
Time runs in cycles of the controller, two of them are one period of the 13.56 MHz field."""
import ctypes
import itertools
import pathlib
import re
import subprocess

from test_write_mifare import images, strip_includes

SOURCES = ('Codec/ISO15693.c', 'Codec/Reader15693.c', 'Application/ISO15693Tag.c', 'Application/PicoPass.c',
           'Application/Clone15693.c', 'Application/StandaloneClone.c')
HEADERS = ('Codec/ISO15693.h', 'Codec/Reader15693.h', 'Application/ISO15693Tag.h', 'Application/PicoPass.h',
           'Application/Clone15693.h', 'Application/StandaloneClone.h')

MOCK = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define INLINE static inline
#define ISR_SHARED void
#define PSTR(s) (s)
#define snprintf_P snprintf
#define strcpy_P strcpy
#define parity_even_bit(x) ((uint8_t)__builtin_parity((uint8_t)(x)))
#define BITS_PER_BYTE 8

/* Bits of the registers that the code uses, each with a value of its own */
#define TC_CLKSEL_OFF_gc 0
#define TC_CLKSEL_DIV1_gc 1
#define TC_CLKSEL_DIV2_gc 2
#define TC_CLKSEL_EVCH0_gc 8
#define TC_CLKSEL_EVCH6_gc 14
#define TC_EVACT_OFF_gc 0
#define TC_EVACT_RESTART_gc 0x80
#define TC_EVSEL_CH0_gc 8
#define TC_CCAINTLVL_HI_gc 3
#define TC_CCBINTLVL_HI_gc 12
#define TC_CCBINTLVL_OFF_gc 0
#define TC_CCCINTLVL_HI_gc 48
#define TC_CCCINTLVL_OFF_gc 0
#define TC0_CCAIF_bm 16
#define TC0_CCBIF_bm 32
#define TC0_CCCIF_bm 64
#define PORT_INT0IF_bm 1
#define CODEC_DEMOD_IN_MASK0 2
#define CODEC_DEMOD_IN_MASK 6
#define CODEC_READER_MASK 3
#define CODEC_DEMOD_IN_EVMUX0 1
#define EVSYS_CHMUX_ACA_CH1_gc 2
#define EVSYS_DIGFILT_1SAMPLE_gc 1
#define AC_ENABLE_bm 1
#define AC_HSMODE_bm 8
#define AC_HYSMODE_NO_gc 0
#define AC_HYSMODE_LARGE_gc 4
#define AC_INTMODE_FALLING_gc 128
#define CODEC_AC_DEMOD_SETTINGS 8
#define ADC_PRESCALER_DIV4_gc 0
#define ADC_PRESCALER_DIV32_gc 3
#define ADC_FREERUN_bm 8
#define ADC_RESOLUTION_12BIT_gc 0
#define ADC_SWEEP_012_gc 128
#define ADC_SWEEP_01_gc 64
#define ADC_CH_MUXPOS_PIN2_gc 16
#define ADC_CH_MUXPOS_PIN7_gc 56
#define ADC_CH_INPUTMODE_SINGLEENDED_gc 1
#define DAC_REFSEL_INT1V_gc 0
#define ANTENNA_LEVEL_OFFSET 190
#define CODEC_MAXIMUM_THRESHOLD 0xFFF

typedef struct {
    uint8_t CTRLA, CTRLB, CTRLC, CTRLD, INTCTRLA, INTCTRLB, INTFLAGS;
    uint16_t PER, CCA, CCB, CCC;
    uint32_t PERBUF; /* above 0xFFFF: nothing waits there */
    union {uint16_t CNT; struct {uint8_t CNTL, CNTH;};};
    uint8_t flags; /* of the simulation: what the code clears through INTFLAGS */
} Timer;
extern Timer TCD0, TCE0;
#define CODEC_TIMER_SAMPLING TCD0
#define CODEC_TIMER_LOADMOD TCE0
#define CODEC_TIMER_CARRIER_CLKSEL TC_CLKSEL_EVCH6_gc
#define CODEC_TIMER_MODSTART_EVSEL TC_EVSEL_CH0_gc
extern struct {uint8_t OUTOVEN;} AWEXC;
extern struct {uint8_t INT0MASK, INTFLAGS, INTCTRL, IN;} PORTB;
#define CODEC_DEMOD_IN_PORT PORTB
extern struct {uint8_t AC0CTRL, AC1CTRL;} ACA;
extern struct {uint8_t CH0MUX, CH0CTRL;} EVSYS;
typedef struct {uint8_t CTRL, MUXCTRL;} Channel;
extern struct {uint8_t PRESCALER, CTRLB, EVCTRL; uint16_t CH1RES, CH2RES; Channel CH1, CH2;} ADCA;
extern struct {uint16_t CH0DATA; uint8_t CTRLC;} DACB;
extern void (*volatile isr_func_TCD0_CCC_vect)(void);
extern void (*volatile isr_func_CODEC_DEMOD_IN_INT0_VECT)(void);
extern void (*volatile isr_func_CODEC_TIMER_LOADMOD_CCA_VECT)(void);
extern void (*volatile isr_func_CODEC_TIMER_LOADMOD_CCB_VECT)(void);
extern uint8_t Codec8Reg0, Codec8Reg1, Codec8Reg2, Codec8Reg3;
extern uint16_t CodecCount16Register1, CodecCount16Register2;
extern uint8_t *CodecPtrRegister1;
#define CODEC_BUFFER_SIZE 256
extern uint8_t CodecBuffer[CODEC_BUFFER_SIZE], CodecBuffer2[CODEC_BUFFER_SIZE];
enum {CODEC_SUBCARRIERMOD_OFF, CODEC_SUBCARRIERMOD_OOK};
void CodecInitCommon(void);
void CodecDeInit(void);
void CodecSetDemodPower(bool);
void CodecSetLoadmodState(bool);
void CodecSetSubcarrier(uint8_t mode, uint16_t divider);
void CodecChangeDivider(uint16_t divider);
void CodecStartSubcarrier(void);
void CodecReaderFieldStart(void);
void CodecReaderFieldStop(void);
bool CodecIsReaderToBeRestarted(void);
bool CodecIsReaderFieldReady(void);
void Reader14443ACodecTimer(void);
void simulate(void);
uint16_t SystemGetSysTick(void);
#define _delay_us(us) for (unsigned i = 0; i < (us) * 27u / 64; i++) simulate()
#define SYSTICK_DIFF(since) ((uint16_t)(SystemGetSysTick() - (since)))
enum {LED_CODEC_RX, LED_CODEC_TX, LED_PULSE};
#define LEDHook(a, b) ((void)0)
enum {LOG_INFO_GENERIC = 0x10, LOG_INFO_CODEC_RX_DATA = 0x40, LOG_INFO_CODEC_TX_DATA = 0x41,
      LOG_INFO_CODEC_SNI_READER_DATA = 0x44, LOG_INFO_CODEC_SNI_CARD_DATA = 0x46};
void LogEntry(uint8_t code, const void *data, uint8_t size);

/* ISO 15693-3 */
#define ISO15693_CMD_INVENTORY 0x01
#define ISO15693_CMD_STAY_QUIET 0x02
#define ISO15693_CMD_READ_SINGLE 0x20
#define ISO15693_CMD_WRITE_SINGLE 0x21
#define ISO15693_CMD_LOCK_BLOCK 0x22
#define ISO15693_CMD_READ_MULTIPLE 0x23
#define ISO15693_CMD_SELECT 0x25
#define ISO15693_CMD_RESET_TO_READY 0x26
#define ISO15693_CMD_WRITE_AFI 0x27
#define ISO15693_CMD_LOCK_AFI 0x28
#define ISO15693_CMD_WRITE_DSFID 0x29
#define ISO15693_CMD_LOCK_DSFID 0x2A
#define ISO15693_CMD_GET_SYS_INFO 0x2B
#define ISO15693_CMD_GET_BLOCK_SEC 0x2C
#define ISO15693_REQ_FLAG_DATARATE 0x02
#define ISO15693_REQ_FLAG_INVENTORY 0x04
#define ISO15693_REQ_FLAG_SELECT 0x10
#define ISO15693_REQ_FLAG_ADDRESS 0x20
#define ISO15693_REQ_FLAG_AFI 0x10
#define ISO15693_REQ_FLAG_NB_SLOTS 0x20
#define ISO15693_REQ_FLAG_OPTION 0x40
#define ISO15693_RES_FLAG_NO_ERROR 0
#define ISO15693_RES_FLAG_ERROR 1
#define ISO15693_RES_ERR_NOT_SUPP 0x01
#define ISO15693_RES_ERR_NOT_REC 0x02
#define ISO15693_RES_ERR_GENERIC 0x0F
#define ISO15693_RES_ERR_BLK_NOT_AVL 0x10
#define ISO15693_RES_ERR_BLK_ALRD_LKD 0x11
#define ISO15693_RES_ERR_BLK_CHG_LKD 0x12
#define ISO15693_RES_ERR_BLK_NOT_PRGR 0x13
#define ISO15693_MASK_USER_LOCK 1
#define ISO15693_MIN_FRAME_SIZE 4
#define ISO15693_CRC16_SIZE 2
#define ISO15693_CRC16_PRESET 0xFFFF
#define ISO15693_CRC16_POLYNORMAL 0x8408
#define ISO15693_GENERIC_UID_SIZE 8
#define ISO15693_ADDR_FLAGS 0
#define ISO15693_RES_ADDR_PARAM 1
uint16_t ISO15693CRC(const void *, uint16_t, uint16_t);
void ISO15693AppendCRC(uint8_t *, uint16_t);
bool ISO15693CheckCRC(void *, uint16_t);
INLINE void ISO15693CopyUid(uint8_t *to, const uint8_t *from) {for (int i = 0; i < 8; i++) to[i] = from[7 - i];}

#define MEMORY_SIZE_PER_SETTING 8192
#define SETTINGS_COUNT 5
#define SETTINGS_FIRST 1
#define MEMORY_FIRST_SETTING 1
typedef uint8_t ConfigurationUidType[16];
typedef enum {CONFIG_NONE, CONFIG_ISO14443A_READER, CONFIG_MF_ULTRALIGHT, CONFIG_MF_CLASSIC_1K,
              CONFIG_MF_CLASSIC_1K_7B, CONFIG_ISO15693, CONFIG_ICLASS} ConfigurationEnum;
typedef struct {ConfigurationEnum Configuration;} Entry;
extern struct {uint8_t ActiveSettingIdx; Entry *ActiveSettingPtr, Settings[SETTINGS_COUNT];} GlobalSettings;
extern struct {bool ReadOnly;} ActiveConfiguration;
#define SETTING_UPDATE(x) ((void)(x))
void ConfigurationSetByIdForClone(ConfigurationEnum);
void ApplicationReset(void);
void ApplicationSetUid(uint8_t *);
uint16_t ApplicationProcess(uint8_t *, uint16_t);
void MemoryReadBlock(void *, uint16_t, uint16_t);
void MemoryWriteBlock(const void *, uint16_t, uint16_t);
void MemoryFill(uint16_t, uint8_t);
void MemoryRecall(void);
bool MemoryUploadBlock(void *, uint32_t, uint16_t);
bool MemoryStoreChecked(void);
bool MemorySettingIsErased(uint8_t);
bool MemorySettingMatches(uint8_t,uint16_t);
#define LED_FEEDBACK_GREEN_FIRST 1
extern uint8_t LEDFeedbackTicks;
void LEDFeedback(bool,uint8_t);
void LEDFeedbackSequence(uint8_t,uint8_t,uint8_t);
bool CommandLineIsBusy(void);
void CommandLinePendingTaskBreak(void);
void CommandLinePendingTaskCancel(void);
void CommandExecute(const char *);
void ButtonSuppressUntilRelease(void);
bool ButtonIsPressed(void);
bool SettingsSetActiveById(uint8_t);
'''

DEVICE = r'''
#include "mock.h"
#include "Codec/ISO15693.h"
#include "Codec/Reader15693.h"
#include "Application/ISO15693Tag.h"
#include "Application/PicoPass.h"
#include "Application/Clone15693.h"
#include "Application/StandaloneClone.h"
#define API __attribute__((visibility("default")))
uint8_t LEDFeedbackTicks;
void LEDFeedback(bool green,uint8_t count){(void)green;(void)count;}
void LEDFeedbackSequence(uint8_t r,uint8_t g,uint8_t flags){(void)r;(void)g;(void)flags;}
bool CommandLineIsBusy(void){return false;}
void CommandLinePendingTaskBreak(void){}
void CommandLinePendingTaskCancel(void){}
void CommandExecute(const char *command){assert(!strcmp(command,"CLONE"));StandaloneCloneBegin();}
void ButtonSuppressUntilRelease(void){}
bool ButtonIsPressed(void){return false;}
bool SettingsSetActiveById(uint8_t slot){(void)slot;return true;}
Timer TCD0, TCE0;
__typeof__(AWEXC) AWEXC; __typeof__(PORTB) PORTB; __typeof__(ACA) ACA; __typeof__(EVSYS) EVSYS;
__typeof__(ADCA) ADCA = {.CH1RES = 1290, .CH2RES = 1190}; __typeof__(DACB) DACB;
void (*volatile isr_func_TCD0_CCC_vect)(void);
void (*volatile isr_func_CODEC_DEMOD_IN_INT0_VECT)(void);
void (*volatile isr_func_CODEC_TIMER_LOADMOD_CCA_VECT)(void);
void (*volatile isr_func_CODEC_TIMER_LOADMOD_CCB_VECT)(void);
uint8_t Codec8Reg0, Codec8Reg1, Codec8Reg2, Codec8Reg3, *CodecPtrRegister1;
uint16_t CodecCount16Register1, CodecCount16Register2;
uint8_t CodecBuffer[CODEC_BUFFER_SIZE], CodecBuffer2[CODEC_BUFFER_SIZE];
__typeof__(GlobalSettings) GlobalSettings; __typeof__(ActiveConfiguration) ActiveConfiguration;

static uint64_t now;
static unsigned latency = 40, wait_c, wait_a, wait_b, subcarrier, subcarrier_mode, phase;
static bool loadmod, was_field;
static uint8_t fram[32768], flash[4][8192];
static uint8_t journal[65536];
static unsigned journal_size;
static unsigned timer_returned;
static int reply_command = -1, reply_block, reply_size;
static uint8_t reply_data[256];
static void (*world)(void);
static enum {OFF, READER, ISO15693, ICLASS, SNIFFER} role;

void CodecInitCommon(void) {}
void CodecDeInit(void) {}
void CodecSetDemodPower(bool on) {(void)on;}
void CodecSetLoadmodState(bool on) {loadmod = on;}
void CodecSetSubcarrier(uint8_t mode, uint16_t divider) {subcarrier_mode = mode; subcarrier = divider;}
void CodecChangeDivider(uint16_t divider) {subcarrier = divider;}
void CodecStartSubcarrier(void) {phase = 0;}
void CodecReaderFieldStart(void) {if (!AWEXC.OUTOVEN) AWEXC.OUTOVEN = CODEC_READER_MASK;}
void CodecReaderFieldStop(void) {AWEXC.OUTOVEN = 0;}
bool CodecIsReaderToBeRestarted(void) {return false;}
bool CodecIsReaderFieldReady(void) {return true;}
void Reader14443ACodecTimer(void) {++timer_returned;}
uint16_t SystemGetSysTick(void) {return (uint16_t)(now / 27120);}
void simulate(void) {world();}
void LogEntry(uint8_t code, const void *data, uint8_t size) {
    if (journal_size + 2 + size > sizeof(journal)) return;
    journal[journal_size++] = code;
    journal[journal_size++] = size;
    memcpy(journal + journal_size, data, size);
    journal_size += size;
}
void MemoryReadBlock(void *out, uint16_t at, uint16_t n) {assert(at + n <= (int)sizeof(fram)); memcpy(out, fram + at, n);}
void MemoryWriteBlock(const void *in, uint16_t at, uint16_t n) {assert(at + n <= (int)sizeof(fram)); memcpy(fram + at, in, n);}
void MemoryFill(uint16_t at, uint8_t value) {assert(at <= sizeof(fram) - 8192); memset(fram + at, value, 8192);}
void MemoryRecall(void) {assert(GlobalSettings.ActiveSettingIdx); memcpy(fram, flash[GlobalSettings.ActiveSettingIdx - 1], 8192);}
bool MemoryUploadBlock(void *in, uint32_t at, uint16_t n) {memcpy(fram + at, in, n); return true;}
bool MemoryStoreChecked(void) {assert(GlobalSettings.ActiveSettingIdx); memcpy(flash[GlobalSettings.ActiveSettingIdx - 1], fram, 8192); return true;}
bool MemorySettingMatches(uint8_t slot,uint16_t bytes){assert(bytes&&bytes<=8192);return !memcmp(flash[slot-1],fram,bytes);}
bool MemorySettingIsErased(uint8_t slot) {
    for (int i = 0; i < 8192; i++) if (flash[slot - 1][i] != 0xFF) return false;
    return true;
}
void ConfigurationSetByIdForClone(ConfigurationEnum config) {GlobalSettings.ActiveSettingPtr->Configuration = config;}
void ApplicationReset(void) {}
void ApplicationSetUid(uint8_t *uid) {(void)uid;}
uint16_t ApplicationProcess(uint8_t *frame, uint16_t count) {
    if (role == ISO15693 && count > 1 && frame[1] == reply_command &&
            (reply_block < 0 || (count > 2 && frame[count - 3] == reply_block))) {
        memcpy(frame, reply_data, reply_size);
        return reply_size;
    }
    return role == ICLASS ? PicoPassAppProcess(frame, count) : ISO15693TagAppProcess(frame, count);
}
void ISO15693AppendCRC(uint8_t *frame, uint16_t n) {
    uint16_t crc = ~ISO15693CRC(frame, n, 0xFFFF);
    frame[n] = crc & 0xFF; frame[n + 1] = crc >> 8;
}
bool ISO15693CheckCRC(void *frame, uint16_t n) {
    uint16_t crc = ~ISO15693CRC(frame, n, 0xFFFF);
    return ((uint8_t *)frame)[n] == (crc & 0xFF) && ((uint8_t *)frame)[n + 1] == crc >> 8;
}

static void clear(Timer *t) {t->flags &= ~t->INTFLAGS; t->INTFLAGS = 0;}
static void count(Timer *t) {
    if (t->CNT >= t->PER) {
        t->CNT = 0;
        if (t->PERBUF <= 0xFFFF) {t->PER = t->PERBUF; t->PERBUF = 0x10000;}
    } else {
        t->CNT++;
    }
    if (t->CNT == t->CCA) t->flags |= TC0_CCAIF_bm;
    if (t->CNT == t->CCB) t->flags |= TC0_CCBIF_bm;
    if (t->CNT == t->CCC) t->flags |= TC0_CCCIF_bm;
}
/* An interrupt comes some cycles after its flag */
static void serve(Timer *t, uint8_t flag, uint8_t level, unsigned *waiting, void (*volatile *handler)(void)) {
    if (!(t->flags & flag) || !(t->INTCTRLB & level)) {*waiting = 0; return;}
    if (++*waiting < latency) return;
    *waiting = 0;
    t->flags &= ~flag;
    (*handler)();
    clear(&TCD0); clear(&TCE0);
}

API void setup(int kind, unsigned cycles, void (*step)(void)) {
    latency = cycles; world = step; role = kind;
    TCD0.PERBUF = TCE0.PERBUF = 0x10000;
    memset(flash, 0xFF, sizeof(flash));
    GlobalSettings.Settings[0].Configuration = CONFIG_ISO14443A_READER;
    GlobalSettings.ActiveSettingPtr = &GlobalSettings.Settings[0];
    if (kind == ISO15693) {ISO15693TagAppReset(); ISO15693CodecInit();}
    if (kind == ICLASS) {PicoPassAppReset(); PicoPassCodecInit();}
    if (kind == SNIFFER) Sniff15693CodecInit();
    clear(&TCD0); clear(&TCE0);
}
/* One cycle: is there a field, and does a card draw a pulse. Returns bit 0 own field, bit 1 own pulse. */
API int cycle(int field, int pulse) {
    bool on = AWEXC.OUTOVEN != 0;
    int drawn = 0;
    now++;
    clear(&TCD0); clear(&TCE0);
    if (role != READER) {
        bool pause = !field;
        if (pause && was_field) { /* the start of a pause: event channel 0 and interrupt 0 of the port */
            if (EVSYS.CH0MUX != EVSYS_CHMUX_ACA_CH1_gc) {
                if (TCD0.CTRLD & TC_EVACT_RESTART_gc) TCD0.CNT = 0;
                if (TCE0.CTRLD & TC_EVACT_RESTART_gc) TCE0.CNT = 0;
            }
            if (PORTB.INT0MASK) isr_func_CODEC_DEMOD_IN_INT0_VECT();
        }
        was_field = field;
        PORTB.IN = pause ? CODEC_DEMOD_IN_MASK : 0;
    }
    if (TCD0.CTRLA == TC_CLKSEL_DIV1_gc || (TCD0.CTRLA == TC_CLKSEL_DIV2_gc && !(now & 1))) count(&TCD0);
    if (TCE0.CTRLA == TC_CLKSEL_EVCH6_gc && !(now & 1)) count(&TCE0);
    if (pulse && (ACA.AC1CTRL & AC_ENABLE_bm) && EVSYS.CH0MUX == EVSYS_CHMUX_ACA_CH1_gc) {
        if (TCE0.CTRLA == TC_CLKSEL_EVCH0_gc) count(&TCE0);
        if (TCD0.CTRLD == (TC_EVACT_RESTART_gc | TC_EVSEL_CH0_gc)) TCD0.CNT = 0;
    }
    serve(&TCD0, TC0_CCCIF_bm, TC_CCCINTLVL_HI_gc, &wait_c, &isr_func_TCD0_CCC_vect);
    serve(&TCE0, TC0_CCAIF_bm, TC_CCAINTLVL_HI_gc, &wait_a, &isr_func_CODEC_TIMER_LOADMOD_CCA_VECT);
    serve(&TCE0, TC0_CCBIF_bm, TC_CCBINTLVL_HI_gc, &wait_b, &isr_func_CODEC_TIMER_LOADMOD_CCB_VECT);
    if (subcarrier_mode == CODEC_SUBCARRIERMOD_OOK && loadmod) drawn = phase == 0;
    if (subcarrier && ++phase >= 2 * subcarrier) phase = 0;
    return on | drawn << 1;
}
/* The main loop of the firmware */
API void work(void) {
    if (role == ICLASS) PicoPassAppTask();
    if (role != READER) ISO15693CodecTask();
    clear(&TCD0); clear(&TCE0);
}
API int exchange(const uint8_t *request, int count, uint8_t *answer) {
    memcpy(CodecBuffer, request, count);
    int got = Reader15693Exchange(count);
    if (got > 0) memcpy(answer, CodecBuffer2, got);
    return got;
}
API int clone(int *stored, uint8_t *slot, bool automatic) {
    if (automatic)
        for (unsigned tick=0; tick<10; ++tick) StandaloneCloneTick(false);
    bool result;
    bool found = Clone15693(&result, slot);
    if (automatic) StandaloneCloneTask();
    *stored = result;
    return found;
}
API uint8_t *memory(void) {return fram;}
API uint8_t *slot_memory(int slot) {return flash[slot - 2];}
API int slot_type(int slot) {return GlobalSettings.Settings[slot - 1].Configuration;}
API void occupy(int slot, int config) {GlobalSettings.Settings[slot - 1].Configuration = config;}
API uint8_t *log_bytes(void) {return journal;}
API unsigned log_size(void) {return journal_size;}
API int static_load(void) {return loadmod && subcarrier_mode == CODEC_SUBCARRIERMOD_OFF;}
API unsigned timers_returned(void) {return timer_returned;}
API void read_only(int on) {ActiveConfiguration.ReadOnly = on;}
API void reply(int command, int block, const uint8_t *data, int count) {
    assert(count >= 0 && count <= 254);
    reply_command = command; reply_block = block; reply_size = count;
    memcpy(reply_data, data, count);
}
API unsigned threshold(unsigned signal, unsigned noise, unsigned pulses) {
    ADCA.CH1RES = signal; ADCA.CH2RES = noise;
    Reader15693SniffStart();
    if (pulses) isr_func_CODEC_TIMER_LOADMOD_CCA_VECT();
    if (pulses > 1) isr_func_CODEC_TIMER_LOADMOD_CCA_VECT();
    unsigned value = DACB.CH0DATA;
    Reader15693SniffStop();
    return value;
}
API unsigned checksum(const uint8_t *data, unsigned count) {
    return ISO15693CRC(data, count, 0xFFFF);
}
API void field_off(void) {CodecReaderFieldStop();}
API void uid(int set, uint8_t *bytes) {
    if (role == ICLASS) (set ? PicoPassSetUid : PicoPassGetUid)(bytes);
    else (set ? ISO15693TagSetUid : ISO15693TagGetUid)(bytes);
}
'''

WORLD = r'''
#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
typedef int (*Cycle)(int, int);
static Cycle reader, cards[3];
static void (*work[3])(void);
static int used, field, pulses;
static uint64_t now;
static unsigned slow = 200;  /* cycles between two rounds of a main loop */
static unsigned disturb, start; /* cycles without an answer from there on, relative to its first pulse */
static const uint32_t *script;  /* starts of pauses of a reader that is not ours */
static unsigned script_size, script_now, script_next;
static uint64_t first;
static uint8_t pauses[1 << 16];
static uint64_t pause_at[1 << 14], pulse_at[1 << 16];
static unsigned pause_count, pulse_count;
void reset(void *r) {reader = (Cycle)r; used = field = pulses = 0; now = first = 0; disturb = 0; slow = 200;
                     pause_count = pulse_count = 0; (void)pauses;}
void add(void *c, void *w) {cards[used] = (Cycle)c; work[used++] = (void (*)(void))w;}
void speed(unsigned cycles) {slow = cycles;}
void damage(unsigned from, unsigned cycles) {start = from; disturb = cycles; first = 0;}
void advance(void) {
    for (int n = 0; n < 64; n++) {
        now++;
        int seen = pulses;
        if (seen && !first) first = now;
        if (first && disturb && now - first >= start && now - first < start + disturb) seen = 0;
        int state = reader(1, seen);
        if (script) {
            script_now++;
            if (script_next < script_size && script_now >= script[script_next] + 256) script_next++;
            state = !(script_next < script_size && script_now >= script[script_next]);
        }
        if (field && !(state & 1) && pause_count < 1 << 14) pause_at[pause_count++] = now;
        field = state & 1;
        pulses = 0;
        for (int i = 0; i < used; i++) {
            if (cards[i](field, seen) & 2) pulses = 1;
            if (now % slow == 0) work[i]();
        }
        if (pulses && pulse_count < 1 << 16) pulse_at[pulse_count++] = now;
    }
}
void idle(unsigned cycles) {for (unsigned i = 0; i < cycles / 64; i++) advance();}
void play(const uint32_t *starts, unsigned count, unsigned cycles) {
    script = starts; script_size = count; script_now = script_next = 0;
    idle(cycles);
    script = 0;
}
const uint64_t *times(int what, unsigned *count) {
    *count = what ? pulse_count : pause_count;
    if (what) pulse_count = 0; else pause_count = 0;
    return what ? pulse_at : pause_at;
}
'''

READER, ISO15693, ICLASS, SNIFFER = 1, 2, 3, 4
SERIAL = itertools.count()
SOF_ONLY, NO_DATA, DAMAGED = 0, -1, -2
RESULTS = {SOF_ONLY: 'SOF', NO_DATA: 'NO DATA', DAMAGED: 'DAMAGED'}


def crc(data, preset=0xFFFF):
    value = preset
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = value >> 1 ^ (0x8408 if value & 1 else 0)
    return value


def iso(*parts):
    data = b''.join(bytes([p]) if isinstance(p, int) else bytes(p) for p in parts)
    return data + (crc(data) ^ 0xFFFF).to_bytes(2, 'little')


def pico(command, *parts): # the checksum does not cover the command
    data = b''.join(bytes([p]) if isinstance(p, int) else bytes(p) for p in parts)
    return bytes([command]) + data + crc(data, 0xE012).to_bytes(2, 'little')


def block(data):
    return bytes(data) + crc(data, 0xE012).to_bytes(2, 'little')


def compile_firmware(folder):
    files = images(SOURCES + HEADERS + ('Application/ISO15693-A.c',))
    common = files['Application/ISO15693-A.c']
    begin = common.index('uint16_t ISO15693CRC(')
    checksum = common[begin:common.index('\n}\n', begin) + 3]
    assert '/* unavailable */' not in checksum
    (folder / 'mock.h').write_text('#ifndef MOCK_H\n#define MOCK_H\n' + MOCK + '#endif\n')
    for name in HEADERS + SOURCES:
        text = files[name]
        text = re.sub(r'(?:/\* unavailable \*/\n)+\Z', '', text) # behind the last line that a patch shows
        assert '/* unavailable */' not in text, name
        text = strip_includes(text)
        if name == 'Codec/Reader15693.c':
            wait = 'while (Phase != PHASE_DONE) {\n'
            assert text.count(wait) == 1
            text = text.replace(wait, wait + 'simulate();\n')
        (folder / name).parent.mkdir(exist_ok=True)
        own = ''.join('#include "%s"\n' % h for h in HEADERS) if name in SOURCES else ''
        (folder / name).write_text('#include "mock.h"\n' + own + text)
    (folder / 'device.c').write_text(DEVICE + checksum)
    (folder / 'world.c').write_text(WORLD)
    flags = ['-std=gnu99', '-O2', '-Wall', '-Werror', '-Wno-unused-function', '-fPIC', '-shared', '-Wl,-Bsymbolic']
    configs = ['-DCONFIG_%s_SUPPORT' % c for c in ('ISO14443A_READER', 'ISO15693', 'ICLASS', 'MF_ULTRALIGHT',
                                                      'MF_CLASSIC_1K', 'MF_CLASSIC_1K_7B')]
    subprocess.run(['cc', *flags, *configs, '-fvisibility=hidden', '-I', str(folder), str(folder / 'device.c'),
                    *(str(folder / name) for name in SOURCES), '-o', str(folder / 'device.so')], check=True)
    subprocess.run(['cc', *flags, str(folder / 'world.c'), '-o', str(folder / 'world.so')], check=True)


class Device:
    def __init__(self, world, kind, latency):
        # every device has its own copy of the library, and so its own registers and memory
        path = world.folder / ('device%d.so' % next(SERIAL))
        path.write_bytes((world.folder / 'device.so').read_bytes())
        self.lib = ctypes.CDLL(str(path))
        for name in ('memory', 'slot_memory', 'log_bytes'):
            getattr(self.lib, name).restype = ctypes.POINTER(ctypes.c_uint8)
        self.lib.setup(kind, latency, world.lib.advance)

    def load(self, data, at=0):
        ctypes.memmove(ctypes.addressof(self.lib.memory().contents) + at, bytes(data), len(data))

    def data(self, at, size):
        return ctypes.string_at(ctypes.addressof(self.lib.memory().contents) + at, size)

    def slot(self, number, at, size):
        return ctypes.string_at(ctypes.addressof(self.lib.slot_memory(number).contents) + at, size)

    def log(self):
        raw = ctypes.string_at(self.lib.log_bytes(), self.lib.log_size())
        out = []
        while raw:
            out.append((raw[0], raw[2:2 + raw[1]]))
            raw = raw[2 + raw[1]:]
        return out


class World:
    """A reader and the cards or sniffers in its field."""

    def __init__(self, folder, *kinds, latency=40):
        self.folder = pathlib.Path(folder)
        self.lib = ctypes.CDLL(str(self.folder / 'world.so'))
        self.reader = Device(self, READER, latency)
        self.lib.reset(self.reader.lib.cycle)
        self.others = [Device(self, kind, latency) for kind in kinds]
        for device in self.others:
            self.lib.add(device.lib.cycle, device.lib.work)

    def exchange(self, request):
        answer = ctypes.create_string_buffer(256)
        count = self.reader.lib.exchange(bytes(request), len(request), answer)
        self.lib.idle(27120) # 1 ms: the card listens again
        return answer.raw[:count] if count > 0 else RESULTS[count]

    def clone(self, *, automatic=False):
        stored, slot = ctypes.c_int(), ctypes.c_uint8()
        found = self.reader.lib.clone(ctypes.byref(stored), ctypes.byref(slot), int(automatic))
        return bool(found), bool(stored.value), slot.value

    def play(self, slots, cycles): # pauses at these multiples of 9.44 us, sent by nobody we simulate
        starts = (ctypes.c_uint32 * len(slots))(*(2000 + 256 * slot for slot in slots))
        self.lib.play(starts, len(slots), 2000 + cycles)

    def times(self): # of the pauses and pulses since the last call
        count, out = ctypes.c_uint(), []
        self.lib.times.restype = ctypes.POINTER(ctypes.c_uint64)
        for what in (0, 1):
            out.append(self.lib.times(what, ctypes.byref(count))[:count.value])
        return out
