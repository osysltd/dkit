/* smart-card.so: preloaded into pcscd on the Volla Phone X23, see setup() in smart-card.sh.
 *
 * libusb splits a bulk read of more than 16384 bytes into several requests. With the
 * phone's USB host driver a short answer to such a read is lost and the read hangs.
 * libccid asks for about 64 KB when it waits for a smart card, so every card seemed
 * to be silent. One request of 16384 bytes works, and a bulk read may return less
 * than was asked for, so capping the length is enough.
 *
 * Built on a PC, no toolchain is needed on the phone:
 *   clang --target=aarch64-linux-gnu -O2 -Wall -fPIC -fvisibility=hidden -shared -nostdlib \
 *     -fuse-ld=lld -Wl,-z,now,-s,-soname,dkit-usb-read-cap.so -o smart-card.so smart-card.c
 */
#define RTLD_LAZY 1
#define CAP 16384
extern void *dlopen(const char *, int);
extern void *dlsym(void *, const char *);
typedef int (*bulk)(void *, unsigned char, unsigned char *, int, int *, unsigned int);

__attribute__((visibility("default")))
int libusb_bulk_transfer(void *dev, unsigned char ep, unsigned char *data, int len, int *done, unsigned int ms)
{
	static bulk real;

	/* Not RTLD_NEXT: pcscd loads libusb later, with its reader driver. */
	if (!real) {
		void *lib = dlopen("libusb-1.0.so.0", RTLD_LAZY);

		if (lib)
			real = (bulk)dlsym(lib, "libusb_bulk_transfer");
	}
	if (!real)
		return -99; /* LIBUSB_ERROR_OTHER */
	if ((ep & 0x80) && len > CAP)
		len = CAP;
	return real(dev, ep, data, len, done, ms);
}
