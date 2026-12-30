"""Actual C reader response streaming and pending-owner stack regression.

The immutable pre-fix AVR measurements are 265+596+3=864 bytes before
nested READ formatting (487+5) or the 25-byte shared interrupt context.
Optional --avr-source/--avr-arguments checks real TUs without linking.
"""
import json
import pathlib
import re
import subprocess
import tempfile
import unittest

from test_write_mifare import images, function, strip_includes
from write_mifare_fixture import HEADER, SUPPORT

def native_source(files):
    reader = files['Application/Reader14443A.c']
    terminal = files['Terminal/CommandLine.c']
    header = HEADER.replace('output[2048]', 'output[8192]')
    header = header.replace('#define PROGMEM', '#define memcpy_P memcpy\n#define PROGMEM')
    header = header.replace('#define pgm_read_ptr(p)', '#define pgm_read_byte(p) (*(const unsigned char *)(p))\n#define pgm_read_ptr(p)')
    header = header.replace('static unsigned field_stops,', 'static bool replace_on_output;\nstatic void replacement(void) {}\nstatic unsigned field_stops,')
    header = header.replace('assert(strlen(output)+strlen(text)<sizeof(output));',
        'if(replace_on_output) {replace_on_output=false;TaskPending=true;CommandLinePendingTaskTimeout=replacement;CommandLinePendingTaskTimeoutMessage="new";}\n    assert(strlen(output)+strlen(text)<sizeof(output));')
    head = strip_includes(reader[:reader.index('void Reader14443AAppTask')])
    head = re.sub(r'^#if defined\(CONFIG_ISO14443A_READER_SUPPORT\).*\n', '', head, flags=re.M)
    terms = ['CommandLinePendingTaskFinished', 'CommandLineAppendData']
    if 'bool CommandLinePendingTaskComplete(' in terminal:
        terms = ['CommandLinePendingTaskComplete', *terms, 'CommandLinePendingTaskFinishedHex']
    body = '\n'.join(function(terminal, n) for n in terms)
    helpers = ['Reader14443A_ReadEnd']
    if 'static uint16_t Reader14443A_SendEnd(' in reader:
        helpers += ['Reader14443A_SendEnd', 'Reader14443A_IdentifyEnd']
    body += '\n' + '\n'.join(function(reader, n) for n in helpers)
    # These are exact complete original dispatch cases, including all outgoing
    # SEND logic. Other application workflows are covered by their own fixtures.
    start = reader.index('        case Reader14443_Send:')
    end = reader.index('        case Reader14443_Autocalibrate:', start)
    body += '\nstatic bool Identify(uint8_t *Buffer,uint16_t *BitCount) {(void)Buffer;(void)BitCount;return true;}\n'
    body += '\nuint16_t Reader14443AAppProcess(uint8_t *Buffer,uint16_t BitCount) {\nswitch(Reader14443CurrentCommand) {\n'
    body += reader[start:end]
    begin = reader.index('        case Reader14443_Identify:')
    finish = reader.index('        case Reader14443_Identify_Clone:', begin)
    # Exclude only the banner comment after the completed switch case.
    body += reader[begin:finish]
    body += '\ndefault:return 0;}}\n'
    begin = reader.index('                    if (Reader14443CurrentCommand == Reader14443_Read_MF_Ultralight)')
    finish = reader.index('                    } else { // clone', begin)
    body += '\nstatic void dump(void) {uint8_t MFUContents[64];for(unsigned i=0;i<64;++i)MFUContents[i]=i;\n'
    body += reader[begin:finish] + '\n}}\n'
    support = SUPPORT.replace('Selected=true;', 'if (Selected) {return 0;} Selected=true;')
    return header + strip_includes(files['Application/Reader14443A.h']) + head + support + body + CASES


CASES = r'''
static struct {uint8_t pre[16], data[256], post[16];} guarded;
static void begin(void) {
    memset(&guarded,0xa5,sizeof(guarded));
    for(unsigned i=0;i<256;++i) guarded.data[i]=(uint8_t)(i*37+0x53);
    output[0]=0;replies=0;TaskPending=true;
    CommandLinePendingTaskTimeout=replacement;CommandLinePendingTaskTimeoutMessage="old";
    ReaderSendBitCount=0;
}
static void canaries(void) {
    for(unsigned i=0;i<16;++i) assert(guarded.pre[i]==0xa5 && guarded.post[i]==0xa5);
}
static void expected_hex(char *out,const uint8_t *data,unsigned bytes) {
    for(unsigned i=0;i<bytes;++i) sprintf(out+i*2,"%02X",data[i]);
    out[bytes*2]=0;
}
static void response(bool parity,unsigned bits,bool valid) {
    begin();
    if(valid && parity && bits>7 && bits<=2048) {
        memset(guarded.data,0,256);
        for(unsigned i=0;i<bits/9;++i) {
            uint8_t value=i*37+0x53;unsigned ones=0;
            for(unsigned bit=0;bit<8;++bit) {
                unsigned n=i*9+bit;bool value_bit=(value>>bit)&1;ones+=value_bit;
                guarded.data[n/8]|=value_bit<<(n%8);
            }
            unsigned n=i*9+8;guarded.data[n/8]|=(!(ones&1))<<(n%8);
        }
    }
    char expected[2048]="101:OK WITH TEXT\r\n";
    uint8_t normalized[256];memcpy(normalized,guarded.data,256);
    unsigned normalized_bits=bits;
    bool ok=true;
    if(parity && bits && bits<=2048) {
        // Independent bit projection, preserving the existing short-frame rule.
        if(bits!=7) {
            memset(normalized,0,sizeof(normalized));normalized_bits=bits/9*8;
            for(unsigned i=0;i<bits/9;++i) {
                unsigned ones=0;
                for(unsigned bit=0;bit<8;++bit) {
                    unsigned n=i*9+bit;bool value=(guarded.data[n/8]>>(n%8))&1;
                    normalized[i]|=value<<bit;ones+=value;
                }
                unsigned n=i*9+8;ok &= (((guarded.data[n/8]>>(n%8))&1)^ (ones&1))==1;
            }
        }
    }
    if(bits>2048) strcat(expected,"Too many data.\r\n");
    else if(!bits) strcat(expected,"NO DATA\r\n");
    else {
        char text[1024];expected_hex(text,normalized,(normalized_bits+7)/8);strcat(expected,text);
        sprintf(text,"\r\n%04X\r\n",normalized_bits);strcat(expected,text);
        if(parity) strcat(expected,ok?"PARITY OK\r\n":"PARITY ERROR\r\n");
    }
    Reader14443CurrentCommand=parity?Reader14443_Send:Reader14443_Send_Raw;
    assert(!Reader14443AAppProcess(guarded.data,bits));canaries();
    if(strcmp(output,expected)) {fprintf(stderr,"bits=%u parity=%u actual=[%s] expected=[%s]\n",bits,parity,output,expected);abort();}
    assert(replies==1 && !TaskPending && !CommandLinePendingTaskTimeout && !CommandLinePendingTaskTimeoutMessage);
}
int main(int argc,char **argv) {
    assert(argc==2);
    if(!strcmp(argv[1],"responses")) {
        const unsigned bits[]={0,4,7,8,9,18,450,513,567,1024,2047,2048,2049,65535};
        for(unsigned i=0;i<sizeof(bits)/sizeof(*bits);++i) {response(false,bits[i],false);response(true,bits[i],false);response(true,bits[i],true);}
    } else if(!strcmp(argv[1],"suffix")) {
        response(true,531,false);response(true,531,true);
    } else if(!strcmp(argv[1],"chunks")) {
        uint8_t data[1025];for(unsigned i=0;i<sizeof(data);++i)data[i]=i;
        const unsigned counts[]={0,1,254,255,256,257,510,511,512,1025};
        for(unsigned i=0;i<sizeof(counts)/sizeof(*counts);++i) {
            begin();char expected[2053];expected_hex(expected,data,counts[i]);strcat(expected,"\r\n");
            CommandLineAppendData(data,counts[i]);assert(!strcmp(output,expected));canaries();
        }
    } else if(!strcmp(argv[1],"read")) {
        for(unsigned n=1;n<=15;++n) {
            begin();ReadCount=n;for(unsigned i=0;i<sizeof(ReadDump);++i)ReadDump[i]=i;
            char expected[1024]="101:OK WITH TEXT\r\n",hex[512];expected_hex(hex,ReadDump,n*16);
            strcat(expected,hex);strcat(expected,"\r\n");
            assert(!Reader14443A_ReadEnd(true));assert(!strcmp(output,expected));assert(replies==1);canaries();
        }
        begin();Reader14443A_ReadEnd(false);assert(!strcmp(output,"101:OK WITH TEXT\r\nNO DATA\r\n"));
    } else if(!strcmp(argv[1],"uid")) {
        const unsigned counts[]={4,7,10};
        for(unsigned i=0;i<3;++i) {
            begin();Selected=true;ReaderState=STATE_SAK_CL1;CardCharacteristics.UIDSize=counts[i];
            for(unsigned j=0;j<10;++j)CardCharacteristics.UID[j]=j;
            char expected[128]="101:OK WITH TEXT\r\n",hex[32];expected_hex(hex,CardCharacteristics.UID,counts[i]);
            strcat(expected,hex);strcat(expected,"\r\n");
            Reader14443CurrentCommand=Reader14443_Get_UID;Reader14443AAppProcess(guarded.data,0);
            assert(!strcmp(output,expected));
        }
    } else if(!strcmp(argv[1],"identify")) {
        for(unsigned n=0;n<=ARRAY_COUNT(CardIdentificationList);++n) {
            begin();CardCandidatesIdx=n;CardCharacteristics.ATQA=4;CardCharacteristics.SAK=8;CardCharacteristics.UIDSize=4;
            memset(CardCharacteristics.UID,0,10);
            for(unsigned i=0;i<n;++i)CardCandidates[i]=i;
            char expected[2048]="101:OK WITH TEXT\r\n";
            if(!n)strcat(expected,"Unknown card type.\r\n");
            else if(n==1){strcat(expected,CardIdentificationList[0].Type);strcat(expected,"\r\n");}
            else {
                unsigned size=0,count=0;
                while(count<n && size+strlen(CardIdentificationList[count].Type)+4<=512){size+=strlen(CardIdentificationList[count].Type)+4;++count;}
                for(unsigned i=0;i<count;++i){strcat(expected,CardIdentificationList[i].Type);strcat(expected,i+1==count?".\r\n":" or ");}
                if(count<n)strcat(expected,"There is at least one more card type candidate, but there was not enough terminal buffer space.\r\n");
            }
            strcat(expected,"ATQA:\t0400\r\nUID:\t00000000\r\nSAK:\t08\r\n");
            Reader14443CurrentCommand=Reader14443_Identify;Reader14443AAppProcess(guarded.data,0);
            assert(!strcmp(output,expected) && !CardCandidatesIdx);
        }
    } else if(!strcmp(argv[1],"ultralight")) {
        begin();char expected[2048]="101:OK WITH TEXT\r\n";
        for(unsigned i=0;i<4;++i){uint8_t data[16];for(unsigned j=0;j<16;++j)data[j]=16*i+j;char text[33];expected_hex(text,data,16);strcat(expected,text);strcat(expected,"\r\n");}
        Reader14443CurrentCommand=Reader14443_Read_MF_Ultralight;dump();assert(!strcmp(output,expected) && replies==1);
    } else if(!strcmp(argv[1],"reentrant")) {
        begin();replace_on_output=true;ReadCount=15;Reader14443A_ReadEnd(true);
        assert(TaskPending && CommandLinePendingTaskTimeout==replacement && !strcmp(CommandLinePendingTaskTimeoutMessage,"new"));
        // Without an owner, no stale completion emits status, data or parity.
        begin();TaskPending=false;Reader14443CurrentCommand=Reader14443_Send;
        Reader14443AAppProcess(guarded.data,18);assert(!output[0] && !replies);
    } else assert(false);
    return 0;
}
'''


class Stack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        folder = pathlib.Path(cls.folder.name)
        cls.files = images()
        (folder / 'stack.c').write_text(native_source(cls.files))
        cls.binary = folder / 'stack'
        result = subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
            '-Wno-unused-parameter', '-Wno-unused-function', '-Wno-unused-variable',
            '-Wno-unused-const-variable', str(folder/'stack.c'), '-o',str(cls.binary)],
            text=True,capture_output=True,timeout=30)
        if result.returncode:
            raise AssertionError(result.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_exact_response_fields_and_bounds(self):
        self.run_case('responses')

    def test_long_accepted_send_keeps_parity_suffix(self):
        self.run_case('suffix')

    def test_hex_chunks_reserve_nul_and_keep_every_byte(self):
        self.run_case('chunks')

    def test_read_maximum_and_no_data(self):
        self.run_case('read')

    def test_uid_all_supported_lengths(self):
        self.run_case('uid')

    def test_identification_list_and_output_limit(self):
        self.run_case('identify')

    def test_ultralight_four_lines(self):
        self.run_case('ultralight')

    def test_completion_owner_before_publication(self):
        self.run_case('reentrant')

    def run_case(self, case):
        result=subprocess.run([str(self.binary),case],text=True,capture_output=True,timeout=5)
        self.assertEqual(result.returncode,0,result.stderr)


if __name__ == '__main__':
    import sys
    if '--avr-source' in sys.argv:
        from chameleon_stack_avr import measure
        pos = sys.argv.index('--avr-source')
        source = sys.argv[pos + 1]
        del sys.argv[pos:pos + 2]
        pos = sys.argv.index('--avr-arguments')
        arguments = sys.argv[pos + 1]
        del sys.argv[pos:pos + 2]
        print(json.dumps(measure(source, arguments), sort_keys=True))
    unittest.main()
