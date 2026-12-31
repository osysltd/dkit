"""Native fixture support for the standard explicit-key Classic write transaction."""

HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CONFIG_ISO14443A_READER_SUPPORT 1
#define CONFIG_ISO14443A_READER 1
#define CODEC_BUFFER_SIZE 256
#define TERMINAL_BUFFER_SIZE 512
#define ISO14443A_RX_PENDING_TIMEOUT 4
#define BITS_PER_BYTE 8
#define PROGMEM
#define PSTR(s) (s)
#define snprintf_P snprintf
#define INLINE static inline
#define NO_FUNCTION NULL
#define CHAR_GET_MODE '?'
#define CHAR_SET_MODE '='
#define CHAR_EXEC_MODE 0
#define CHAR_EXEC_MODE_PARAM ' '
#define STATUS_MESSAGE_TRAILER "\r\n"
#define OPTIONAL_ANSWER_TRAILER "\r\n"
#define ARRAY_COUNT(x) (sizeof(x) / sizeof(*(x)))
#define pgm_read_ptr(p) (*(p))
typedef unsigned CommandStatusIdType;
enum {COMMAND_INFO_OK_WITH_TEXT_ID=101, COMMAND_ERR_INVALID_USAGE_ID=201,
      COMMAND_ERR_INVALID_PARAM_ID=202, COMMAND_ERR_TIMEOUT_ID=203, TIMEOUT_COMMAND=255};
typedef CommandStatusIdType (*CommandGetFuncType)(char *);
typedef CommandStatusIdType (*CommandSetFuncType)(char *, const char *);
typedef CommandStatusIdType (*CommandExecFuncType)(char *);
typedef CommandStatusIdType (*CommandExecParamFuncType)(char *, const char *);
typedef struct {
    CommandGetFuncType GetFunc;
    CommandSetFuncType SetFunc;
    CommandExecFuncType ExecFunc;
    CommandExecParamFuncType ExecParamFunc;
} CommandEntryType;
struct Setting {int Configuration; unsigned PendingTaskTimeout;};
static struct Setting setting={CONFIG_ISO14443A_READER, 5};
static struct {struct Setting *ActiveSettingPtr;} GlobalSettings={&setting};
static uint16_t tick;
static uint16_t SystemGetSysTick(void) {return tick;}
static char TerminalBuffer[512], output[2048];
static unsigned field_stops, codec_resets, codec_starts, app_resets, replies;
uint16_t Reader_FWT;
static void (*CommandLinePendingTaskTimeout)(void);
static const char *CommandLinePendingTaskTimeoutMessage;
static bool TaskPending;
static void StandaloneCloneObserve(bool present) {(void)present;}
static uint16_t TaskPendingSince;
static unsigned crypt_bits, nibbles, byte_calls;
static uint8_t setup_key[6];
static const uint8_t card_key[6]={0xa0,0xa1,0xa2,0xa3,0xa4,0xa5};
static const uint8_t uid[4]={1,2,3,4}, nonce[4]={0x12,0x34,0x56,0x78};
static uint8_t card_data[16];
static unsigned writes;
static bool tamper_auth_answer;
void Reader14443AAppReset(void);
static void Reader14443ACodecReset(void) {++codec_resets; ++field_stops;}
static void Reader14443ACodecStart(void) {++codec_starts;}
static void CodecReaderFieldStop(void) {++field_stops;}
static void ApplicationReset(void) {++app_resets; Reader14443AAppReset();}
static uint8_t RandomGetByte(void) {return 0x37;}
static uint8_t OddParityBit(uint8_t n) {
    n ^= n >> 4; n ^= n >> 2; n ^= n >> 1;
    return (n & 1) ^ 1;
}
static uint16_t HexStringToBuffer(uint8_t *out, uint16_t max, const char *in) {
    for (unsigned i=0; i<max; ++i) {
        unsigned value=0;
        for(unsigned j=0;j<2;++j) {
            unsigned char c=in[2*i+j];
            if(c>='0'&&c<='9') c-='0';
            else if(c>='A'&&c<='F') c=c-'A'+10;
            else if(c>='a'&&c<='f') c=c-'a'+10;
            else return i;
            value=(value<<4)|c;
        }
        out[i]=value;
    }
    return max;
}
static uint16_t BufferToHexString(char *out, uint16_t max, const uint8_t *in, uint16_t n) {
    assert(max>=2*n+1);
    for(unsigned i=0;i<n;++i) snprintf(out+2*i,3,"%02X",in[i]);
    return n*2;
}
static uint16_t ISO14443_CRCA(uint8_t *p, uint8_t n) {
    uint16_t crc=0x6363;
    while(n--) {uint8_t c=*p++ ^ crc; c^=c<<4; crc=(crc>>8)^(c<<8)^(c<<3)^(c>>4);}
    return crc;
}
static void ISO14443AAppendCRCA(uint8_t *p, uint16_t n) {
    uint16_t crc=ISO14443_CRCA(p,n);p[n]=crc;p[n+1]=crc>>8;
}
static void TerminalSendString(const char *text) {
    assert(strlen(output)+strlen(text)<sizeof(output));strcat(output,text);
}
#define TerminalSendStringP TerminalSendString
static const char *GetStatusMessageP(CommandStatusIdType status) {
    if(status==COMMAND_INFO_OK_WITH_TEXT_ID) {++replies;return "101:OK WITH TEXT";}
    assert(status==COMMAND_ERR_TIMEOUT_ID);++replies;return "203:TIMEOUT";
}
static void CommandLinePendingTaskFinished(CommandStatusIdType, const char *);
static bool CommandLinePendingTaskFinishedHex(CommandStatusIdType, const void *, uint16_t);
static void CommandLineAppendData(const void *, uint16_t);
static void CommandLinePendingTaskBreak(void);
#ifdef REAL_CRYPTO
void NativeCrypto1Setup(uint8_t *,uint8_t *,uint8_t *);
void NativeCrypto1PRNG(uint8_t *,uint8_t);
void NativeCrypto1EncryptWithParity(uint8_t *,uint8_t);
void NativeCrypto1ReaderAuthWithParity(uint8_t *);
uint8_t NativeCrypto1Nibble(void);
void CardCrypto1Setup(uint8_t *,uint8_t *,uint8_t *);
void CardCrypto1PRNG(uint8_t *,uint8_t);
void CardCrypto1EncryptWithParity(uint8_t *,uint8_t);
void CardCrypto1Auth(uint8_t *);
void CardCrypto1ByteArray(uint8_t *,uint8_t);
uint8_t CardCrypto1Nibble(void);
#else
static void CardCrypto1Setup(uint8_t *key,uint8_t *id,uint8_t *nt) {(void)key;(void)id;(void)nt;}
static void CardCrypto1PRNG(uint8_t *p,uint8_t n) {for(unsigned i=0;i<4;++i)p[i]^=n;}
static void CardCrypto1EncryptWithParity(uint8_t *p,uint8_t n) {(void)p;(void)n;}
static void CardCrypto1Auth(uint8_t *p) {(void)p;}
static void CardCrypto1ByteArray(uint8_t *p,uint8_t n) {(void)p;(void)n;}
static uint8_t CardCrypto1Nibble(void) {return 5;}
#endif
static void Crypto1Setup(uint8_t *key,uint8_t *id,uint8_t *nt) {
    memcpy(setup_key,key,6);crypt_bits=0;
#ifdef REAL_CRYPTO
    NativeCrypto1Setup(key,id,nt);
#else
    (void)id;(void)nt;
#endif
}
static void Crypto1PRNG(uint8_t *p,uint8_t n) {
#ifdef REAL_CRYPTO
    NativeCrypto1PRNG(p,n);
#else
    CardCrypto1PRNG(p,n);
#endif
}
static void Crypto1EncryptWithParity(uint8_t *p,uint8_t n) {
    crypt_bits+=n-n/9;
#ifdef REAL_CRYPTO
    NativeCrypto1EncryptWithParity(p,n);
#else
    (void)p;
#endif
}
static void Crypto1ReaderAuthWithParity(uint8_t *p) {
    crypt_bits+=64;
#ifdef REAL_CRYPTO
    NativeCrypto1ReaderAuthWithParity(p);
#else
    (void)p;
#endif
}
static uint8_t Crypto1Nibble(void) {
    crypt_bits+=4;++nibbles;
#ifdef REAL_CRYPTO
    return NativeCrypto1Nibble();
#else
    return 5;
#endif
}
static uint8_t Crypto1Byte(void) {++byte_calls;assert(false);return 0;}
'''

SUPPORT = r'''
static uint16_t Reader14443A_Select(uint8_t *data,uint16_t bits) {
    (void)data;(void)bits;
    Selected=true; ReaderState=STATE_SAK_CL1;
    memcpy(CardCharacteristics.UID,uid,4);CardCharacteristics.UIDSize=4;
    return 0;
}
'''

FIXTURE = r'''
static const char *params="6004A0A1A2A3A4A500112233445566778899AABBCCDDEEFF";
static void reset(void) {
    Reader14443AAppReset();
    memset(ReaderSendBuffer,0,sizeof(ReaderSendBuffer));
    setting.Configuration=CONFIG_ISO14443A_READER;
    CommandLinePendingTaskTimeout=NULL;CommandLinePendingTaskTimeoutMessage=NULL;
    TaskPending=false;*output=0;
    field_stops=codec_starts=codec_resets=app_resets=replies=0;
    crypt_bits=nibbles=byte_calls=writes=0;
    tamper_auth_answer=false;
    memset(card_data,0x55,sizeof(card_data));
}
static CommandStatusIdType dispatch(CommandExecParamFuncType call,const char *in) {
    CommandEntryType entry={.ExecParamFunc=call};
    return CallCommandFunc(&entry,CHAR_EXEC_MODE_PARAM,(char *)in);
}
static void done(bool success) {
    assert(!TaskPending&&!CommandLinePendingTaskTimeout&&!CommandLinePendingTaskTimeoutMessage);
    assert(Reader14443CurrentCommand==Reader14443_Do_Nothing&&ReadState==READ_SELECT&&!Selected);
    assert(field_stops&&codec_resets&&Reader_FWT==4&&replies==1);
    assert(!strcmp(output,success?"101:OK WITH TEXT\r\nOK\r\n":"101:OK WITH TEXT\r\nWRITEFAILED\r\n"));
    for(unsigned i=0;i<24;++i)assert(ReaderSendBuffer[i]==0);
    assert(!byte_calls);
}
static bool authenticate(uint8_t *wire,bool wrong_key,bool write) {
    assert(Reader14443A_ReadMf(wire,0)==36);
    assert(checkParityBits(wire,36));removeParityBits(wire,36);
    assert((wire[0]&0xfe)==0x60&&wire[1]==4&&ISO14443_CRCA(wire,4)==0);
    uint8_t nt[4],id[4],key[6];memcpy(nt,nonce,4);memcpy(id,uid,4);memcpy(key,card_key,6);
    CardCrypto1Setup(key,id,nt);
    memcpy(wire,nonce,4);addParityBits(wire,32);
    assert(Reader14443A_ReadMf(wire,36)==72&&crypt_bits==64);
    assert(!memcmp(setup_key,card_key,6)==!wrong_key);
    removeParityBits(wire,72);
    CardCrypto1Auth(wire);CardCrypto1ByteArray(wire+4,4);
    memcpy(nt,nonce,4);CardCrypto1PRNG(nt,64);
#ifdef REAL_CRYPTO
    assert((memcmp(wire+4,nt,4)!=0)==wrong_key);
#endif
    if(wrong_key) {assert(Reader14443A_ReadMf(wire,0)==0);return false;}
    memcpy(wire,nonce,4);CardCrypto1PRNG(wire,96);
    if(tamper_auth_answer)wire[0]^=0x80;
    addParityBits(wire,32);CardCrypto1EncryptWithParity(wire,36);
    if(tamper_auth_answer) {assert(Reader14443A_ReadMf(wire,36)==0);return false;}
    assert(Reader14443A_ReadMf(wire,36)==36&&crypt_bits==128);
    CardCrypto1EncryptWithParity(wire,36);
    assert(checkParityBits(wire,36));removeParityBits(wire,36);
    assert(wire[0]==(write?0xa0:0x30)&&wire[1]==4&&ISO14443_CRCA(wire,4)==0);
    return true;
}
static uint8_t ack(unsigned plain) {return plain^CardCrypto1Nibble();}
static void success(bool key_b) {
    reset();char in[49];strcpy(in,params);if(key_b)in[1]='1';
    assert(dispatch(CommandExecParamWriteMf,in)==TIMEOUT_COMMAND);
    assert(TaskPending&&CommandLinePendingTaskTimeout==Reader14443AAppTimeout);
    assert(!strcmp(CommandLinePendingTaskTimeoutMessage,"WRITEFAILED"));
    uint8_t wire[256]={0};assert(authenticate(wire,false,true));
    wire[0]=ack(10)|0xf0;assert(Reader14443A_ReadMf(wire,4)==162);
    assert(nibbles==1&&crypt_bits==276&&ReadState==READ_WRITE_DONE&&Reader_FWT==10);
    CardCrypto1EncryptWithParity(wire,162);
    assert(checkParityBits(wire,162));removeParityBits(wire,162);
    assert(ISO14443_CRCA(wire,18)==0);
    memcpy(card_data,wire,16);++writes;
    wire[0]=ack(10);assert(Reader14443A_ReadMf(wire,4)==0);
    assert(nibbles==2&&crypt_bits==280&&writes==1);done(true);
    for(unsigned i=0;i<16;++i)assert(card_data[i]==i*17);
    // Read back with a fresh ordinary READ_MF authentication; it gets no write override.
    *output=0;replies=0;
    assert(dispatch(CommandExecParamReadMf,"600401A0A1A2A3A4A5")==TIMEOUT_COMMAND);
    assert(CommandLinePendingTaskTimeoutMessage==NULL);
    assert(authenticate(wire,false,false));
    memcpy(wire,card_data,16);ISO14443AAppendCRCA(wire,16);addParityBits(wire,144);
    CardCrypto1EncryptWithParity(wire,162);assert(Reader14443A_ReadMf(wire,162)==0);
    assert(!strcmp(output,"101:OK WITH TEXT\r\n00112233445566778899AABBCCDDEEFF\r\n"));
    assert(!TaskPending&&!CommandLinePendingTaskTimeout&&!CommandLinePendingTaskTimeoutMessage);
}
static void refusal(unsigned phase,unsigned bits,unsigned value) {
    reset();uint8_t wire[256]={0};
    assert(dispatch(CommandExecParamWriteMf,params)==TIMEOUT_COMMAND);
    if(phase==0) {
        ReaderSendBuffer[2]^=1;assert(!authenticate(wire,true,true));done(false);return;
    }
    assert(authenticate(wire,false,true));
    if(phase==2) {wire[0]=ack(10);assert(Reader14443A_ReadMf(wire,4)==162);}
    unsigned before=nibbles;
    wire[0]=ack(value);assert(Reader14443A_ReadMf(wire,bits)==0);
    assert(nibbles==before+(bits==4));done(false);
    assert(!writes);
}
static void malformed(void) {
    const char *bad[]={"", "60", "6004A0A1A2A3A4A500112233445566778899AABBCCDDEEF",
        "6004A0A1A2A3A4A500112233445566778899AABBCCDDEEFF00",
        "6204A0A1A2A3A4A500112233445566778899AABBCCDDEEFF",
        "6004A0A1A2A3A4AG00112233445566778899AABBCCDDEEFF"};
    for(unsigned i=0;i<ARRAY_COUNT(bad);++i) {
        reset();CommandLinePendingTaskTimeout=Reader14443AAppTimeout;
        CommandLinePendingTaskTimeoutMessage="OLD";
        assert(dispatch(CommandExecParamWriteMf,bad[i])==COMMAND_ERR_INVALID_PARAM_ID);
        assert(!TaskPending&&!CommandLinePendingTaskTimeout&&!CommandLinePendingTaskTimeoutMessage);
        assert(!codec_starts&&!app_resets&&!field_stops);
    }
    reset();setting.Configuration=0;
    assert(dispatch(CommandExecParamWriteMf,params)==COMMAND_ERR_INVALID_USAGE_ID);
    assert(!TaskPending&&!codec_starts&&!app_resets&&!field_stops);
}
static void timeout_cases(void) {
    for(unsigned phase=0;phase<3;++phase) {
        reset();uint8_t wire[256]={0};
        assert(dispatch(CommandExecParamWriteMf,params)==TIMEOUT_COMMAND);
        if(phase) assert(authenticate(wire,false,true));
        if(phase==2) {wire[0]=ack(10);assert(Reader14443A_ReadMf(wire,4)==162);}
        Timeout(true);done(false);
        CommandLinePendingTaskBreak();assert(replies==1);
    }
    reset();assert(dispatch(CommandExecParamReadMf,"600401A0A1A2A3A4A5")==TIMEOUT_COMMAND);
    Timeout(true);assert(!strcmp(output,"203:TIMEOUT\r\n")&&replies==1);
    assert(!CommandLinePendingTaskTimeoutMessage&&!TaskPending);
}
static void replacement(void) {}
static void replace_callback(void) {
    assert(!TaskPending&&!CommandLinePendingTaskTimeout&&!CommandLinePendingTaskTimeoutMessage);
    TaskPending=true;CommandLinePendingTaskTimeout=replacement;
    CommandLinePendingTaskTimeoutMessage="NEW";
}
static void reentrant(void) {
    reset();TaskPending=true;CommandLinePendingTaskTimeout=replace_callback;
    CommandLinePendingTaskTimeoutMessage="WRITEFAILED";
    Timeout(true);assert(TaskPending&&CommandLinePendingTaskTimeout==replacement);
    assert(!strcmp(CommandLinePendingTaskTimeoutMessage,"NEW"));
    assert(replies==1&&!strcmp(output,"101:OK WITH TEXT\r\nWRITEFAILED\r\n"));
    TaskPending=false;CommandLinePendingTaskBreak();
    assert(!CommandLinePendingTaskTimeout&&!CommandLinePendingTaskTimeoutMessage);
}
static void selection_absence(void) {
    reset();uint8_t wire[256]={0};
    assert(dispatch(CommandExecParamWriteMf,params)==TIMEOUT_COMMAND);
    ReadTries=50;ReaderState=STATE_IDLE;
    assert(Reader14443A_ReadMf(wire,0)==0);done(false);
}
static void invalid_auth_answer(void) {
    reset();uint8_t wire[256]={0};
    assert(dispatch(CommandExecParamWriteMf,params)==TIMEOUT_COMMAND);
    tamper_auth_answer=true;
    assert(!authenticate(wire,false,true));done(false);
    assert(!writes&&!nibbles&&crypt_bits==96);
}
int main(int argc,char **argv) {
    assert(argc==2);
    if(!strcmp(argv[1],"success_a"))success(false);
    else if(!strcmp(argv[1],"success_b"))success(true);
    else if(!strcmp(argv[1],"wrong_key"))refusal(0,0,0);
    else if(!strcmp(argv[1],"wrong_auth"))invalid_auth_answer();
    else if(!strcmp(argv[1],"first_nak"))refusal(1,4,0);
    else if(!strcmp(argv[1],"second_nak"))refusal(2,4,0);
    else if(!strcmp(argv[1],"first_removed"))refusal(1,0,0);
    else if(!strcmp(argv[1],"second_removed"))refusal(2,0,0);
    else if(!strcmp(argv[1],"bad_length")) {
        const unsigned sizes[]={3,5,8,36};
        for(unsigned i=0;i<ARRAY_COUNT(sizes);++i)refusal(1,sizes[i],10);
    }
    else if(!strcmp(argv[1],"malformed"))malformed();
    else if(!strcmp(argv[1],"timeout"))timeout_cases();
    else if(!strcmp(argv[1],"reentrant"))reentrant();
    else if(!strcmp(argv[1],"no_card"))selection_absence();
    else assert(false);
    return 0;
}
'''
