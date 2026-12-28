# rt2x00 for the USB chips RT2870 to RT5572. The kernel builds it as four
# modules, here they are linked into one.
obj-m := rt2800usb.o
rt2800usb-y := rt2x00dev.o rt2x00mac.o rt2x00config.o rt2x00queue.o rt2x00link.o \
	rt2x00crypto.o rt2x00firmware.o rt2x00usb.o rt2800lib.o rt2800usb_main.o

ccflags-y := -DCONFIG_RT2X00_LIB_CRYPTO=1 -DCONFIG_RT2X00_LIB_FIRMWARE=1 \
	-DCONFIG_RT2800USB_RT33XX=1 -DCONFIG_RT2800USB_RT35XX=1 \
	-DCONFIG_RT2800USB_RT3573=1 -DCONFIG_RT2800USB_RT53XX=1 \
	-DCONFIG_RT2800USB_RT55XX=1
