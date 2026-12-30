# Chameleon second-sink proposal

Status: design for review only. No archive configuration, slot reservation, format migration,
firmware build or flashing is authorized by this document. The implemented fallback remains
a complete private phone capture with an explicit pending second sink.

## Proposed first slice

Use an inert firmware configuration, provisionally named `DATA_ARCHIVE_V1`, for one bounded
record. Selecting this configuration must produce no card-emulation response. The phone
would write and read back the opaque record; firmware need not parse card profiles or JSON.
Slot 1 remains the reader and is excluded from archive storage, staging and rotation.

The host record would retain the exact `dkit-card-capture` manifest and complete referenced
artifacts, with a small length-delimited envelope. Proposed fields are:

| Area | Contents |
|---|---|
| Header | Magic, envelope version, header length, total length, commit generation, capture ID |
| Directory | Manifest length; artifact count; bounded artifact offsets and lengths |
| Integrity | Digest of the complete payload, plus a torn-write check supported by the firmware |
| Payload | Exact UTF-8 manifest followed by exact artifact bytes |
| Publication | A separately verifiable commit marker written only after payload verification |

Field widths, byte order, digest verification ownership, padding and alignment are not fixed
yet. They must be approved together with the firmware memory map. Unknown versions, duplicate
entries, overlapping ranges, traversal paths and length overflow must be rejected. No
compression, executable content, network reference or implicit partial archive is proposed.

Existing native emulator images remain a different format. An archive never claims that
its contents reproduce protected card functions. It must not be loaded through a native
image importer or silently converted to a card-emulation configuration.

## Capacity accounting

Current maintained native images use 8,192 bytes (`MEMORY_SIZE = 0x2000` in
`tools/lib/cards/desfire_image.py` and `tools/lib/cards/emv_image.py`). Actual connected-device
capacity must still be queried and verified; it cannot be inferred for another firmware.

For an agreed encoding, calculate:

`required = envelope_header + directory + manifest_utf8 + sum(artifact_bytes) + padding + commit_data`

`available = verified_archive_capacity - firmware_reserved_bytes`

The current host JSON uses hexadecimal observed ranges and can also reference a native
binary containing the same bytes. This duplication must be included unless the approved
format explicitly defines another lossless representation. Do not truncate or drop an
artifact to force a fit.

The following are measured synthetic examples of the **current phone representation**,
serialized with its actual JSON encoder. They are not measurements of a proposed archive
codec or of a user's card. No private device/card data were used.

| Synthetic example | Manifest bytes | Referenced artifact bytes | Sum |
|---|---:|---:|---:|
| Minimal Type 4 record containing 32 observed bytes | 758 | 0 | 758 |
| Type 2 record with 540 observed bytes and a 540-byte native artifact | 2,040 | 540 | 2,580 |
| Minimal metadata plus an 8,192-byte native artifact | 887 | 8,192 | 9,079 |

These exclude any new envelope, directory, padding and publication overhead. A complete
8,192-byte native artifact plus nonempty metadata cannot fit in one 8,192-byte slot without
an independently approved alternative representation. A compressor has no guaranteed fit.
The proposed implementation must preserve oversize records on the phone and report
required/available byte counts, or an explicit unknown capacity, with the second sink
pending until a multi-slot or larger-store contract is approved.

Credential values currently live separately from ordinary capture observations. The format
decision must explicitly choose whether the second sink covers only the normal capture or
also credential files. If credentials are excluded, that exclusion is recorded and the
result is not described as a complete private archive. Including credentials introduces
portable-device data exposure and requires an approved storage/key policy; no new
cryptographic design is proposed here.

## Existing slots and failure recovery

Inventory slots without rewriting them. An unknown, occupied or unreadable slot is not free.
No historical card joins a rotation without explicit authorization identifying the affected
slots, a verified backup and a recovery route. Do not clear slots, rewrite the firmware or
change the active slot merely to prepare this proposal.

The host's current per-device commit index is useful for ownership and ordering. Its backup
does not make a torn firmware write atomic. Before claiming recoverable replacement, choose
and prove one of these storage arrangements:

1. A firmware journal or second bank large enough to retain the previous complete record
   while the replacement is written, independently checked and published.
2. Explicitly allocated pairs of eligible archive slots, with one holding the previous
   commit until the other is verified. This reduces usable capacity and needs approval of
   the slot/data impact.
3. Keep replacement disabled where neither arrangement is available. Preserve the phone
   copy and report the second sink as pending.

After interruption, firmware and host must distinguish previous commit, new commit and
uncommitted data. Recovery may act only on the confirmed device/firmware and matching record
identity. A generation counter alone is insufficient if a commit marker can tear or payload
integrity cannot be checked. Never replay a host backup against an unconfirmed device.

## Work and acceptance before deployment

The minimum implementation sequence is:

1. Inspect the pinned firmware's actual memory geometry, free persistent area, write
   granularity, configuration fallback and reset behavior. Resolve the storage and
   credential-scope decisions above.
2. Implement one inert configuration and one agreed envelope with bounded host parsing.
   Keep source changes as reviewed patches with exact pre/post provenance.
3. Test below/exact/above capacity, damaged headers/payloads, duplicate entries and power
   interruption at each publication boundary using inert synthetic records. Verify that
   the last valid record survives and no archive emits card traffic.
4. Build on the pinned host toolchain and review output provenance. Only then request
   authorization for a named device, firmware write and approved test slots.
5. On authorized hardware, verify original firmware/slot backups, independent readback,
   restart behavior, reader-slot restoration and preservation of every unrelated slot.

A planning estimate for that first bounded slice is 3–6 engineering days after the memory
and data-scope decisions, plus hardware scheduling. Multi-slot reconstruction, credential
protection or insufficient firmware space can increase scope and require a revised estimate.
This estimate is not a commitment that the current hardware has the required spare storage.

Decision needed before implementation: approved credential scope; single-record capacity;
whether a journal or slot pair is available; which positively verified free slots may be
used; and the firmware/deployment recovery plan. Until then CHM-05 through CHM-08 and the
oversize second-sink acceptance remain open.

## Standalone native records: free slots, then stop

The current user decision rejects a spare slot, reduced capacity and automatic
replacement. The existing standalone `CLONE` / `CLONE_MFU` workflow must use **all
genuinely free slots 2 and above, then stop**. It must not overwrite previously saved
cards or new records, reserve a staging slot, or create a ring journal. Patch 15 implements
this free-only policy. This is separate from the unimplemented generic capture archive
above; it does not add a format capable of holding arbitrary phone captures.

No firmware source or binary is changed by this decision record. Tracked binaries remain
unchanged; flashing and an EEPROM rollout are not authorized.

The inspected input is upstream commit `b337a8f9493cd4ddbf6834d552443b247a0a4bd8`
with the declared 15-patch series and `SLOTS=5`. Its memory consumers are:

| Storage | Existing use | Free-only standalone save |
|---|---|---|
| Physical slot 1, 8 KiB | Reserved reader | Never a record or storage target |
| Physical slots 2–5, 8 KiB each | Saved native cards | Use every verified free slot; preserve every occupied slot |
| FRAM `0x0000–0x1fff` | Active slot image | Unchanged |
| FRAM `0x2000–0x3fff` | DESFire staging; reader backup during standalone save | Preserve the complete active reader image during new-record construction |
| FRAM `0x4000–0x7fff` | Existing log and log position | Unchanged; never borrowed for a backup or journal |
| EEPROM, 2 KiB total | Existing 64-byte settings/log layout | No new journal or layout; update only the successfully saved destination's configuration |

For five physical slots, let `k` be the number of occupied or otherwise ineligible slots
among slots 2–5. The remaining new-record capacity is `4 - k` only when every remaining
slot passes both checks: configuration `NONE` and all 8 KiB physically erased.

| Existing/ineligible slots (`k`) | New records that can be saved | Reserved spare |
|---:|---:|---:|
| 0 | 4 | 0 |
| 1 | 3 | 0 |
| 2 | 2 | 0 |
| 3 | 1 | 0 |
| 4 | 0; stop | 0 |

Two existing cards therefore leave room for **two new records**, after which recording
stops. A slot with configuration `NONE` but non-erased bytes is not free. After a failed
or partial write, non-erased destination bytes remain ineligible; there is no automatic
erase or reuse. The previously occupied cards remain untouched.

The implemented save path backs up the active reader's complete 8 KiB in the second FRAM
window, writes one eligible destination, compares its full 8 KiB readback and publishes
its configuration only after successful verification. It restores the original active
slot, reader configuration and reader image on return. It neither reserves a slot nor
creates persistent ownership/order metadata. The existing EEPROM layout is unchanged;
loading settings reconstructs the runtime pointer without rewriting saved settings.

The rejected ring option would have needed one staging spare and retained only
`max(0, 3 - k)` new records. That option is not authorized and must not be implemented
under the current decision. Its proposed EEPROM journal and recovery workflow are also
rejected here. The generic archive's separate capacity and data-policy decisions remain
open.

Source and isolated C regression checks cover eligible-slot selection, full capacity,
readback failure and restoration. Physical power interruption, flash timing and final
deployment remain separate qualification gates. No claim is made that an interrupted
save recovers its new record or that public cloned data reproduce protected functions.
