"""Exercise the native provider with an inert PC/SC library, never pcscd."""
import ctypes as C
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HEADERS = os.environ.get('DKIT_PCSC_HEADERS', '/root/x23/pcsc-provider-inputs/headers/usr/include/PCSC')
FIXTURE = r'''
#include <winscard.h>
#include <stdlib.h>
#include <string.h>
static unsigned values[32], count;
unsigned fixture(unsigned n) { return n == 99 ? count : values[n]; }
LONG SCardEstablishContext(DWORD s,LPCVOID a,LPCVOID b,LPSCARDCONTEXT c) { *c=12; return 0; }
LONG SCardReleaseContext(SCARDCONTEXT c) { values[count++]=400; return 0; }
LONG SCardConnect(SCARDCONTEXT c,LPCSTR n,DWORD m,DWORD p,LPSCARDHANDLE h,LPDWORD a) {
 values[count++]=100+m; *h=34; *a=2; return getenv("FIXTURE_BUSY") ? SCARD_E_SHARING_VIOLATION : 0; }
LONG SCardReconnect(SCARDHANDLE h,DWORD m,DWORD p,DWORD a,LPDWORD o) { values[count++]=200+m*10+a; *o=2; return 0; }
LONG SCardDisconnect(SCARDHANDLE h,DWORD a) { values[count++]=300+a; return getenv("FIXTURE_CLEANUP") ? SCARD_F_COMM_ERROR : 0; }
LONG SCardBeginTransaction(SCARDHANDLE h) { return 0; }
LONG SCardEndTransaction(SCARDHANDLE h,DWORD a) { values[count++]=500+a; return 0; }
LONG SCardStatus(SCARDHANDLE h,LPSTR n,LPDWORD l,LPDWORD s,LPDWORD p,LPBYTE a,LPDWORD z) { return SCARD_E_UNSUPPORTED_FEATURE; }
LONG SCardGetStatusChange(SCARDCONTEXT c,DWORD t,LPSCARD_READERSTATE s,DWORD n) {
 for (DWORD i=0;i<n;i++) { s[i].dwEventState=SCARD_STATE_EMPTY; s[i].cbAtr=0; } return 0; }
LONG SCardCancel(SCARDCONTEXT c) { return 0; }
LONG SCardControl(SCARDHANDLE h,DWORD c,LPCVOID b,DWORD n,LPVOID o,DWORD z,LPDWORD l) { *l=0; return 0; }
LONG SCardTransmit(SCARDHANDLE h,const SCARD_IO_REQUEST *s,LPCBYTE b,DWORD n,SCARD_IO_REQUEST *r,LPBYTE o,LPDWORD z) { return 0; }
LONG SCardListReaders(SCARDCONTEXT c,LPCSTR g,LPSTR r,LPDWORD n) {
 static const char names[]="other\0selected\0"; if (!r) { *n=sizeof(names); return 0; }
 if (*n<sizeof(names)) { *n=sizeof(names); return SCARD_E_INSUFFICIENT_BUFFER; }
 memcpy(r,names,sizeof(names)); *n=sizeof(names); return 0; }
LONG SCardGetAttrib(SCARDHANDLE h,DWORD a,LPBYTE b,LPDWORD n) { return SCARD_E_UNSUPPORTED_FEATURE; }
'''


class Provider(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.getuid() != 0:
            raise unittest.SkipTest('inert trusted-provider fixture requires root-owned library files')
        prepared = os.environ.get('DKIT_PCSC_FIXTURES')
        if prepared:
            cls.folder = Path(prepared)
            cls.native, cls.adapter = cls.folder / 'native.so', cls.folder / 'provider.so'
            if not cls.native.is_file() or not cls.adapter.is_file():
                raise ValueError('incomplete prepared native fixtures')
            return
        if not shutil.which('cc') or not (Path(HEADERS) / 'winscard.h').is_file():
            raise unittest.SkipTest('native compiler and qualified PCSC headers required')
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.folder = Path(cls.temp.name)
        (cls.folder / 'fixture.c').write_text(FIXTURE)
        cls.native = cls.folder / 'native.so'
        cls.adapter = cls.folder / 'provider.so'
        for source, target in ((cls.folder / 'fixture.c', cls.native),
                               (ROOT / 'tools/lib/cards/pcsc_provider.c', cls.adapter)):
            subprocess.run(['cc', '-shared', '-fPIC', '-pthread', '-Wall', '-Wextra', '-I' + HEADERS,
                            '-Wl,-Bsymbolic-functions', str(source), '-o', str(target), '-ldl'], check=True, capture_output=True)
        cls.native.chmod(0o644)
        cls.adapter.chmod(0o644)

    def scenario(self, body, **environment):
        # A fresh process gives each run an independent pthread_once/provider state.
        prefix = '''import ctypes as C, os
native=C.CDLL(os.environ['DKIT_PCSC_NATIVE'])
native.fixture.argtypes=[C.c_uint]; native.fixture.restype=C.c_uint
lib=C.CDLL(os.environ['TEST_ADAPTER'])
for name in ('SCardEstablishContext','SCardConnect','SCardReconnect','SCardDisconnect','SCardReleaseContext','SCardListReaders','SCardEndTransaction'):
 getattr(lib,name).restype=C.c_long
c=C.c_long(); h=C.c_long(); p=C.c_ulong()
assert lib.SCardEstablishContext(0,None,None,C.byref(c))==0
'''
        read, write = os.pipe()
        try:
            env = dict(os.environ, DKIT_PCSC_NATIVE=str(self.native), DKIT_PCSC_READER='selected',
                       DKIT_PCSC_STATUS_FD=str(write), TEST_ADAPTER=str(self.adapter), **environment)
            if os.environ.get('DKIT_TEST_PROVIDER_BASELINE'):
                env['TEST_ADAPTER'] = str(self.native)
            result = subprocess.run([sys.executable, '-c', prefix + body], env=env,
                                    pass_fds=(write,), capture_output=True, timeout=10)
        finally:
            os.close(write)
        try:
            status = os.read(read, 128)
        finally:
            os.close(read)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        return status

    def test_preliminary_shared_and_direct_connections_are_exclusive(self):
        status = self.scenario('''
for mode in (2,3):
 assert lib.SCardConnect(c,b'selected',mode,3,C.byref(h),C.byref(p))==0
 assert lib.SCardDisconnect(h,2)==0
assert native.fixture(0)==101
assert native.fixture(1)==300
assert native.fixture(2)==101
assert native.fixture(3)==300
assert lib.SCardReleaseContext(c)==0
''')
        self.assertEqual(status, b'IF')

    def test_reconnect_transaction_and_orphan_cleanup_leave_card(self):
        status = self.scenario('''
assert lib.SCardConnect(c,b'selected',2,3,C.byref(h),C.byref(p))==0
assert lib.SCardReconnect(h,2,3,2,C.byref(p))==0
assert lib.SCardEndTransaction(h,2)==0
assert lib.SCardReleaseContext(c)==0
assert [native.fixture(i) for i in range(5)]==[101,210,500,300,400]
''')
        self.assertEqual(status, b'IF')

    def test_other_reader_is_never_opened_and_inventory_is_filtered(self):
        self.scenario('''
assert lib.SCardConnect(c,b'other',2,3,C.byref(h),C.byref(p))!=0
assert native.fixture(99)==0
length=C.c_ulong(0)
assert lib.SCardListReaders(c,None,None,C.byref(length))==0
assert length.value==10
buffer=C.create_string_buffer(length.value)
assert lib.SCardListReaders(c,None,buffer,C.byref(length))==0
assert buffer.raw==b'selected\\0\\0'
assert lib.SCardReleaseContext(c)==0
''')

    def test_busy_is_reported_without_retry(self):
        status = self.scenario('''
assert lib.SCardConnect(c,b'selected',2,3,C.byref(h),C.byref(p))!=0
assert native.fixture(99)==1
assert lib.SCardReleaseContext(c)==0
''', FIXTURE_BUSY='1')
        self.assertEqual(status, b'IBF')

    def test_cleanup_error_survives_context_release(self):
        status = self.scenario('''
assert lib.SCardConnect(c,b'selected',2,3,C.byref(h),C.byref(p))==0
assert lib.SCardReleaseContext(c)!=0
assert [native.fixture(i) for i in range(3)]==[101,300,400]
''', FIXTURE_CLEANUP='1')
        self.assertEqual(status, b'ICF')

    def test_broken_status_channel_still_allows_owned_cleanup(self):
        status = self.scenario('''
assert lib.SCardConnect(c,b'selected',2,3,C.byref(h),C.byref(p))==0
os.close(int(os.environ['DKIT_PCSC_STATUS_FD']))
os.environ['FIXTURE_CLEANUP']='1'
assert lib.SCardDisconnect(h,0)!=0
del os.environ['FIXTURE_CLEANUP']
assert lib.SCardReleaseContext(c)==0
assert [native.fixture(i) for i in range(4)]==[101,300,300,400]
''')
        self.assertEqual(status, b'I', 'broken channel must not claim finalized cleanup')

    def test_normal_exit_finalizes_orphan_context_and_handle(self):
        status = self.scenario('''
assert lib.SCardConnect(c,b'selected',2,3,C.byref(h),C.byref(p))==0
''')
        self.assertEqual(status, b'IF')


if __name__ == '__main__':
    unittest.main()
