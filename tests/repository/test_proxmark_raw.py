"""The patched raw ISO-DEP transport rejects malformed replies before use."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from test_proxmark_version import fragment, function


HARNESS = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define PM3_SUCCESS 0
#define PM3_ECARDEXCHANGE -1
#define PM3_ELENGTH -2
#define PM3_EFAILED -3
#define PM3_ECRC -4
#define PM3_ETIMEOUT -5
#define PM3_CMD_DATA_SIZE 512
#define ISO14A_NO_DISCONNECT 1
#define ISO14A_RAW 2
#define ISO14A_APPEND_CRC 4
#define ISO14A_MAX_RETRANS 2
#define CRC_14443_A 1
#define DBG_NONE 0
#define DBG_DEBUG 3
#define ERR 1
#define WARNING 2
#define MIN(a,b) ((a)<(b)?(a):(b))
#define PrintAndLogEx(...) ((void)0)
typedef struct { uint16_t length; union { uint8_t asBytes[512]; } data; } PacketResponseNG;
static struct { int max_cmd_data_size; } g_conn = {512};
static int gs_frames_num;
static int scenario, receives, sends, crc_calls;
static int SelectCard14443A_4(bool a, bool b, void *p) { (void)a;(void)b;(void)p;return 0; }
static void SendIso14aReader(int flags, uint8_t *data, int length) {
    (void)flags;(void)data;(void)length;sends++;
}
static int getDeviceDebugLevel(uint8_t *level) { *level=0; return 0; }
static bool WaitForIso14aReply(PacketResponseNG *resp, int timeout, uint16_t *length, void *sel) {
    (void)timeout;(void)sel;
    int number = receives++;
    memset(resp,0,sizeof(*resp));
    if (scenario == 9) return false;
    if (scenario == 10) { *length=0; return true; }
    resp->length=6;
    uint8_t data[6]={0x0A,0,0x90,0,0xAA,0xBB};
    memcpy(resp->data.asBytes,data,sizeof(data));
    *length=resp->length;
    if (scenario==2) *length=7;
    if (scenario==3) { *length=resp->length=2; }
    if (scenario==4) { *length=resp->length=1; }
    if (scenario==5 || (scenario==6 && number==0)) {
        *length=resp->length=scenario==5?4:5;
        resp->data.asBytes[0]=0xFA;
    }
    if ((scenario==7 || scenario==8) && number==0) {
        *length=resp->length=4;
        resp->data.asBytes[0]=0xAB;
    }
    return true;
}
static bool check_crc(int kind,const uint8_t *data,int length) {
    crc_calls++;
    if(kind!=CRC_14443_A || length<3 || data[0]==0) return false;
    return scenario!=1 && scenario!=8;
}
/* ADAPTER */
static int require(bool good,const char *why) { if(!good) { fprintf(stderr,"%s\n",why);return 1; }return 0; }
int main(void) {
    uint8_t command[1]={0x60}, output[30];
    int length,result;
    for(scenario=0;scenario<=11;scenario++) {
        memset(output,0xA5,sizeof(output)); receives=sends=crc_calls=gs_frames_num=0;length=99;
        result=ExchangeRAW14a(command,1,false,true,output,scenario==11?3:30,&length,true);
        int expected=scenario==1||scenario==8?PM3_ECRC:
            scenario==2||scenario==3||scenario==4||scenario==5||scenario==11?PM3_ELENGTH:
            scenario==9?PM3_ETIMEOUT:scenario==10?PM3_ECARDEXCHANGE:PM3_SUCCESS;
        if(require(result==expected,"wrong raw response status"))return 1;
        if(expected==0) {
            if(require(length==4 && output[0]==0x90 && output[1]==0 && output[2]==0xAA && output[3]==0xBB,
                       "normal response changed") || require(gs_frames_num==1,"valid block not acknowledged"))return 1;
            if(require(crc_calls==(scenario==0?1:2),"CRC not checked for every frame"))return 1;
        } else {
            if(require(length==0 && gs_frames_num==0,"failure published data/toggled state"))return 1;
            for(size_t n=0;n<sizeof(output);n++)if(require(output[n]==0xA5,"failure overwrote output"))return 1;
        }
        if(scenario==5 && require(sends==1,"short WTX was resent as five bytes"))return 1;
        if(scenario==8 && require(sends==1,"bad CRC ACK triggered a retry"))return 1;
        if((scenario==2||scenario==3||scenario==4) && require(crc_calls==0,"invalid frame reached CRC parser"))return 1;
    }
    return 0;
}
'''


class RawReplies(unittest.TestCase):
    def test_raw_validation_precedes_copy_retry_and_state_change(self):
        original = os.environ.get('DKIT_PM3_RAW_PREIMAGE')
        source = Path(original).read_text() if original else fragment('03-raw-response-validation.patch', 'client/src/cmdhf14a.c')
        adapter = function(source, 'ExchangeRAW14a')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'raw.c').write_text(HARNESS.replace('/* ADAPTER */', adapter))
            built = subprocess.run(['cc', '-std=c11', '-O0', '-Wall', '-Wextra', str(root / 'raw.c'),
                                    '-o', str(root / 'raw')], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            result = subprocess.run([str(root / 'raw')], capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
