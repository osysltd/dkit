"""Independent inert C fixtures for vendor USB20 QH lifetime source models."""

HEAD = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint64_t u64;
typedef uint8_t u8;
#define IS_ENABLED(x) (x)
#ifndef CONFIG_MTK_MUSB_QMU_SUPPORT
#define CONFIG_MTK_MUSB_QMU_SUPPORT 1
#endif
#define __releases(x)
#define __acquires(x)
#define DBG(...) ((void)0)
#define pr_debug(...) ((void)0)
#define DEFINE_RATELIMIT_STATE(name, a, b) int name
#define __ratelimit(x) 0
#define HZ 100
#define USB_DIR_IN 128
#define USB_ENDPOINT_XFER_CONTROL 0
#define USB_ENDPOINT_XFER_ISOC 1
#define USB_ENDPOINT_XFER_BULK 2
#define USB_ENDPOINT_XFER_INT 3
#define QH_FREE_RESCUE_INTERRUPT 0
#define QH_FREE_RESCUE_EP_DISABLE 1
struct list_head { struct list_head *next, *prev; };
static void init_list(struct list_head *p) { p->next=p->prev=p; }
static int list_empty(struct list_head *p) { return p->next==p; }
static void list_del(struct list_head *p) {
    p->prev->next=p->next; p->next->prev=p->prev;
}
static void list_add(struct list_head *p, struct list_head *head) {
    p->prev=head; p->next=head->next; head->next->prev=p; head->next=p;
}
struct usb_endpoint_descriptor { int bEndpointAddress; };
struct usb_host_endpoint {
    struct usb_endpoint_descriptor desc;
    struct list_head urb_list;
    void *hcpriv;
};
struct usb_iso_packet_descriptor { int actual_length,status; };
struct urb { int status,error_count,unlinked,pipe,actual_length,transfer_buffer_length,number_of_packets; void *hcpriv; struct usb_host_endpoint *ep; struct usb_iso_packet_descriptor *iso_frame_desc; struct list_head urb_list; };
struct musb_qh;
struct musb_hw_ep {
    struct musb_qh *in_qh, *out_qh;
    int is_shared_fifo, epnum, rx_reinit, tx_reinit; struct musb *musb; void *regs;
    void *rx_channel, *tx_channel;
};
struct musb_qh {
    struct musb_hw_ep *hw_ep;
    struct usb_host_endpoint *hep;
    struct list_head ring;
    int is_ready, type, is_use_qmu, mux; unsigned users; bool retired; unsigned iso_idx,offset;
};
struct dma_channel { int status,actual_len; };
struct dma_controller { void (*channel_release)(void *); int (*channel_abort)(struct dma_channel *); };
struct musb {
    pthread_mutex_t lock;
    struct dma_controller *dma_controller;
    struct musb_hw_ep *endpoints; void *mregs;
};
struct usb_hcd { struct musb *musb; };
static struct usb_hcd hcd;
static struct usb_host_endpoint pre_hep;
static struct musb *hcd_to_musb(struct usb_hcd *h) { return h->musb; }
static struct usb_hcd *musb_to_hcd(struct musb *m) { (void)m; return &hcd; }
static void spin_lock(pthread_mutex_t *p) { assert(pthread_mutex_lock(p)==0); }
static void spin_unlock(pthread_mutex_t *p) { assert(pthread_mutex_unlock(p)==0); }
#define spin_lock_irqsave(p, flags) do { (flags)=0; spin_lock(p); } while (0)
#define spin_unlock_irqrestore(p, flags) do { (void)(flags); spin_unlock(p); } while (0)
static int usb_endpoint_num(struct usb_endpoint_descriptor *d) { return d->bEndpointAddress&15; }
static void assert_live_qh(struct musb_qh *q);
static struct urb *next_urb(struct musb_qh *q) {
    if(!q) return NULL; assert_live_qh(q); if(list_empty(&q->hep->urb_list)) return NULL; return (struct urb *)((char *)q->hep->urb_list.next - offsetof(struct urb,urb_list));
}
static void unexpected(void) { fputs("unexpected fixture path\n", stderr); abort(); }
static struct musb_qh *first_qh(struct list_head *p) { (void)p; unexpected(); return NULL; }
static int musb_host_dynamic_fifo, mtk_host_qmu_concurrent=1;
static unsigned freed, kicked;
static void model_free(void *p);
static void kfree(void *p) { freed++; model_free(p); }
static void musb_save_toggle(struct musb_qh *q,int d,struct urb *u) { (void)q;(void)d;(void)u; }
static void musb_host_free_ep_fifo(struct musb *m,struct musb_qh *q,int d) { (void)m;(void)q;(void)d; unexpected(); }
static void mtk_disable_q(struct musb *m,int e,int d) { (void)m;(void)e;(void)d; }
static void mtk_kick_CmdQ(struct musb *m,int d,struct musb_qh *q,struct urb *u) { (void)m;(void)d;(void)q;(void)u; kicked++; }
static void musb_start_urb(struct musb *m,int d,struct musb_qh *q) { (void)m;(void)d;(void)q; kicked++; }
static void trace_musb_host_urb_giveback(struct urb *u) { (void)u; }
static void usb_hcd_unlink_urb_from_ep(struct usb_hcd *h,struct urb *u) { (void)h; list_del(&u->urb_list); }
static void usb_hcd_giveback_urb(struct usb_hcd *,struct urb *,int);

#define dump_stack() unexpected()
#define musb_bug() unexpected()

typedef uint16_t u16;
typedef uint32_t u32;
typedef uintptr_t dma_addr_t;
#define __iomem
#define current get_current()
#define USB_DIR_OUT 0
#define unlikely(x) (x)
#define DBG_LIMIT(...) ((void)0)
#define QMU_INFO(...) ((void)0)
#define QMU_ERR(...) ((void)0)
#define QMU_WARN(...) ((void)0)
#define pr_notice(...) ((void)0)
#define MUSB_TXCSR 0
#define MUSB_TXCSR_AUTOSET 1
#define MUSB_TXCSR_DMAENAB 2
#define MUSB_TXCSR_H_RXSTALL 4
#define MUSB_TXCSR_H_NAKTIMEOUT 8
#define MUSB_TXCSR_H_ERROR 16
#define MUSB_TXCSR_TXPKTRDY 32
#define QMU_RX_SPLIT_THRE 4096
#define RXQ 0
#define TXQ 1
#define usb_pipein(p) ((p)&USB_DIR_IN)
#define usb_pipeout(p) (!usb_pipein(p))
#define usb_pipebulk(p) 0
#define usb_pipeisoc(p) 0
#define usb_pipedevice(p) 1
#define usb_pipeendpoint(p) 1
#define is_dma_capable() 0
static void udelay(int n) { (void)n; }
static int musb_urb_dequeue_udelay;
static int usb_hcd_check_unlink_urb(struct usb_hcd *h,struct urb *u,int status) {
    (void)h; u->status=status; return 0;
}
static void musb_ep_select(void *r,unsigned e) { (void)r;(void)e; }
static u16 musb_h_flush_rxfifo(struct musb_hw_ep *e,u16 v) { (void)e; return v; }
static void musb_h_tx_flush_fifo(struct musb_hw_ep *e) { (void)e; }
static void musb_h_ep0_flush_fifo(struct musb_hw_ep *e) { (void)e; }
static u16 musb_readw(void *r,unsigned x) { (void)r;(void)x; return 0; }
static void musb_writew(void *r,unsigned x,u16 v) { (void)r;(void)x;(void)v; }
struct TGPD { struct TGPD *next; int length,hwo; };
static struct TGPD *Rx_gpd_last[1], *Tx_gpd_last[1];
static unsigned Rx_gpd_free_count[1],Tx_gpd_free_count[1];
static struct TGPD *model_current;
static void *qmu_base;
#define MGC_O_QMU_RQCPR(n) (n)
#define MGC_O_QMU_TQCPR(n) (n)
#define MGC_ReadQMU32(base,reg) ((uintptr_t)model_current)
#define TGPD_IS_FLAGS_HWO(p) ((p)->hwo)
#define TGPD_GET_BUF_LEN(p) ((p)->length)
#define TGPD_GET_NEXT_RX(p) ((p)->next)
#define TGPD_GET_NEXT_TX(p) ((p)->next)
#define TGPD_GET_DATA_RX(p) ((void *)1)
#define TGPD_GET_DATA_TX(p) ((void *)1)
static struct TGPD *gpd_phys_to_virt(dma_addr_t p,int q,int ep) { (void)q;(void)ep; return (struct TGPD *)p; }
'''

TAIL = r'''
static atomic_int window_open,worker_done,callback_number;
static int scenario,direction,original_ready,pool_mode;
static struct musb controller;
static struct musb_hw_ep endpoint;
static struct usb_host_endpoint old_hep,new_hep;
static struct musb_qh *old_qh,*peer;
static struct urb urbs[3];
static unsigned completions,retirement_free_count;
struct block { struct musb_qh *p; int available; };
static struct block blocks[6];
static unsigned nblocks;
static void assert_live_qh(struct musb_qh *q) {
    if(pool_mode) for(unsigned i=0;i<nblocks;i++) if(blocks[i].p==q)
        assert(!blocks[i].available);
}
static struct musb_qh *allocate(void) {
    if(pool_mode) {
        for(unsigned i=0;i<nblocks;i++) if(blocks[i].available) {
            blocks[i].available=0; memset(blocks[i].p,0,sizeof(*blocks[i].p)); return blocks[i].p;
        }
        assert(nblocks<6); struct musb_qh *p=calloc(1,sizeof(*p)); assert(p);
        blocks[nblocks++]=(struct block){p,0}; return p;
    }
    struct musb_qh *p=calloc(1,sizeof(*p)); assert(p); return p;
}
static void model_free(void *p) {
    if(!pool_mode) { free(p); return; }
    for(unsigned i=0;i<nblocks;i++) if(blocks[i].p==p) {
        assert(!blocks[i].available); blocks[i].available=1; return;
    }
    unexpected();
}
static struct musb_qh *make_qh(struct usb_host_endpoint *hep,int ready) {
    struct musb_qh *q=allocate(); q->hep=hep; q->hw_ep=&endpoint;
    q->is_ready=ready; q->type=USB_ENDPOINT_XFER_INT; q->is_use_qmu=1;
    init_list(&q->ring); hep->hcpriv=q; return q;
}
static void queue_urb(unsigned index,struct usb_host_endpoint *hep,struct musb_qh *q) {
    struct urb *u=&urbs[index]; u->status=-EINPROGRESS; u->pipe=direction;
    u->hcpriv=q;u->ep=hep;u->transfer_buffer_length=16; init_list(&u->urb_list);
    /* append at tail */
    u->urb_list.prev=hep->urb_list.prev;u->urb_list.next=&hep->urb_list;
    hep->urb_list.prev->next=&u->urb_list;hep->urb_list.prev=&u->urb_list;
}
static void *other_cpu(void *unused) {
    (void)unused;
    while(!atomic_load_explicit(&window_open,memory_order_acquire)) sched_yield();
    if(scenario==5) {
        /* Inactive disable must retire a queued control QH while preserving
         * the current peer hardware binding. Real nested disable frees it.
         */
        musb_h_disable(&hcd,&old_hep);
    } else {
        musb_h_disable(&hcd,&old_hep);
    }
    assert(old_hep.hcpriv==NULL);
    retirement_free_count=freed;
#if HAS_FIX
    spin_lock(&controller.lock);
    assert(old_qh->retired);
    assert(old_qh->users==(unsigned)((scenario==3||scenario==5)?2:1));
    assert(freed==0);
    spin_unlock(&controller.lock);
#endif
    if(pool_mode) {
        /* Strict slab reuse assertion: the source free hook must not make
         * pinned storage available, even though logical retirement completed.
         */
        spin_lock(&controller.lock);
        struct musb_qh *attempt=allocate();
        assert(attempt!=old_qh);
        model_free(attempt);
        spin_unlock(&controller.lock);
    }
    if(scenario!=1 && scenario!=5) {
        spin_lock(&controller.lock);
        musb_ep_set_qh(&endpoint,direction,peer);
        spin_unlock(&controller.lock);
    }
    atomic_store_explicit(&worker_done,1,memory_order_release);
    return NULL;
}
static void usb_hcd_giveback_urb(struct usb_hcd *h,struct urb *u,int status) {
    (void)h;(void)u;(void)status; completions++;
    if(scenario==0 || scenario==7 || scenario==16 || scenario==17 || atomic_fetch_add(&callback_number,1)!=0) return;
    atomic_store_explicit(&window_open,1,memory_order_release);
    while(!atomic_load_explicit(&worker_done,memory_order_acquire)) sched_yield();
}
static void cleanup_live_peer(void) {
    assert(new_hep.hcpriv==peer); assert(peer->is_ready==1);
    assert(!list_empty(&new_hep.urb_list));
    assert(musb_ep_get_qh(&endpoint,direction)==peer);
    musb_ep_set_qh(&endpoint,direction,NULL);new_hep.hcpriv=NULL;model_free(peer);
}
int main(int argc,char **argv) {
    assert(argc==5);scenario=atoi(argv[1]);direction=atoi(argv[2]);
    original_ready=atoi(argv[3]);pool_mode=atoi(argv[4]);
    assert(direction==0||direction==USB_DIR_IN);
    hcd.musb=&controller;controller.endpoints=&endpoint;endpoint.musb=&controller;endpoint.epnum=1;
    assert(pthread_mutex_init(&controller.lock,NULL)==0);
    if(scenario==10) {
        spin_lock(&controller.lock);
#if HAS_FIX
        assert(!musb_advance_schedule(&controller,NULL,&endpoint,direction));
#else
        musb_advance_schedule(&controller,NULL,&endpoint,direction);
#endif
        spin_unlock(&controller.lock);
        assert(freed==0);assert(pthread_mutex_destroy(&controller.lock)==0);puts("PASS");return 0;
    }
    old_hep.desc.bEndpointAddress=1|direction;new_hep.desc.bEndpointAddress=2|direction;
    init_list(&old_hep.urb_list);init_list(&new_hep.urb_list);
    old_qh=make_qh(&old_hep,original_ready);peer=make_qh(&new_hep,1);
    queue_urb(2,&new_hep,peer);
#if HAS_FIX
    if(scenario>=11&&scenario<=15) {
        spin_lock(&controller.lock);
        if(scenario==11) {
            old_hep.hcpriv=NULL;old_qh->hep=&new_hep;old_qh->hw_ep=NULL;
            musb_ep_set_qh(&endpoint,direction,peer);
        } else if(scenario==12) {
            old_qh->hw_ep=NULL;musb_ep_set_qh(&endpoint,direction,peer);
        } else if(scenario==13) {
            musb_ep_set_qh(&endpoint,direction,old_qh);
            musb_ep_set_qh(&endpoint,!direction,peer);
        } else if(scenario==14) {
            endpoint.is_shared_fifo=1;musb_ep_set_qh(&endpoint,direction,old_qh);
        } else {
            assert(pool_mode);musb_ep_set_qh(&endpoint,direction,old_qh);
            musb_qh_get(old_qh);musb_qh_get(old_qh);
        }
        musb_qh_retire(old_qh);
        if(scenario==15) {
            assert(freed==0);assert(old_qh->retired&&old_qh->users==2);
            struct musb_qh *attempt=allocate();assert(attempt!=old_qh);model_free(attempt);
            musb_qh_put(old_qh);assert(freed==0);assert(old_qh->users==1);
            attempt=allocate();assert(attempt!=old_qh);model_free(attempt);
            musb_qh_put(old_qh);
        }
        assert(freed==1);assert(old_hep.hcpriv==NULL);
        assert(new_hep.hcpriv==peer&&!list_empty(&new_hep.urb_list));
        if(scenario==11||scenario==12) assert(musb_ep_get_qh(&endpoint,direction)==peer);
        else assert(musb_ep_get_qh(&endpoint,direction)==NULL);
        if(scenario==13) assert(musb_ep_get_qh(&endpoint,!direction)==peer);
        if(scenario==14) assert(endpoint.in_qh==NULL&&endpoint.out_qh==NULL);
        if(pool_mode) {
            struct musb_qh *reused=allocate();assert(reused==old_qh);
            assert(reused->users==0&&!reused->retired);model_free(reused);
        }
        endpoint.in_qh=endpoint.out_qh=NULL;new_hep.hcpriv=NULL;model_free(peer);
        spin_unlock(&controller.lock);
        if(pool_mode) for(unsigned i=0;i<nblocks;i++) { assert(blocks[i].available);free(blocks[i].p); }
        assert(pthread_mutex_destroy(&controller.lock)==0);puts("PASS");return 0;
    }
#endif
    if(scenario==5 || scenario==16) old_qh->type=USB_ENDPOINT_XFER_CONTROL;
    musb_ep_set_qh(&endpoint,direction,scenario==5||scenario==16 ? peer:old_qh);
    if(scenario!=6) queue_urb(0,&old_hep,old_qh);
    if(scenario==3 || scenario==4 || scenario==7 || scenario==8 || scenario==9 || scenario==16 || scenario==17) queue_urb(1,&old_hep,old_qh);
    pthread_t worker;
    if(scenario!=0&&scenario!=6&&scenario!=7&&scenario!=16&&scenario!=17) assert(pthread_create(&worker,NULL,other_cpu,NULL)==0);
    if(scenario==4 || scenario==17) {
        musb_urb_dequeue(&hcd,&urbs[1],-ECONNRESET);
    } else if(scenario==3 || scenario==5 || scenario==6 || scenario==16) {
        musb_h_disable(&hcd,&old_hep);
    } else {
        spin_lock(&controller.lock);
        if(scenario==8 || scenario==9) {
            struct TGPD descriptors[3]={{&descriptors[1],8,0},{&descriptors[2],8,0},{NULL,0,1}};
            model_current=&descriptors[2];
            Rx_gpd_last[0]=Tx_gpd_last[0]=&descriptors[0];
            if(scenario==8) h_qmu_done_rx(&controller,0);
            else h_qmu_done_tx(&controller,0);
        } else musb_advance_schedule(&controller,&urbs[0],&endpoint,direction);
        spin_unlock(&controller.lock);
    }
    if(scenario==7 || scenario==17) {
        assert(freed==0);assert(old_hep.hcpriv==old_qh);assert(old_qh->is_ready==original_ready);
        assert(!list_empty(&old_hep.urb_list));
        musb_h_disable(&hcd,&old_hep);
    }
    if(scenario!=0&&scenario!=6&&scenario!=7&&scenario!=16&&scenario!=17) assert(pthread_join(worker,NULL)==0);
    assert(freed==1);assert(old_hep.hcpriv==NULL);assert(list_empty(&old_hep.urb_list));
    if(scenario==0 || scenario==1 || scenario==6 || scenario==7 || scenario==17) {
        assert(musb_ep_get_qh(&endpoint,direction)==NULL);
        new_hep.hcpriv=NULL;model_free(peer);
    } else cleanup_live_peer();
    if(pool_mode) {
        assert(retirement_free_count==0);
        struct musb_qh *reused=allocate();assert(reused==old_qh);model_free(reused);
        for(unsigned i=0;i<nblocks;i++) { assert(blocks[i].available);free(blocks[i].p); }
    }
    assert(pthread_mutex_destroy(&controller.lock)==0);puts("PASS");return 0;
}
'''
