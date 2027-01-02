"""Independent strict lock/queue fixtures for the actual enqueue function."""
HEAD = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef uint8_t u8;
typedef unsigned gfp_t;
#define IS_ENABLED(x) (x)
#ifndef CONFIG_MTK_MUSB_QMU_SUPPORT
#define CONFIG_MTK_MUSB_QMU_SUPPORT 1
#endif
#define current get_current()
#define DBG(...) ((void)0)
#define GFP_ATOMIC 0
#define USB_DIR_IN 128
#define USB_ENDPOINT_DIR_MASK 128
#define USB_ENDPOINT_XFER_CONTROL 0
#define USB_ENDPOINT_XFER_ISOC 1
#define USB_ENDPOINT_XFER_BULK 2
#define USB_ENDPOINT_XFER_INT 3
#define USB_SPEED_LOW 1
#define USB_SPEED_FULL 2
#define URB_DMA_MAP_SINGLE 0x10000
#define fallthrough ((void)0)
#define min_t(t,a,b) ((t)(a)<(t)(b)?(t)(a):(t)(b))
#define max_t(t,a,b) ((t)(a)>(t)(b)?(t)(a):(t)(b))
struct list_head { struct list_head *next,*prev; };
static void init_list(struct list_head *p) { p->next=p->prev=p; }
#define INIT_LIST_HEAD(p) init_list(p)
static int list_empty(struct list_head *p) { return p->next==p; }
static void append(struct list_head *p,struct list_head *h) {
    p->prev=h->prev;p->next=h;h->prev->next=p;h->prev=p;
}
static void list_del(struct list_head *p) { p->prev->next=p->next;p->next->prev=p->prev; }
struct model_lock { bool held;unsigned acquires,releases; };
struct usb_endpoint_descriptor { int bEndpointAddress,bmAttributes,wMaxPacketSize,bInterval; };
struct usb_host_endpoint { struct usb_endpoint_descriptor desc;struct list_head urb_list;void *hcpriv; };
struct usb_device;
struct usb_tt { struct usb_device *hub;bool multi; };
struct usb_device { int devnum,speed,ttport;struct usb_device *parent;struct usb_tt *tt; };
struct urb {
    struct usb_host_endpoint *ep;struct usb_device *dev;void *hcpriv;
    int pipe,transfer_flags,transfer_buffer_length;struct list_head urb_list;
};
struct musb_qh;
struct musb_hw_ep { struct musb_qh *in_qh,*out_qh; };
struct musb_qh {
    struct usb_host_endpoint *hep;struct usb_device *dev;struct musb_hw_ep *hw_ep;
    struct list_head ring;unsigned users;bool retired;
    int is_ready,maxpacket,type,hb_mult,epnum,addr_reg,type_reg,intv_reg,h_addr_reg,h_port_reg,is_use_qmu;
};
struct musb { struct model_lock lock;bool is_active,is_multipoint,hb_iso_rx,hb_iso_tx; };
struct usb_hcd { struct musb *musb;struct { struct usb_device *root_hub; } self; };
static struct musb controller;
static struct musb_hw_ep hardware;
static unsigned allocated,freed,links,unlinks,schedules,kicks;
static int which,direction,multiplier,mtk_host_qmu_concurrent=1,mtk_host_qmu_pipe_msk=15;
static void lock_acquire(struct model_lock *p) {
    assert(!p->held);p->held=true;p->acquires++;
}
static void lock_release(struct model_lock *p) {
    assert(p->held);p->held=false;p->releases++;
}
#define spin_lock_irqsave(p,f) do { (f)=42;lock_acquire(p); } while(0)
#define spin_unlock_irqrestore(p,f) do { assert((f)==42);lock_release(p); } while(0)
static struct musb *hcd_to_musb(struct usb_hcd *h) { return h->musb; }
#define is_host_active(m) 1
#define usb_pipein(p) ((p)&128)
#define usb_pipeout(p) (!usb_pipein(p))
#define usb_pipecontrol(p) (((p)&3)==0)
#define usb_pipetype(p) ((p)&3)
#define usb_pipedevice(p) 1
static int usb_endpoint_num(struct usb_endpoint_descriptor *d) { return d->bEndpointAddress&15; }
static int usb_endpoint_type(struct usb_endpoint_descriptor *d) { return d->bmAttributes&3; }
static int usb_endpoint_maxp(struct usb_endpoint_descriptor *d) { return d->wMaxPacketSize&0x7ff; }
static int usb_endpoint_maxp_mult(struct usb_endpoint_descriptor *d) { return ((d->wMaxPacketSize>>11)&3)+1; }
static int usb_hcd_link_urb_to_ep(struct usb_hcd *h,struct urb *u) {
    (void)h;assert(controller.lock.held);if(which==5)return -EPIPE;
    append(&u->urb_list,&u->ep->urb_list);links++;return 0;
}
static void usb_hcd_unlink_urb_from_ep(struct usb_hcd *h,struct urb *u) {
    (void)h;assert(controller.lock.held);assert(!list_empty(&u->ep->urb_list));
    list_del(&u->urb_list);unlinks++;
}
static void *kzalloc(size_t n,gfp_t mode) {
    (void)mode;assert(controller.lock.held);if(which==4)return NULL;
    void *p=calloc(1,n);assert(p);allocated++;return p;
}
static void kfree(void *p) { assert(controller.lock.held);assert(p);freed++;free(p); }
static struct urb *next_urb(struct musb_qh *q) {
    if(list_empty(&q->hep->urb_list))return NULL;
    return (struct urb *)((char *)q->hep->urb_list.next - offsetof(struct urb,urb_list));
}
static void musb_host_active_dev_add(unsigned d) { (void)d;assert(controller.lock.held); }
static void mtk_kick_CmdQ(struct musb *m,int d,struct musb_qh *q,struct urb *u) {
    (void)m;(void)d;(void)q;(void)u;assert(controller.lock.held);kicks++;
}
static int musb_schedule(struct musb *m,struct musb_qh *q,int d) {
    (void)m;assert(controller.lock.held);schedules++;
    if(which==7)return -ENOSPC;
    q->hw_ep=&hardware;q->hep->hcpriv=q;
    if(d)hardware.in_qh=q;else hardware.out_qh=q;return 0;
}
'''

TAIL = r'''
int main(int argc,char **argv) {
    assert(argc==4);which=atoi(argv[1]);direction=atoi(argv[2]);multiplier=atoi(argv[3]);
    assert(direction==0||direction==128);assert(multiplier>=1&&multiplier<=3);
    struct usb_host_endpoint hep={0};init_list(&hep.urb_list);
    hep.desc.bEndpointAddress=1|direction;hep.desc.bmAttributes=which==3?USB_ENDPOINT_XFER_BULK:USB_ENDPOINT_XFER_ISOC;
    hep.desc.wMaxPacketSize=64|((multiplier-1)<<11);hep.desc.bInterval=1;
    struct usb_device dev={.devnum=1,.speed=3};
    struct urb urb={.ep=&hep,.dev=&dev,.pipe=direction|hep.desc.bmAttributes};init_list(&urb.urb_list);
    struct usb_hcd hcd={.musb=&controller};controller.is_active=which!=6;
    controller.hb_iso_rx=controller.hb_iso_tx=which==1;
    struct musb_qh *existing=NULL;
    if(which==8) {
        existing=calloc(1,sizeof(*existing));assert(existing);allocated++;
        existing->hep=&hep;existing->hw_ep=&hardware;existing->is_use_qmu=1;
        hep.hcpriv=existing;if(direction)hardware.in_qh=existing;else hardware.out_qh=existing;
    }
    int ret=musb_urb_enqueue(&hcd,&urb,GFP_ATOMIC);
    assert(!controller.lock.held);assert(controller.lock.acquires==controller.lock.releases);
    unsigned expected_locks=which==6?0:1;
#if !FIXED_ENQUEUE
    if(which==7)expected_locks=2;
#endif
    assert(controller.lock.acquires==expected_locks);
    int expected=which==0?-EMSGSIZE:which==4?-ENOMEM:which==5?-EPIPE:which==6?-ENODEV:which==7?-ENOSPC:0;
    assert(ret==expected);
    if(expected) {
        assert(hep.hcpriv==NULL);assert(list_empty(&hep.urb_list));
        assert(hardware.in_qh==NULL&&hardware.out_qh==NULL);
        assert(allocated==freed);assert(unlinks==(unsigned)(which==0||which==4||which==7));
        assert(schedules==(unsigned)(which==7));
    } else {
        struct musb_qh *q=hep.hcpriv;assert(q&&urb.hcpriv==q);
        assert(allocated==1&&freed==0&&links==1&&unlinks==0);
        assert(schedules==(unsigned)(which!=8));
        assert(kicks==(unsigned)(which==8&&CONFIG_MTK_MUSB_QMU_SUPPORT));
        if(which==8)assert(q==existing);
        if(which!=8)assert(q->hb_mult==(which==3?0:multiplier));
        assert(!list_empty(&hep.urb_list));
        lock_acquire(&controller.lock);usb_hcd_unlink_urb_from_ep(&hcd,&urb);
#if HAS_D31
        musb_qh_retire(q);
#else
        hep.hcpriv=NULL;hardware.in_qh=hardware.out_qh=NULL;kfree(q);
#endif
        lock_release(&controller.lock);assert(allocated==freed);
    }
    assert(controller.lock.acquires==controller.lock.releases);puts("PASS");return 0;
}
'''
