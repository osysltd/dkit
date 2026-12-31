"""Exact card names and ATS predicate across every static identification record."""
import pathlib
import os
import re
import subprocess
import tempfile

from test_write_mifare import images

source=images(('Application/Reader14443A.c',))['Application/Reader14443A.c']
if os.environ.get('CHAMELEON_IDENTIFICATION_SOURCE'):
    source=pathlib.Path(os.environ['CHAMELEON_IDENTIFICATION_SOURCE']).read_text()
begin=source.index('typedef enum {\n    CardType_NXP_MIFARE_Mini')
end=source.index('static CardType CardCandidates',begin)
table=source[begin:end]
predicate=re.search(r'if \(!card\.ATSRelevant[^\n]+',source)[0]
HEADER=r'''
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#define PROGMEM
#define memcpy_P memcpy
#define memcmp_P memcmp
#define pgm_read_ptr(p) (*(p))
#define ARRAY_COUNT(x) (sizeof(x)/sizeof(*(x)))
'''
CASES=r'''
static bool matches(unsigned index,uint8_t *Buffer){
    CardIdentificationType card;memcpy_P(&card,&CardIdentificationList[index],sizeof(card));
    PREDICATE return true;
    return false;
}
int main(void){
    static const char *names[]={"MIFARE Mini","MIFARE Classic 1k","MIFARE Classic 4k","MIFARE Ultralight",
        "MIFARE DESFire","MIFARE DESFire EV1","JCOP31","JCOP31 v2.4.1","JCOP41 v2.2","JCOP41 v2.3.1",
        "MIFARE Classic 1k","MPCOS","Jewel","MIFARE Classic 4k - emulated (6212 Classic)","MIFARE Classic 4k - emulated (6131 NFC)"};
    static const uint8_t ats[][13]={
        {0x38,0x77,0xb1,0x4a,0x43,0x4f,0x50,0x33,0x31},
        {0x78,0x77,0xb1,0x02,0x4a,0x43,0x4f,0x50,0x76,0x32,0x34,0x31},
        {0x38,0x33,0xb1,0x4a,0x43,0x4f,0x50,0x34,0x31,0x56,0x32,0x32},
        {0x38,0x33,0xb1,0x4a,0x43,0x4f,0x50,0x34,0x31,0x56,0x32,0x33,0x31}};
    static const uint8_t sizes[]={9,12,12,13};
    assert(ARRAY_COUNT(names)==ARRAY_COUNT(CardIdentificationList));
    for(unsigned i=0;i<ARRAY_COUNT(names);++i){
        assert(!strcmp(names[i],CardIdentificationList[i].Type));uint8_t Buffer[20]={0};
        if(i>=6&&i<=9){
            unsigned n=i-6;Buffer[0]=sizes[n]+1;memcpy(Buffer+1,ats[n],sizes[n]);assert(matches(i,Buffer));
            for(unsigned byte=0;byte<sizes[n];++byte){Buffer[1+byte]^=1;assert(!matches(i,Buffer));Buffer[1+byte]^=1;}
            Buffer[0]--;assert(!matches(i,Buffer));
        }else assert(matches(i,Buffer));
    }
    return 0;
}
'''.replace('PREDICATE',predicate)
with tempfile.TemporaryDirectory() as name:
    folder=pathlib.Path(name);(folder/'identification.c').write_text(HEADER+table+CASES)
    subprocess.run(['cc','-std=gnu99','-Wall','-Wextra','-Werror',str(folder/'identification.c'),'-o',str(folder/'check')],check=True)
    subprocess.run([str(folder/'check')],check=True)
print('all 15 names and ATS matching, rejection and ignored-ATS cases preserved')
