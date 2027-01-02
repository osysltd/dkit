"""Offline native models of pinned USB20 source; never builds/runs a kernel."""
import argparse
import json
from pathlib import Path
import re
import resource
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "build"))
import verify
from diffs import apply_patch, digest, original, regular, require
from kernel_usb_support import HEAD, TAIL
import kernel_usb_enqueue as enqueue

PROFILE = "system/kernel/devices/vidofnir"
BASE = "drivers/misc/mediatek/usb20/"
USB_FILES = tuple(BASE + name for name in ("musb_host.h", "musb_host.c", "mtk_qmu.c"))
LIFETIME_PATCH = "patches/usb-qh-lifetime.patch"
ENQUEUE_PATCH = "patches/usb-enqueue-lock.patch"


def load_sources(repo, *, root=ROOT, component=PROFILE):
    """Verify the complete maintained chain before constructing model snapshots."""
    repo = Path(repo)
    require(repo.is_dir() and not repo.is_symlink(), "an existing local Git cache is required")
    require(re.fullmatch(r"system/kernel/devices/[a-z][a-z0-9_-]{0,39}", component), "invalid kernel profile")
    folder = root / component
    manifest = verify.read(regular(folder, "source-manifest.json"))
    source = manifest["source"]
    verify.check_source(source)
    patches = verify.series(folder, manifest)
    dependencies = verify.patch_dependencies(root, component, manifest, patches)
    states = {}
    for _, dependency, prerequisite in dependencies:
        verify.check_git(repo, source, dependency, prerequisite, states=states)
    verify.check_git(repo, source, manifest, patches, states=states)

    pristine = {path: original(repo, source["commit"], path, False) for path in USB_FILES}
    images = dict(pristine)
    snapshots = {}
    for entry, (name, data) in zip(manifest["patches"], patches):
        touched = {record["path"] for record in entry["files"]}
        if not touched.intersection(USB_FILES):
            continue
        require(touched.issubset(USB_FILES), "mixed USB/profile patch requires model review")
        _, revised = apply_patch(name, data, lambda path, created: images[path], expected=entry["files"])
        images.update(revised)
        if name in (LIFETIME_PATCH, ENQUEUE_PATCH):
            require(name not in snapshots, "duplicate USB stage")
            snapshots[name] = dict(images)
    require(set(snapshots) == {LIFETIME_PATCH, ENQUEUE_PATCH}, "both maintained USB corrections are required")
    require(all(images[path] == states[path] for path in USB_FILES), "USB snapshot differs from verified chain")
    require(images == snapshots[ENQUEUE_PATCH], "USB changes after the modeled enqueue stage require review")
    macro = original(repo, source["commit"], "arch/arm64/include/asm/current.h", False)
    require(macro.count(b"#define current get_current()\n") == 1, "unsupported current macro")
    ch9 = original(repo, source["commit"], "include/uapi/linux/usb/ch9.h", False)
    require(b"USB_EP_MAXP_MULT(maxp) + 1" in ch9, "unsupported endpoint multiplier interface")
    return {"source": source, "manifest": manifest, "pristine": pristine,
            "lifetime": snapshots[LIFETIME_PATCH], "complete": snapshots[ENQUEUE_PATCH],
            "references": {"current.h": digest(macro), "ch9.h": digest(ch9)}}


def take(source, marker, label, *, prefix=None):
    """Extract exact complete function text, retaining source line diagnostics."""
    matches = source.count(marker)
    require(matches > 0, "function boundary is absent: " + marker)
    start = source.index(marker)
    if prefix is not None:
        start = source.rfind(prefix, 0, start)
        require(start >= 0, "missing conditional function prefix")
    else:
        start = source.rfind("\n", 0, start) + 1
    if marker.startswith("musb_urb_enqueue"):
        require(source[start - 11:start] == "static int\n", "enqueue return declaration differs")
        start -= 11
    end = source.index("\n}\n", start) + 3
    require(source[start:end].count(marker) == matches,
            "separate function bodies make the boundary ambiguous: " + marker)
    line = source[:start].count("\n") + 1
    return f'\n#line {line} "{label}"\n' + source[start:end]


def compose_lifetime(host, qmu, fixed):
    result = HEAD
    for marker in ("void musb_ep_set_qh(", "struct musb_qh *musb_ep_get_qh("):
        result += take(host, marker, "source-musb_host.c", prefix="#if IS_ENABLED(CONFIG_MTK_MUSB_QMU_SUPPORT)")
    if fixed:
        for marker in ("static void musb_qh_get(", "static void musb_qh_put(", "static void musb_qh_retire("):
            result += take(host, marker, "source-musb_host.c")
    result += take(host, "static bool musb_giveback(" if fixed else "static void musb_giveback(", "source-musb_host.c")
    result += take(host, "bool musb_advance_schedule(" if fixed else "void musb_advance_schedule(",
                   "source-musb_host.c", prefix="#if IS_ENABLED(CONFIG_MTK_MUSB_QMU_SUPPORT)")
    for marker in ("static int musb_cleanup_urb(", "static int musb_urb_dequeue(", "static void musb_h_disable("):
        result += take(host, marker, "source-musb_host.c")
    for marker in ("void h_qmu_done_rx(", "void h_qmu_done_tx("):
        result += take(qmu, marker, "source-mtk_qmu.c")
    return result + '\n#line 1 "independent-fixture.c"\n' + TAIL


def compose_enqueue(host, has_lifetime):
    helpers = take(host, "static void musb_qh_retire(", "source-musb_host.c") if has_lifetime else ""
    return enqueue.HEAD + helpers + take(host, "musb_urb_enqueue(", "source-musb_host.c") + \
        '\n#line 1 "independent-lock-fixture.c"\n' + enqueue.TAIL


def no_core():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def compile_model(cc, area, name, text, defines):
    unit, binary = area / (name + ".c"), area / name
    unit.write_text(text)
    command = [cc, "-std=c11", "-g", "-O1", "-fno-omit-frame-pointer",
               "-fsanitize=address,undefined", "-pthread", *defines, str(unit), "-o", str(binary)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    (area / (name + "-compile.log")).write_text(result.stdout + result.stderr)
    require(result.returncode == 0, name + " compiler failure:\n" + result.stderr)
    return binary


def run_case(binary, area, label, arguments, *, expected=None):
    result = subprocess.run([str(binary), *map(str, arguments)], capture_output=True,
                            text=True, timeout=5, preexec_fn=no_core)
    (area / (label + ".log")).write_text(result.stdout + result.stderr)
    signatures = {"uaf": "ERROR: AddressSanitizer: heap-use-after-free" in result.stderr,
                  "premature_reuse": "Assertion `attempt!=old_qh' failed" in result.stderr,
                  "stale_pool_access": "Assertion `!blocks[i].available' failed" in result.stderr,
                  "null_access": "runtime error: member access within null pointer" in result.stderr,
                  "double_lock": "Assertion `!p->held' failed" in result.stderr}
    if expected:
        require(result.returncode != 0 and any(signatures[key] for key in expected),
                label + " did not reproduce the required failure:\n" + result.stderr)
    else:
        require(result.returncode == 0, label + " unexpected failure:\n" + result.stderr)
    return {"case": label, "exit": result.returncode, "expected_failure": bool(expected), **signatures}


def lifetime_cases(sources, cc, area):
    old = sources["pristine"]
    fixed = sources["complete"]
    host_name, qmu_name = BASE + "musb_host.c", BASE + "mtk_qmu.c"
    host, qmu = fixed[host_name].decode(), fixed[qmu_name].decode()
    require(old[host_name].count(b"kfree(qh);") == 6, "original free inventory differs")
    require(host.count("kfree(qh);") == 2 and host.count("musb_qh_retire(qh);") == 6,
            "final free/retirement inventory differs")
    require(host.count("qh = kzalloc(sizeof(*qh), GFP_ATOMIC);") == 1, "allocator inventory differs")
    require("bool snapshot_current = true;" in host, "kernel-safe local identifier differs")
    bad_unit = area / "current-macro-negative.c"
    bad_unit.write_text(compose_lifetime(host.replace("snapshot_current", "current"), qmu, True))
    bad = subprocess.run([cc, "-std=c11", "-fsyntax-only", "-DHAS_FIX=1", str(bad_unit)],
                         capture_output=True, text=True, timeout=30)
    (area / "current-macro-negative.log").write_text(bad.stdout + bad.stderr)
    require(bad.returncode != 0 and "get_current" in bad.stderr and "initialized like a variable" in bad.stderr,
            "current-macro compiler regression was not detected")

    versions = {"original": (old[host_name].decode(), old[qmu_name].decode(), False),
                "host-only": (host, old[qmu_name].decode(), True),
                "complete": (host, qmu, True), "complete-noqmu": (host, qmu, True)}
    results = []
    for name, (host_source, qmu_source, is_fixed) in versions.items():
        qmu_enabled = name != "complete-noqmu"
        binary = compile_model(cc, area, "lifetime-" + name,
                               compose_lifetime(host_source, qmu_source, is_fixed),
                               [f"-DHAS_FIX={int(is_fixed)}", f"-DCONFIG_MTK_MUSB_QMU_SUPPORT={int(qmu_enabled)}"])
        scenarios = list(range(11)) + [16, 17]
        if name.startswith("complete"):
            scenarios += list(range(11, 16))
        if not qmu_enabled:
            scenarios = [item for item in scenarios if item not in (8, 9)]
        for scenario in scenarios:
            for direction in (0, 128):
                if scenario == 8 and direction != 128 or scenario == 9 and direction != 0:
                    continue
                for ready in (0, 1):
                    if scenario in (0, 6, 7, 10) and ready == 0:
                        continue
                    pools = (1,) if scenario == 15 else ((0, 1) if scenario in (2, 3, 4, 5, 8, 9) else (0,))
                    for pool in pools:
                        fail = (name == "original" and scenario in (2, 3, 4, 5, 8, 9, 10)
                                or name == "host-only" and scenario in (8, 9))
                        # No post-callback dereference occurs in the old ready0
                        # dequeue path; the separate reuse assertion still fails.
                        if name == "original" and scenario == 4 and ready == 0 and pool == 0:
                            fail = False
                        expected = None
                        if fail:
                            if scenario == 10:
                                expected = ("null_access",)
                            elif pool:
                                expected = ("stale_pool_access",) if name == "host-only" else ("premature_reuse",)
                            else:
                                expected = ("uaf",)
                        label = f"lifetime-{name}-s{scenario}-d{direction}-r{ready}-pool{pool}"
                        results.append(run_case(binary, area, label, (scenario, direction, ready, pool),
                                                expected=expected))
    require(len(results) == 272, "lifetime case coverage differs")
    return results


def enqueue_cases(sources, cc, area):
    path = BASE + "musb_host.c"
    versions = (("original", sources["pristine"][path], False, False),
                ("lifetime-only", sources["lifetime"][path], True, False),
                ("complete", sources["complete"][path], True, True))
    results = []
    for name, raw, has_lifetime, fixed_enqueue in versions:
        for qmu in (0, 1):
            binary = compile_model(cc, area, f"enqueue-{name}-qmu{qmu}",
                                   compose_enqueue(raw.decode(), has_lifetime),
                                   [f"-DHAS_D31={int(has_lifetime)}", f"-DFIXED_ENQUEUE={int(fixed_enqueue)}",
                                    f"-DCONFIG_MTK_MUSB_QMU_SUPPORT={qmu}"])
            for case in range(9):
                for direction in (0, 128):
                    for mult in ((2, 3) if case in (0, 1) else (1,)):
                        label = f"enqueue-{name}-qmu{qmu}-case{case}-d{direction}-mult{mult}"
                        results.append(run_case(binary, area, label, (case, direction, mult),
                            expected=("double_lock",) if case == 0 and not fixed_enqueue else None))
    require(len(results) == 132, "enqueue case coverage differs")
    return results


def execute(sources, cc, area):
    compiler = subprocess.run([cc, "--version"], capture_output=True, text=True, check=True, timeout=5)
    results = lifetime_cases(sources, cc, area) + enqueue_cases(sources, cc, area)
    summary = {"qualification": "native source-function simulation; not kernel binary or hardware",
               "commit": sources["source"]["commit"], "references": sources["references"],
               "compiler": compiler.stdout.splitlines()[0],
               "patches": [{key: patch[key] for key in ("path", "bytes", "sha256")}
                           for patch in sources["manifest"]["patches"]],
               "cases": len(results), "required_prefailures": sum(item["expected_failure"] for item in results),
               "lifetime_complete_pass": sum(item["case"].startswith("lifetime-complete-s") for item in results),
               "lifetime_noqmu_pass": sum(item["case"].startswith("lifetime-complete-noqmu-") for item in results),
               "enqueue_complete_pass": sum(item["case"].startswith("enqueue-complete-") for item in results),
               "current_macro_old_name_rejected": True}
    (area / "results.json").write_text(json.dumps({"summary": summary, "cases": results}, indent=2) + "\n")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--git", required=True, type=Path, help="existing local kernel Git cache; never fetched")
    parser.add_argument("--profile", default=PROFILE, help="maintained kernel profile component")
    parser.add_argument("--cc", default="cc", help="native C compiler with address/undefined sanitizers")
    parser.add_argument("--keep-output", action="store_true", help="retain the private temporary diagnostic directory")
    args = parser.parse_args(argv)
    area = None
    try:
        require(shutil.which(args.cc) is not None, "native C compiler is required")
        sources = load_sources(args.git, component=args.profile)
        area = Path(tempfile.mkdtemp(prefix="dkit-kernel-usb-"))
        summary = execute(sources, args.cc, area)
        if args.keep_output:
            summary["output"] = str(area)
        else:
            shutil.rmtree(area)
            area = None
        print(json.dumps(summary, indent=2))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print("kernel USB model: " + str(error), file=sys.stderr)
        if area is not None:
            print("diagnostic output retained: " + str(area), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
