"""TCPC readiness gate: structural default checks and explicit pinned actual-C probe."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
import diffs

COMMIT = '51a647e4f350877a48a595916bd0ee77d2f63f7f'
SOURCE = 'drivers/power/supply/pd_policy_manager.c'
CALLER = 'drivers/power/supply/pd_pe_policy.c'
PATCH = ROOT / 'system/kernel/devices/vidofnir/patches/charger-tcpc-readiness.patch'
BEFORE = '8de3d394c9878342cdab1a567adf4cbad64a60cd1b926fce3fce06be76627356'
AFTER = '25ecc45a8ab39cff0fb6bce828df22788878007091b47b7ddfde7bff1caff51e'
PATCH_SHA = 'c3417ad90b50c8def1f59e6b2825a0591de92332317a7da926be2e47a11cfcae'


def checked_after(raw):
    diffs.require(hashlib.sha256(raw).hexdigest() == BEFORE, 'wrong pinned charger preimage')
    patch = PATCH.read_bytes()
    diffs.require(len(patch) == 441 and hashlib.sha256(patch).hexdigest() == PATCH_SHA, 'charger patch identity')
    records, images = diffs.apply_patch('charger-tcpc-readiness.patch', patch,
                                       lambda name, new: raw if name == SOURCE and not new else None)
    diffs.require(set(images) == {SOURCE} and len(records) == 1, 'charger patch scope')
    after = images[SOURCE]
    diffs.require(hashlib.sha256(after).hexdigest() == AFTER, 'charger postimage')
    return after


def function(raw, signature):
    start = raw.index(signature)
    opening = raw.index(b'{', start)
    depth = 1
    index = opening + 1
    while depth and index < len(raw):
        depth += (raw[index] == ord('{')) - (raw[index] == ord('}'))
        index += 1
    diffs.require(depth == 0, 'unbalanced charger function')
    return raw[start:index] + b'\n'


PRELUDE = r'''
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
struct work_struct { int unused; };
struct usbpd_pm { void *usb_psy, *tcpc; int psy_change_lock;
 bool psy_change_running; struct work_struct usb_psy_change_work; };
static struct usbpd_pm state, *__pdpm;
static int state_value, usb_available, tcpc_available, queues, unsafe, cp_checks;
#define PDPE_WORK_PE_NOT_SUPPORT 1
#define PDPE_WORK_PD_CHECK 2
#define pr_err(...) ((void)0)
#define spin_lock_irqsave(p,f) do { (void)(p); (f)=0; } while(0)
#define spin_unlock_irqrestore(p,f) do { (void)(p); (void)(f); } while(0)
static int usbpd_pm_get_connet_state(struct usbpd_pm *p) { (void)p; return state_value; }
static void usbpd_check_cp_psy(struct usbpd_pm *p) { (void)p; cp_checks++; }
static void usbpd_check_usb_psy(struct usbpd_pm *p) {
 if (!p->usb_psy && usb_available) p->usb_psy=&usb_available;
}
static void usbpd_check_tcpc(struct usbpd_pm *p) {
 if (!p->tcpc && tcpc_available) p->tcpc=&tcpc_available;
}
static void schedule_work(struct work_struct *w) {
 (void)w; queues++; if (!state.tcpc || !state.usb_psy) unsafe++;
}
'''

CASES = r'''
static int failures, cases;
static void check(const char *name,int expected,int rc) {
 cases++;
 if (queues!=expected || unsafe || rc || state_value!=PDPE_WORK_PD_CHECK) {
  failures++; printf("FAIL %s queues=%d unsafe=%d rc=%d\n",name,queues,unsafe,rc);
 }
}
static void reset(int usb,int tcpc) {
 memset(&state,0,sizeof(state)); __pdpm=&state; state_value=PDPE_WORK_PD_CHECK;
 usb_available=usb; tcpc_available=tcpc; queues=unsafe=cp_checks=0;
}
int main(void) {
 reset(1,0); check("missing_tcpc",0,usbpd_pm_schedule());
 reset(1,0); (void)usbpd_pm_schedule();
 tcpc_available=1; check("provider_later",1,usbpd_pm_schedule());
 reset(0,1); check("missing_usb",0,usbpd_pm_schedule());
 reset(0,0); check("missing_both",0,usbpd_pm_schedule());
 reset(1,1); check("ready",1,usbpd_pm_schedule());
 check("already_busy",1,usbpd_pm_schedule());
 state.psy_change_running=false; check("next_work",2,usbpd_pm_schedule());
 reset(1,1); state_value=PDPE_WORK_PE_NOT_SUPPORT;
 if (usbpd_pm_schedule()!=0 || queues!=1 || unsafe) failures++;
 cases++;
 reset(1,1); state_value=99;
 if (usbpd_pm_schedule()!=-1 || queues || cp_checks) failures++;
 cases++;
 reset(1,1); __pdpm=NULL;
 if (usbpd_pm_schedule()!=-1 || queues || cp_checks) failures++;
 cases++;
 printf("cases=%d failures=%d\n",cases,failures);
 return failures ? 1 : 0;
}
'''


def run_actual(repo):
    def git(name):
        return diffs.git(repo, 'show', COMMIT + ':' + name)
    raw, caller = git(SOURCE), git(CALLER)
    after = checked_after(raw)
    scheduler = function(raw, b'int usbpd_pm_schedule(void)')
    fixed = function(after, b'int usbpd_pm_schedule(void)')
    worker = function(raw, b'static void usb_psy_change_work(')
    diffs.require(worker == function(after, b'static void usb_psy_change_work('), 'worker behavior changed')
    diffs.require(scheduler.replace(b'if (pdpm->usb_psy)', b'if (pdpm->usb_psy && pdpm->tcpc)') == fixed,
                  'more than scheduler readiness changed')
    retry = function(caller, b'static void pd_detect_work(')
    diffs.require(re.search(rb'usbpd_pm_schedule\(\);\s*schedule_delayed_work', retry) is not None,
                  'caller no longer retries after unready provider')
    outputs = {}
    with tempfile.TemporaryDirectory(prefix='dkit-charger-model-') as name:
        folder = Path(name)
        for label, body in (('before', scheduler), ('after', fixed)):
            source, executable = folder / (label + '.c'), folder / label
            source.write_bytes(PRELUDE.encode() + body + CASES.encode())
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-O0', str(source), '-o', str(executable)],
                           check=True, capture_output=True, timeout=30)
            result = subprocess.run([str(executable)], capture_output=True, text=True, timeout=5)
            outputs[label] = {'exit': result.returncode, 'output': result.stdout.strip()}
    diffs.require(outputs['before']['exit'] == 1 and 'FAIL missing_tcpc' in outputs['before']['output'],
                  'original source did not expose missing-provider queue')
    diffs.require(outputs['after']['exit'] == 0 and outputs['after']['output'] == 'cases=10 failures=0',
                  'candidate charger regression failed')
    return {'status': 'actual_source_charger_model_pass', 'source_before': BEFORE, 'source_after': AFTER,
            'patch_sha256': PATCH_SHA, 'cases': 10, 'results': outputs,
            'kernel_build_performed': False, 'hardware_qualified': False}


class Contract(unittest.TestCase):
    def test_patch_changes_only_one_provider_admission_condition(self):
        raw = PATCH.read_bytes()
        self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()), (441, PATCH_SHA))
        changed = [line for line in raw.splitlines() if line[:1] in (b'+', b'-') and line[:3] not in (b'+++', b'---')]
        self.assertEqual(changed, [b'-    if (pdpm->usb_psy) {', b'+    if (pdpm->usb_psy && pdpm->tcpc) {'])

    def test_unknown_or_reapplied_source_cannot_enter_actual_model(self):
        for raw in (b'', b'not the pinned source'):
            with self.assertRaisesRegex(ValueError, 'wrong pinned charger preimage'):
                checked_after(raw)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git', type=Path)
    args, rest = parser.parse_known_args()
    if args.git:
        diffs.require(not rest, 'unexpected model arguments')
        print(json.dumps(run_actual(args.git), sort_keys=True))
    else:
        unittest.main(argv=[sys.argv[0], *rest])
