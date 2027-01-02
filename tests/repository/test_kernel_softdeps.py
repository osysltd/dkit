"""Canonical source-owned module softdeps; strict existing metadata admission stays intact."""
import argparse
import copy
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'system/kernel'))
import early
from inputs import diffs, verify

PROFILE = 'system/kernel/devices/vidofnir'
PATCH = 'patches/module-softdep-names.patch'
OWNERS = {
    'drivers/misc/mediatek/slbc/slbc_mt6895.c': ('slbc_mt6895', 'tinysys-scmi'),
    'drivers/misc/mediatek/sspm/v3/sspm_helper.c': ('sspm_v3', 'tinysys-scmi'),
    **{'drivers/misc/mediatek/dcm/' + platform + '_dcm_internal.c': (platform + '_dcm', 'mtk_dcm')
       for platform in ('mt6789', 'mt6853', 'mt6873', 'mt6879', 'mt6895')},
}


def declaration(data):
    values = re.findall(rb'^MODULE_SOFTDEP\("([^"\n]*)"\);$', data, re.M)
    diffs.require(len(values) == 1, 'one exact source softdep declaration required')
    return values[0]


def canonical(data, dependency):
    value = declaration(data)
    diffs.require(re.fullmatch(rb'pre: [A-Za-z0-9_-]+', value) and value == ('pre: ' + dependency).encode(),
                  'canonical ASCII separator and bare dependency name required')
    return value


def metadata(owner, value):
    return ('softdep ' + owner + ' ').encode() + value + b'\n'


def images():
    owner = ROOT / PROFILE
    manifest = verify.read(diffs.regular(owner, verify.MANIFEST))
    entry, = [item for item in manifest['patches'] if item['path'] == PATCH]
    data = diffs.regular(owner, PATCH).read_bytes()
    diffs.require(len(data) == entry['bytes'] and diffs.digest(data) == entry['sha256'], 'softdep patch identity differs')
    diffs.require(len(entry['files']) == len(OWNERS) and {item['path'] for item in entry['files']} == set(OWNERS),
                  'softdep owning file set differs')
    before, after = {}, {}
    for path, created, hunks in diffs.parse(data):
        diffs.require(path in OWNERS and not created and len(hunks) == 1, 'one existing-file hunk per softdep owner required')
        start, previous, updated = hunks[0]
        # Only generated padding plus the small declared diff contexts are used;
        # no maintained copy of an upstream implementation is needed by fixtures.
        before[path] = b'/* independent fixture padding */\n' * start + b''.join(previous) + b'/* fixture end */\n'
        after[path] = b'/* independent fixture padding */\n' * start + b''.join(updated) + b'/* fixture end */\n'
        old, new = declaration(before[path]), canonical(after[path], OWNERS[path][1])
        diffs.require(after[path] == before[path].replace(old, new, 1), 'only the one softdep string may change')
    diffs.require(set(before) == set(OWNERS), 'incomplete softdep patch')
    return manifest, entry, data, before, after


def source_check(repository):
    manifest, entry, data, _, _ = images()
    source = manifest['source']
    series = verify.series(ROOT / PROFILE, manifest)
    states = {}
    for _, dependency, prerequisite in verify.patch_dependencies(ROOT, PROFILE, manifest, series):
        verify.check_git(repository, source, dependency, prerequisite, states=states)
    verify.check_git(repository, source, manifest, series, states=states)
    records = []
    original_images = {}
    for path, (owner, dependency) in OWNERS.items():
        before = diffs.original(repository, source['commit'], path, False)
        after = states[path]
        original_images[path] = before
        old, new = declaration(before), canonical(after, dependency)
        diffs.require(before.count(old) == 1 and after == before.replace(old, new, 1), 'other owner bytes/API changed')
        try:
            early.softdeps(metadata(owner, old))
        except ValueError as error:
            rejected = str(error)
        else:
            raise ValueError('original malformed softdep unexpectedly admitted')
        admitted = early.softdeps(metadata(owner, new))
        diffs.require(admitted == {early.key(owner): {'pre': [early.key(dependency)], 'post': []}},
                      'canonical softdep graph differs')
        records.append({'path': path, 'owner': owner, 'original': old.decode(), 'original_rejected': rejected,
                        'canonical': new.decode(), 'graph': admitted, 'other_bytes_unchanged': True})
    applied, images_after = diffs.apply_patch(PATCH, data, lambda path, created: original_images[path], expected=entry['files'])
    diffs.require(applied == entry['files'] and all(images_after[path] == states[path] for path in OWNERS),
                  'strict source application differs')
    return {'scope': 'exact_pinned_sources_and_existing_metadata_admission_not_compilation',
            'source': source, 'patch': entry, 'owners': records, 'hardware': False}


class KernelSoftdeps(unittest.TestCase):
    def test_all_seven_original_declarations_fail_existing_metadata_admission(self):
        _, _, _, before, _ = images()
        for path, (owner, _) in OWNERS.items():
            with self.subTest(path=path), self.assertRaises(ValueError):
                early.softdeps(metadata(owner, declaration(before[path])))

    def test_all_seven_canonical_declarations_admit_the_exact_dependency_graph(self):
        _, _, _, _, after = images()
        for path, (owner, dependency) in OWNERS.items():
            with self.subTest(path=path):
                value = canonical(after[path], dependency)
                self.assertEqual(early.softdeps(metadata(owner, value)),
                                 {early.key(owner): {'pre': [early.key(dependency)], 'post': []}})

    def test_source_contract_rejects_nbsp_adjacent_group_and_dot_ko_suffix(self):
        for value in (b'pre:\xc2\xa0tinysys-scmi', b'pre:tinysys-scmi', b'pre: tinysys-scmi.ko'):
            raw = b'MODULE_SOFTDEP("' + value + b'");\n'
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'ASCII separator and bare'):
                canonical(raw, 'tinysys-scmi')

    def test_shared_strict_hunks_preserve_all_other_fixture_bytes(self):
        _, _, data, before, after = images()
        records, applied = diffs.apply_patch(PATCH, data, lambda path, created: before[path])
        self.assertEqual(applied, after)
        self.assertEqual(len(records), 7)
        for path in OWNERS:
            self.assertEqual(after[path].replace(declaration(after[path]), declaration(before[path]), 1), before[path])

    def test_wrong_preimage_offsets_reapplication_and_wrong_identity_fail_without_partial_writes(self):
        _, _, data, before, after = images()
        first = next(iter(OWNERS))
        wrong = dict(before)
        wrong[first] = before[first].replace(b'MODULE_SOFTDEP', b'MODULE_SOFTXXX', 1)
        offset = dict(before)
        offset[first] = b'/* shifted */\n' + before[first]
        for supplied in (wrong, offset, after):
            snapshot = dict(supplied)
            with self.subTest(first=supplied[first][-90:]), self.assertRaises(ValueError):
                diffs.apply_patch(PATCH, data, lambda path, created: supplied[path])
            self.assertEqual(supplied, snapshot)
        records, _ = diffs.apply_patch(PATCH, data, lambda path, created: before[path])
        records[0]['beforeSha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'intermediate SHA-256 differs'):
            diffs.apply_patch(PATCH, data, lambda path, created: before[path], expected=records)

    def test_shared_series_rejects_patch_bytes_and_undeclared_owner_paths(self):
        _, entry, data, before, _ = images()
        records, _ = diffs.apply_patch(PATCH, data, lambda path, created: before[path])
        item = copy.deepcopy(entry)
        item['files'] = records
        with tempfile.TemporaryDirectory(prefix='kernel-softdep-series-') as name:
            owner = Path(name)
            (owner / 'patches').mkdir()
            target = owner / PATCH
            target.write_bytes(data)
            self.assertEqual(len(verify.series(owner, {'patches': [item]})), 1)
            target.write_bytes(data + b'\n')
            with self.assertRaisesRegex(ValueError, 'patch bytes differ'):
                verify.series(owner, {'patches': [item]})
            target.write_bytes(data)
            item['files'][0]['path'] = 'different-owner.c'
            with self.assertRaisesRegex(ValueError, 'undeclared path'):
                verify.series(owner, {'patches': [item]})


if __name__ == '__main__':
    if '--git' in sys.argv:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--git', required=True, type=Path)
        options = parser.parse_args()
        print(json.dumps(source_check(options.git), indent=2))
    else:
        unittest.main()
