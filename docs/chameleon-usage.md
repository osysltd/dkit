# Chameleon usage contract

This contract describes the `mifare-desfire`, `SLOTS=5` RevG factory firmware
`fw-78c91f0d2f6a`. Build and flashing instructions belong in the
[firmware README](../firmware/chameleon-mini/README.md). These are source and
offline-tested behaviors; the hardware scenarios below still require a RevG.

## Slots and ownership

Slot 1 is always the reader, named `HF_READER` in terminal commands. The internal
identifier `CONFIG_ISO14443A_READER` is not a second terminal name. Sniffer modes
can temporarily reuse slot 1; never store a card image there. Slots 2–5 hold
saved cards. On every power-on the firmware selects reader slot 1.

Standalone acquisition uses the first unconfigured, physically erased card
slot, verifies the stored image, and then selects it. It never replaces an
occupied slot. To read another card after a successful save, return to the
reader. Capacity is checked before card detection or duplicate comparison. At
full capacity it remains in the reader and stops allocating, even with no card
or an already saved card present. Automatic polling signals one red then one
green once while full; manual CLONE reports this on each request. Deleting a
card makes space available again.

USB enumeration gives the phone priority, even before a serial port is opened.
Autoclone is disabled while a USB host has configured the device. The USB
configuration callback cancels an active autonomous Type A operation quietly,
before the first terminal byte is processed, without waiting for the next
100 ms tick. Manual pending operations are preserved. A synchronous vicinity
exchange can finish before USB enumeration is serviced. Host commands then own
the reader; autonomous work does not start during pending terminal commands or
XMODEM transfers. Manual CLONE remains available in reader slot 1. The phone
can perform its existing known-key checks and capture workflow.

Phone-controlled capture and standalone cloning have different acquisition
capabilities. The phone also saves capture files and manages its own verified
slot history; this firmware's standalone mode has no phone filesystem and no
oldest-slot replacement ring.

## Buttons

Names are the firmware's **right (`RBUTTON`)** and **left (`LBUTTON`)** labels;
their physical orientation depends on how the board is held. Long means about
1.5 seconds. A hold runs once and does not run the short action on release.
Factory mappings apply to all slots; explicit terminal remapping changes them.

| Action | Result | Indication |
|---|---|---|
| Right, short | Next configured slot, including reader 1; skip empty card slots | N green, selected slot number |
| Right, short, no saved cards | Remain in reader | 1 red → 1 green |
| Right, long, any slot | Return to reader | 1 green |
| Left, short, reader 1 | Manual CLONE; save available supported data in a free slot, then select it | N green; append 1 red for a limited snapshot |
| Left, long, reader 1 | Previous occupied card slot | N green; no cards: 1 red → 1 green |
| Left, short, card 2–5 | Recall persistent image, discard unsaved changes and reset its application | N green |
| Left, long, card 2–5 | Erase, verify, free the slot and return to reader | N red → 1 green |
| Erase verification fails | Keep its previous configuration, return to reader; damaged contents remain possible | N red → pause → extra 1 red → 1 green |

Deletion failure does not prove that the card survived: the erase may have been
partial. The slot remains selectable and requires review or another erase.
Other saved slots are untouched. Recall is not recovery of a previously erased
or partly erased flash image.

Simultaneous presses are ignored until both buttons are released. Busy presses
are ignored and require release after acquisition; no deferred short/long action
is retained. Indications run without blocking button sampling; a new action
replaces the old indication from its beginning. Each numbered blink has a
100 ms on/off phase, with a longer dark pause between sequence parts.

## Acquisition results and limitations

With no configured USB host, autoclone starts in the reader after a short idle
interval. With an erased free slot available, no-card retries are silent.
Autoclone stops while a saved card slot is selected; it does not cycle through
cards or overwrite them automatically. The full-capacity result takes priority
over card detection and duplicate feedback.

| Result | Slot behavior | Indication |
|---|---|---|
| Original 64-byte Ultralight image read and verified | Save, then select N | N green |
| Supported limited snapshot | Save, then select N | N green → 1 red |
| Same obtainable data already saved, with erased free capacity available | No new slot; remain in reader | Matching slot N red → 1 green, once per presentation |
| No free slot | Preserve existing cards; remain in reader | 1 red → 1 green; automatic: once while full, manual: each request |
| Incomplete acquisition, unsupported type or ambiguous identification | No new image; remain in reader | 1 red → 1 green |
| Storage/readback fails | Do not declare a successful save; remain in reader | 1 red |
| Storage succeeded but selection fails | Keep the image; no second allocation of that snapshot | 1 red → 1 green |

Standalone support is deliberately limited to existing native readers:

- Classic 1K/4K identification saves **the UID only**, without running phone
  dictionaries or reading authenticated sectors. The native slot is incomplete;
  its remaining bytes are not evidence of data read from the original card.
- Original Ultralight acquisition reads 64 bytes. This is not a promise to copy
  every Ultralight/NTAG model, password, key or protected function.
- ISO15693 preserves observed data and explicit unknown coverage/security
  markers; PicoPass preserves the readable subset. Both use the limited-snapshot
  indication. Their native RF handlers cannot reproduce unknown protected data.
- Standalone DESFire, EMV acquisition and generic archive slots are **not
  implemented**. Unsupported cards are refused rather than labelled as a working
  copy. Phone-controlled reads have separate capabilities and coverage checks.

Duplicate comparison uses the native configuration and the actually obtained
byte range: Classic UID, Ultralight's 64 bytes, or the coverage-aware native
vicinity image. Unread suffixes are not compared as invented observations.
Changed known bytes or coverage produce a different snapshot. A UID-only match
does not establish that two physical cards or their protected functions are
identical. Removing the card rearms duplicate indication.

`EMV_REPLAY` autonomously plays an image **previously prepared and loaded by the
phone**. It replays SELECT PPSE/AID, GPO and READ RECORD; it cannot generate a
fresh payment cryptogram or reproduce dynamic authentication. Unsupported
dynamic requests are logged. The standalone autoclone does not create EMV images.

Power-loss atomicity is not promised: interruption between flash and settings
updates can leave unconfigured non-erased storage, which cloning refuses to
reuse. Review it explicitly before erasing. Reboot always selects the reader;
it does not repair or silently replace a saved image.

## Device acceptance scenarios

Use the factory pair only on the confirmed RevG. Factory flashing erases its
existing settings/cards. For phone testing, use the normal Chameleon tool and
check `VERSION?`, `CONFIG=?`, `SETTING?` and the four button mappings. Expected
version contains `fw-78c91f0d2f6a`; the reader name is `HF_READER`. Use disposable
test images and authorized test cards. Record unavailable card families as
unverified; preserve existing user images and settings.

1. Reboot from a saved card slot: reader 1 is selected and flashes green once.
   With all card slots empty, short right and long left each signal red then
   green and remain in reader.
2. Without a configured USB host, present an original Ultralight. Expect one
   saved slot and N green; inspect its 64 bytes with the phone. Repeat with a
   Classic card: expect N green then red and only a UID snapshot, not sector data.
3. Use short right to cycle across reader and occupied slots, skipping empty
   ones. Long right always returns to reader. Long left in reader selects the
   last occupied card slot. A long hold must not repeat or fire a short action.
4. With an erased free slot available, return to reader while keeping the same
   supported card present. Expect one duplicate sequence and no extra allocation.
   Remove and present it again to rearm that indication. Change known readable
   data on a test card: the changed snapshot must not be discarded as identical.
5. Fill slots 2–5 with distinct test snapshots. Return to reader: one red then
   one green, no overwrite and no continuously repeating indication. Confirm
   hashes of all occupied images with the phone. Repeat with an already saved
   card and with no card: full-capacity feedback takes priority over duplicate
   feedback or no-card silence, and remains silent after its first sequence.
6. In a saved test slot, change a byte without storing it. Short left restores
   the persistent image and signals N green. On that same disposable slot,
   long left erases and returns to reader with N red then one green. Verify it
   is unconfigured and erased; other slot hashes must remain unchanged.
7. Test a new action during a numbered indication: its new sequence replaces
   the previous one. Hold both buttons, release one and keep holding the other:
   no action until both are released and a fresh press begins.
8. With an erased free slot available, present no card for a minute: no error
   blinking. Remove a card during reading or present two cards: no existing image
   changes and the next clean attempt can proceed. Busy button presses must not
   execute later after release.
9. Connect the phone while autonomous Type A reading is active. Check that the
   pending auto operation yields quietly and the first `VERSION?` receives one
   response without an unsolicited timeout. Where host timing can be controlled,
   send that command before the next 100 ms tick; otherwise record that timing
   boundary as unverified on hardware. Run the normal known-key check and phone
   capture in reader slot 1; no background CLONE or unexpected slot switch may
   occur. Repeat with the serial port closed but USB still configured.
10. Load a phone-created EMV_REPLAY image into a disposable slot, disconnect the
    phone and read its public data with an authorized reader. This checks replay
    only, not payment capability or autonomous EMV acquisition.
11. With an erased free slot and USB configured, present a supported test card in
    reader 1 and press short left. Expect one manual acquisition, verified data
    in a new slot and its normal success indication. Return to reader: no
    autonomous acquisition may begin while USB remains configured.
12. Without a configured USB host, begin a button gesture while the reader is
    idle and hold it across the next autoclone polling interval. Autoclone must
    wait for release. Verify short left performs one manual acquisition and
    long left selects the previous occupied card, without a deferred short
    action. Repeat with right short/long and their documented results.
13. With erased free capacity, separately acquire authorized ISO15693 and
    PicoPass test cards without a configured USB host. Expect N green then one
    red and selection of the saved slot. Inspect the observed data with the
    phone; ISO15693 must retain unknown coverage/security markers, and PicoPass
    must retain only its readable subset. Confirm other slot hashes are unchanged.
14. With erased free capacity, present unsupported DESFire and EMV test cards to
    standalone acquisition. Expect refusal, reader retention and unchanged
    saved-slot hashes; no generic archive or working-copy claim may appear.

Erase/write failures and the selection-failure branch have isolated C tests.
Do not deliberately interrupt flash writes on valuable images to reproduce
them. RF reliability, brownout recovery and whole-device stack high-water usage
remain hardware qualification items; offline simulations cannot establish them.
