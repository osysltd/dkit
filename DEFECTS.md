# Open defects

| Where | What happens | Evidence | Blocker | Next step | Closed when |
|---|---|---|---|---|---|
| start of the dongle, `tools/lib/bluetooth/whad_backend.py` with WHAD 1.2.18 | 2 of about 100 starts ended after 5 seconds without an answer (`no_dongle`). The next start worked | X23, 2026-12-29 | not seen again in 84 starts with a recording of the exchange | record the exchange when it happens again | the cause is known and a test covers it |
| USB driver `musb_hdrc` of the kernel | a port that is closed while the dongle restarts can crash the phone. dkit avoids the restart, but not after `kill -9` or if the dongle does not stop | crash of 2026-12-29, `kernel BUG at mm/slub.c:300` in `musb_advance_schedule` | belongs to the kernel of the phone | correct the driver in a kernel build | many restarts of the dongle without a crash |
