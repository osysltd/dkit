/* Private OpenSC provider_library adapter. Uses the qualified pcsc-lite headers.
 * It is never preloaded into pcscd. No card data or names are logged.
 */
#define _GNU_SOURCE
#include <winscard.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <stdlib.h>
#include <stdatomic.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define API __attribute__((visibility("default")))
#define CONTEXTS 8
#define HANDLES 16
#define INVENTORY_LIMIT 65536
static pthread_once_t once = PTHREAD_ONCE_INIT;
static pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
static char selected[1025];
static atomic_int ready;
static int report_fd = -1;
static unsigned reported;
static struct { int used; SCARDCONTEXT id; } contexts[CONTEXTS];
static struct { int used; SCARDHANDLE id; SCARDCONTEXT context; } handles[HANDLES];
static struct {
    __typeof__(&SCardEstablishContext) establish;
    __typeof__(&SCardReleaseContext) release;
    __typeof__(&SCardConnect) connect;
    __typeof__(&SCardReconnect) reconnect;
    __typeof__(&SCardDisconnect) disconnect;
    __typeof__(&SCardBeginTransaction) begin;
    __typeof__(&SCardEndTransaction) end;
    __typeof__(&SCardStatus) status;
    __typeof__(&SCardGetStatusChange) change;
    __typeof__(&SCardCancel) cancel;
    __typeof__(&SCardControl) control;
    __typeof__(&SCardTransmit) transmit;
    __typeof__(&SCardListReaders) list;
    __typeof__(&SCardGetAttrib) attribute;
} real;

static void report(unsigned flag, char value)
{
    pthread_mutex_lock(&mutex);
    if (!(reported & flag)) {
        reported |= flag;
        if (report_fd >= 0 && write(report_fd, &value, 1) != 1)
            ready = 0;
    }
    pthread_mutex_unlock(&mutex);
}

static int trusted(const char *path, struct stat *info)
{
    char absolute[PATH_MAX];
    return path && path[0] == '/' && realpath(path, absolute) && !strcmp(path, absolute) &&
        !lstat(path, info) && S_ISREG(info->st_mode) && info->st_uid == 0 && !(info->st_mode & 022);
}

static void initialize(void)
{
    const char *path = getenv("DKIT_PCSC_NATIVE"), *reader = getenv("DKIT_PCSC_READER");
    const char *descriptor = getenv("DKIT_PCSC_STATUS_FD");
    char *end = NULL;
    struct stat input, own;
    Dl_info self;
    long fd = descriptor ? strtol(descriptor, &end, 10) : -1;
    if (fd >= 3 && fd <= INT_MAX && end && !*end) {
        report_fd = (int)fd;
        if (fcntl(report_fd, F_SETFD, FD_CLOEXEC) < 0 ||
            fcntl(report_fd, F_SETFL, O_NONBLOCK) < 0)
            report_fd = -1;
    }
    if (report_fd < 0 || !reader || !*reader || strlen(reader) >= sizeof(selected) ||
            !trusted(path, &input) || !dladdr((void *)&SCardEstablishContext, &self) ||
            !self.dli_fname || stat(self.dli_fname, &own) ||
            (input.st_dev == own.st_dev && input.st_ino == own.st_ino)) {
        report(2, 'E');
        return;
    }
    void *library = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!library) { report(2, 'E'); return; }
#define BIND(field, symbol) real.field = dlsym(library, #symbol); if (!real.field || (void *)real.field == (void *)&symbol) goto failed
    BIND(establish, SCardEstablishContext);
    BIND(release, SCardReleaseContext);
    BIND(connect, SCardConnect);
    BIND(reconnect, SCardReconnect);
    BIND(disconnect, SCardDisconnect);
    BIND(begin, SCardBeginTransaction);
    BIND(end, SCardEndTransaction);
    BIND(status, SCardStatus);
    BIND(change, SCardGetStatusChange);
    BIND(cancel, SCardCancel);
    BIND(control, SCardControl);
    BIND(transmit, SCardTransmit);
    BIND(list, SCardListReaders);
    BIND(attribute, SCardGetAttrib);
#undef BIND
    strcpy(selected, reader);
    ready = 1;
    report(1, 'I');
    return;
failed:
    dlclose(library);
    report(2, 'E');
}

static int context_known(SCARDCONTEXT value)
{
    int found = 0;
    pthread_once(&once, initialize);
    pthread_mutex_lock(&mutex);
    for (unsigned i = 0; i < CONTEXTS; i++)
        if (contexts[i].used && contexts[i].id == value) found = 1;
    pthread_mutex_unlock(&mutex);
    return found;
}

static int handle_known(SCARDHANDLE value)
{
    int found = 0;
    pthread_once(&once, initialize);
    pthread_mutex_lock(&mutex);
    for (unsigned i = 0; i < HANDLES; i++)
        if (handles[i].used && handles[i].id == value) found = 1;
    pthread_mutex_unlock(&mutex);
    return found;
}

static int context_owned(SCARDCONTEXT value) { return context_known(value) && ready; }
static int handle_owned(SCARDHANDLE value) { return handle_known(value) && ready; }

API LONG SCardEstablishContext(DWORD scope, LPCVOID first, LPCVOID second, LPSCARDCONTEXT output)
{
    pthread_once(&once, initialize);
    if (!ready) return SCARD_E_NO_SERVICE;
    if (!output) return SCARD_E_INVALID_PARAMETER;
    LONG result = real.establish(scope, first, second, output);
    if (result != SCARD_S_SUCCESS) return result;
    pthread_mutex_lock(&mutex);
    for (unsigned i = 0; i < CONTEXTS; i++) {
        if (!contexts[i].used) {
            contexts[i].used = 1; contexts[i].id = *output;
            pthread_mutex_unlock(&mutex);
            return result;
        }
    }
    pthread_mutex_unlock(&mutex);
    if (real.release(*output) != SCARD_S_SUCCESS) report(4, 'C');
    return SCARD_E_NO_MEMORY;
}

API LONG SCardConnect(SCARDCONTEXT context, LPCSTR reader, DWORD mode, DWORD protocols,
                     LPSCARDHANDLE output, LPDWORD protocol)
{
    (void)mode;
    if (!context_owned(context)) return SCARD_E_INVALID_HANDLE;
    if (!reader || strcmp(reader, selected)) return SCARD_E_UNKNOWN_READER;
    if (!output || !protocol) return SCARD_E_INVALID_PARAMETER;
    LONG result = real.connect(context, reader, SCARD_SHARE_EXCLUSIVE, protocols, output, protocol);
    if (result == SCARD_E_SHARING_VIOLATION) report(8, 'B');
    if (result != SCARD_S_SUCCESS) return result;
    pthread_mutex_lock(&mutex);
    for (unsigned i = 0; i < HANDLES; i++) {
        if (!handles[i].used) {
            handles[i].used = 1; handles[i].id = *output; handles[i].context = context;
            pthread_mutex_unlock(&mutex);
            return result;
        }
    }
    pthread_mutex_unlock(&mutex);
    if (real.disconnect(*output, SCARD_LEAVE_CARD) != SCARD_S_SUCCESS) report(4, 'C');
    return SCARD_E_NO_MEMORY;
}

API LONG SCardReconnect(SCARDHANDLE card, DWORD mode, DWORD protocols, DWORD action, LPDWORD protocol)
{
    (void)mode; (void)action;
    if (!handle_owned(card)) return SCARD_E_INVALID_HANDLE;
    LONG result = real.reconnect(card, SCARD_SHARE_EXCLUSIVE, protocols, SCARD_LEAVE_CARD, protocol);
    if (result == SCARD_E_SHARING_VIOLATION) report(8, 'B');
    return result;
}

API LONG SCardDisconnect(SCARDHANDLE card, DWORD action)
{
    (void)action;
    if (!handle_known(card)) return SCARD_E_INVALID_HANDLE;
    LONG result = real.disconnect(card, SCARD_LEAVE_CARD);
    if (result != SCARD_S_SUCCESS) { report(4, 'C'); return result; }
    pthread_mutex_lock(&mutex);
    for (unsigned i = 0; i < HANDLES; i++)
        if (handles[i].used && handles[i].id == card) handles[i].used = 0;
    pthread_mutex_unlock(&mutex);
    return result;
}

API LONG SCardReleaseContext(SCARDCONTEXT context)
{
    SCARDHANDLE remaining[HANDLES];
    unsigned count = 0;
    LONG first = SCARD_S_SUCCESS;
    if (!context_known(context)) return SCARD_E_INVALID_HANDLE;
    pthread_mutex_lock(&mutex);
    for (unsigned i = 0; i < HANDLES; i++)
        if (handles[i].used && handles[i].context == context) remaining[count++] = handles[i].id;
    pthread_mutex_unlock(&mutex);
    for (unsigned i = 0; i < count; i++) {
        LONG result = SCardDisconnect(remaining[i], SCARD_LEAVE_CARD);
        if (result != SCARD_S_SUCCESS && first == SCARD_S_SUCCESS) first = result;
    }
    LONG result = real.release(context);
    if (result != SCARD_S_SUCCESS) { report(4, 'C'); return result; }
    pthread_mutex_lock(&mutex);
    for (unsigned i = 0; i < CONTEXTS; i++)
        if (contexts[i].used && contexts[i].id == context) contexts[i].used = 0;
    for (unsigned i = 0; i < HANDLES; i++)
        if (handles[i].used && handles[i].context == context) handles[i].used = 0;
    pthread_mutex_unlock(&mutex);
    return first;
}

API LONG SCardListReaders(SCARDCONTEXT context, LPCSTR groups, LPSTR readers, LPDWORD length)
{
    DWORD available = 0;
    if (!context_owned(context)) return SCARD_E_INVALID_HANDLE;
    if (!length || *length == SCARD_AUTOALLOCATE) return SCARD_E_INVALID_PARAMETER;
    LONG result = real.list(context, groups, NULL, &available);
    if (result != SCARD_S_SUCCESS) return result;
    if (available < 2 || available > INVENTORY_LIMIT) return SCARD_E_INVALID_VALUE;
    char *all = calloc(available + 1, 1);
    if (!all) return SCARD_E_NO_MEMORY;
    DWORD count = available;
    result = real.list(context, groups, all, &count);
    int found = 0;
    if (result == SCARD_S_SUCCESS && count <= available) {
        for (size_t offset = 0; offset < count && all[offset];) {
            size_t size = strnlen(all + offset, count - offset);
            if (size == count - offset) { result = SCARD_E_INVALID_VALUE; break; }
            if (!strcmp(all + offset, selected)) found++;
            offset += size + 1;
        }
    } else if (result == SCARD_S_SUCCESS) result = SCARD_E_INVALID_VALUE;
    free(all);
    if (result != SCARD_S_SUCCESS) return result;
    if (found != 1) { *length = 0; return SCARD_E_NO_READERS_AVAILABLE; }
    DWORD required = strlen(selected) + 2, supplied = *length;
    *length = required;
    if (!readers) return SCARD_S_SUCCESS;
    if (supplied < required) return SCARD_E_INSUFFICIENT_BUFFER;
    memcpy(readers, selected, required - 1);
    readers[required - 1] = 0;
    return SCARD_S_SUCCESS;
}

API LONG SCardGetStatusChange(SCARDCONTEXT context, DWORD timeout, LPSCARD_READERSTATE states, DWORD count)
{
    if (!context_owned(context)) return SCARD_E_INVALID_HANDLE;
    if (!states || count > 2) return SCARD_E_INVALID_PARAMETER;
    for (DWORD i = 0; i < count; i++)
        if (!states[i].szReader || (strcmp(states[i].szReader, selected) &&
                strcmp(states[i].szReader, "\\\\?PnP?\\Notification"))) return SCARD_E_UNKNOWN_READER;
    return real.change(context, timeout, states, count);
}

API LONG SCardCancel(SCARDCONTEXT context)
{
    return context_known(context) ? real.cancel(context) : SCARD_E_INVALID_HANDLE;
}

API LONG SCardBeginTransaction(SCARDHANDLE card)
{
    return handle_owned(card) ? real.begin(card) : SCARD_E_INVALID_HANDLE;
}

API LONG SCardEndTransaction(SCARDHANDLE card, DWORD action)
{
    (void)action;
    if (!handle_known(card)) return SCARD_E_INVALID_HANDLE;
    LONG result = real.end(card, SCARD_LEAVE_CARD);
    if (result != SCARD_S_SUCCESS) report(4, 'C');
    return result;
}

API LONG SCardStatus(SCARDHANDLE card, LPSTR names, LPDWORD length, LPDWORD state,
                    LPDWORD protocol, LPBYTE atr, LPDWORD atr_length)
{
    return handle_owned(card) ? real.status(card, names, length, state, protocol, atr, atr_length) : SCARD_E_INVALID_HANDLE;
}

API LONG SCardControl(SCARDHANDLE card, DWORD code, LPCVOID input, DWORD length,
                     LPVOID output, DWORD capacity, LPDWORD used)
{
    return handle_owned(card) ? real.control(card, code, input, length, output, capacity, used) : SCARD_E_INVALID_HANDLE;
}

API LONG SCardTransmit(SCARDHANDLE card, const SCARD_IO_REQUEST *send, LPCBYTE input, DWORD length,
                      SCARD_IO_REQUEST *receive, LPBYTE output, LPDWORD capacity)
{
    return handle_owned(card) ? real.transmit(card, send, input, length, receive, output, capacity) : SCARD_E_INVALID_HANDLE;
}

API LONG SCardGetAttrib(SCARDHANDLE card, DWORD attribute, LPBYTE value, LPDWORD length)
{
    return handle_owned(card) ? real.attribute(card, attribute, value, length) : SCARD_E_INVALID_HANDLE;
}

__attribute__((destructor)) static void finish(void)
{
    SCARDCONTEXT remaining[CONTEXTS];
    unsigned count = 0;
    if (!(reported & 1)) return;
    pthread_mutex_lock(&mutex);
    for (unsigned i = 0; i < CONTEXTS; i++)
        if (contexts[i].used) remaining[count++] = contexts[i].id;
    pthread_mutex_unlock(&mutex);
    for (unsigned i = 0; i < count; i++)
        if (SCardReleaseContext(remaining[i]) != SCARD_S_SUCCESS) report(4, 'C');
    int empty = 1;
    pthread_mutex_lock(&mutex);
    for (unsigned i = 0; i < CONTEXTS; i++) if (contexts[i].used) empty = 0;
    for (unsigned i = 0; i < HANDLES; i++) if (handles[i].used) empty = 0;
    pthread_mutex_unlock(&mutex);
    if (empty) report(16, 'F');
}
