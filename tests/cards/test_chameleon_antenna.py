"""Field logging counter is sequenced and keeps the existing 15-tick cadence."""
import os
import pathlib
import subprocess
import tempfile

from test_write_mifare import images, strip_includes

external = os.environ.get('CHAMELEON_ANTENNA_SOURCE')
source = pathlib.Path(external).read_text() if external else images(('AntennaLevel.c',))['AntennaLevel.c']
source = strip_includes(source)
source = source[:source.index('\n}', source.index('void AntennaLevelTick(')) + 3]
assert '/* unavailable */' not in source
HEADER = r'''
#include <assert.h>
#include <stdint.h>
#define FIELD_MIN_RSSI 500
#define ANTENNA_LEVEL_LOG_RDRDETECT_INTERVAL 15
#define LEDHook(a,b) ((void)0)
static uint16_t rssi;
static unsigned logs,resets;
static struct {unsigned UidSize;} ActiveConfiguration;
static uint16_t AntennaLevelGet(void) {return rssi;}
static void ApplicationReset(void) {++resets;}
#define LOG_INFO_CODEC_READER_FIELD_DETECTED 1
static void LogEntry(int code,const uint8_t *data,unsigned size) {
    assert(code==1 && size==2 && data[0]==(rssi>>8) && data[1]==(rssi&255));++logs;
}
'''
CASES = r'''
int main(void) {
    for(unsigned n=1;n<=60;++n) {
        rssi=0x345;AntennaLevelTick();
        assert(AntennaLevelLogReaderDetectCount==n%15 && logs==n/15);
    }
    rssi=0;ActiveConfiguration.UidSize=7;AntennaLevelTick();assert(resets==1&&logs==4);
    ActiveConfiguration.UidSize=0;AntennaLevelTick();assert(resets==1&&logs==4);
    return 0;
}
'''
with tempfile.TemporaryDirectory() as name:
    folder = pathlib.Path(name)
    (folder / 'antenna.c').write_text(HEADER + source + CASES)
    binary = folder / 'antenna'
    subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                    str(folder / 'antenna.c'), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
print('sequenced field counter preserves field reset and 15-tick logging cadence')
