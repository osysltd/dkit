# Android mount-hook contract

This profile owns two Android RC replacements and one LXC mount hook for
`5.10.168-dkit-volla-vidofnir`. The hook applies only to that exact running
release. It binds the two verified replacements read-only inside Android's
mounted root before Android init starts. It does not mount Android modules,
change the vendor image, install a kernel, register LXC hooks or select a boot
entry itself. Use the [profile](../README.md) and [common recipe](../../../README.md)
for the separate build and qualification boundaries.

## Payload layout and installation boundary

Stage these profile-owned inputs under the protected release payload directory:

| Source relative to this profile | Installed path relative to `/usr/lib/dkit-kernel/5.10.168-dkit-volla-vidofnir/` | Mode |
| --- | --- | --- |
| `runtime/mount_hook.py` | `mount_hook.py` | root:root0755 |
| `runtime/android.mount.conf` | `lxc/android.mount.conf` | root:root0644 |
| `android/init.wmt_drv.rc` | `vendor/etc/init/init.wmt_drv.rc` | root:root0644 |
| `android/init.wlan_drv.rc` | `vendor/etc/init/init.wlan_drv.rc` | root:root0644 |

Every payload/script ancestor, including `/`, must be root-owned and have no
group/world write permission. Use real protected directories (normally0755),
no symlinks. The installed script path is fixed to the payload root; no CLI path
override exists. Python3 must exist at trusted `/usr/bin/python3`. The fixed
mount tools `/bin/mount` and `/bin/umount` and their resolved ancestors must be
trusted. Runtime staging alone does not establish installed executable modes;
the installation consumer must explicitly set the modes above.

Prepare and verify the complete payload before registering it. An LXC hook path
must exist and be executable even on the stock kernel: LXC must first execute
the script to reach its stock-release no-op. Do not register an absent script
on the assumption that a custom kernel has not yet been installed. Preserve
the original RCs and all stock boot assets.

## Additive LXC6 version0 registration

The intended container is exactly `android`. Preserve every existing LXC
configuration line and include, including existing `lxc.hook.pre-start` and
`lxc.hook.mount` entries. Resolve the effective included configuration first;
the existing effective hook version must be0 (the LXC6 default). Do not add or
change a global `lxc.hook.version`: that would also change the calling convention
of existing Droidian hooks. A different effective version needs a separately
reviewed integration; this hook refuses it.

The installation consumer adds exactly one include of this installed fragment
to the existing Android configuration:

```ini
lxc.include = /usr/lib/dkit-kernel/5.10.168-dkit-volla-vidofnir/lxc/android.mount.conf
```

The fragment itself contains exactly one additional hook entry:

```ini
lxc.hook.mount = /usr/lib/dkit-kernel/5.10.168-dkit-volla-vidofnir/mount_hook.py
```

Check the full effective include graph for an existing registration before
adding it; do not register the same hook directly and through an include, or
twice through includes. Re-registration while its mounts exist is refused.
Appending this fragment preserves existing hook order; it neither replaces
pre-start nor changes version. Keep the payload installed while its include is
registered. Removal reverses this dependency: remove only the owned include
first, then remove only that owned payload after container shutdown. Reconcile
conflicting configuration edits before removal rather than replacing somebody
else's config. This source package performs no registration or removal.

LXC6 mount-hook version0 supplies positional `android lxc mount`, `LXC_NAME=android`,
`LXC_HOOK_VERSION=0` and `LXC_ROOTFS_MOUNT` after normal mount entries and before
pivot_root/init. The hook deliberately ignores `LXC_ROOTFS_PATH`. Upstream
contract: LXC6.0.6 commit`2597434ae2472114c70ad2bdf4ae5580c9e22717`,
`src/lxc/conf.c:3221` (default0), `src/lxc/start.c:798` (mounted-root export),
`src/lxc/utils.c:619` (version0 arguments), `src/lxc/conf.c:3917`–`:3944`
(mount entries/hook and failure abort),`:3989` (later pivot_root).

## Admission, failure and cancellation

Every other running kernel release returns0 before reading arguments,
privileges, namespace, rootfs, script, payload or mount state. On the exact
custom release, root and a mount namespace distinct from PID1 are mandatory.
The Android mounted root must be a real absolute directory other than `/`,
with exactly one nonshared mount. Both RC target files must have no existing
file mounts; their nearest mount owners must be nonshared. All source/target
path components must be real, with no symlinks; final RCs are bounded regular
files. Both sources and original target hashes are validated before any bind.
Root must exclusively own this pre-init rootfs preparation; concurrent privileged
rootfs/path replacement is outside this contract.

| RC path | Replacement SHA-256 | Original SHA-256 |
| --- | --- | --- |
| `vendor/etc/init/init.wmt_drv.rc` | `c12a225c35a08daffe6b8f9ef695f9583a3d17613154d3cab58d893af6085fb9` | `c99409267d7255e6c3435e88269f6956d0452a6d1cd383fa02c5bdd07e217ed4` |
| `vendor/etc/init/init.wlan_drv.rc` | `67026127f7b840d1976df9e1ecc17e17f4c6d5a03b9d5f7875a7f81294aa62a0` | `a362c2c5c43a45808ec58d4a3570db71e246836a4ea945df5e624e2333355194` |

Each bind must be acknowledged by a new unique mount ID, exact source/target
inode identity and source digest. Read-only remount must preserve that ID and
show `ro`. Fixed absolute mount/umount argv use no shell/PATH lookup and have a
10-second command timeout. A nonzero bind result is reconciled because the
mount may already exist.

Failure, SIGTERM or KeyboardInterrupt enters reverse owned-mount rollback.
Only mounts whose recorded mount ID and source inode still match are unmounted;
foreign replacements are left alone. Rollback verifies absence of file mounts
and exact original hashes. Refused/no-op cleanup or unavailable/ambiguous
evidence reports incomplete/unconfirmed restoration and returns failure. Never
continue Android init after hook failure; LXC must abort setup and dispose of
that isolated mount namespace. Repeated signals, SIGKILL or unavailable
mountinfo may prevent acknowledgement. No success claim is made in those cases.
After failed setup, verify original RCs/no file mounts in a fresh container
namespace before retry. Do not blindly retry against existing file mounts.

## Verification

`bash tests/run.sh kernel_runtime_hook` runs inert filesystem/mount models. It
checks stock early return, exact version0 registration fragment, unchanged RC
hash contract, root/source protection, namespaces/shared mounts, preexisting or
foreign mounts, both input hashes before mutation, acknowledgement, rollback,
late command error, refusal/no-op cleanup and cancellation. The two small fixture
RC snapshots contain only the approved original init directives, no device data.

Source/model tests do not establish installed hook registration, actual LXC
startup, RC execution, WMT/EMI readiness or Wi-Fi operation. Those remain
separate installation/boot qualification criteria. Building this profile alone
does not activate the hook or prove that a running kernel used this payload.
