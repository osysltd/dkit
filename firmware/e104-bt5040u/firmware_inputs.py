"""Shared, bounded E104 application/DFU/source validation; Python standard library only."""
import copy
import hashlib
import json
from pathlib import Path
import re
import stat
import struct
import zipfile


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def unique(pairs):
    result = {}
    for name, value in pairs:
        require(name not in result, 'duplicate JSON field: ' + name)
        result[name] = value
    return result


def build_identity(manifest):
    actual = manifest['build']['identity']
    count = actual['inputPatchCount']
    require(count == 13 and len(manifest['patches']) == count + 1 and
            manifest['patches'][-1]['path'] == 'patches/14-build-identity.patch', 'identity patch boundary differs')
    record = {'source': manifest['source'], 'submodules': manifest['build']['submoduleSources'],
              'archives': manifest['archives'], 'patches': manifest['patches'][:count], 'board': manifest['build']['board']}
    identity = hashlib.sha256(json.dumps(record, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    require(actual == {'author': 'Romain Cayre', 'version': [1, 1, 6],
                       'url': manifest['source']['repository'] + '#dkit-' + identity,
                       'inputsSha256': identity, 'inputPatchCount': count}, 'declared build identity differs')
    require(len(actual['url'].encode()) < 256 and len(actual['author'].encode()) < 64, 'device metadata exceeds wire bounds')
    return actual



def memory_map(symbols, layout):
    values = {}
    for name in ('__HeapBase', '__HeapLimit', '__StackLimit', '__StackTop'):
        match = re.findall(r'^([0-9a-fA-F]+)\s+[A-Za-z]\s+' + name + r'$', symbols, re.M)
        require(len(match) == 1, 'target memory symbol missing or duplicated: ' + name)
        values[name] = int(match[0], 16)
    ram = layout['ram']
    require(values['__HeapLimit'] - values['__HeapBase'] == layout['heap'], 'target heap size differs')
    require(values['__StackTop'] - values['__StackLimit'] == layout['stack'], 'target stack size differs')
    require(ram['start'] <= values['__HeapBase'] <= values['__HeapLimit'] <= values['__StackLimit'] and
            values['__StackTop'] == ram['start'] + ram['length'], 'target memory regions overlap or leave board bounds')
    return values



def vector(data, layout):
    require(len(data) >= 8 and len(data) <= layout['flash']['length'], 'application size exceeds board layout')
    stack, reset = struct.unpack_from('<II', data)
    start = layout['flash']['start']
    ram = layout['ram']
    require(ram['start'] <= stack <= ram['start'] + ram['length'] and stack % 8 == 0, 'initial stack is outside board RAM')
    require(reset & 1 and start <= (reset & ~1) < start + len(data), 'reset vector is outside application')
    return {'initial_stack': stack, 'reset_vector': reset, 'application_start': start, 'bytes': len(data)}



def policy(manifest):
    expected = {'hardwareVersion': 52, 'softdeviceRequirements': [0], 'debugMode': True,
                'applicationVersion': 4294967295, 'bootValidation': 'generated-crc', 'unsigned': True}
    require(manifest['build']['dfu']['policy'] == expected, 'DFU metadata policy differs from delivered application contract')
    actual = manifest['build']['dfu']['policy']
    require(type(actual['debugMode']) is bool and type(actual['unsigned']) is bool and
            type(actual['hardwareVersion']) is int and type(actual['applicationVersion']) is int and
            all(type(value) is int for value in actual['softdeviceRequirements']), 'DFU policy field types differ')
    require(manifest['build']['dfu']['command'] == ['pkg', 'generate', '--hw-version', '52', '--sd-req', '0x00',
                                                   '--debug-mode', '--application', 'nrf52840_xxaa.hex', 'butterfly-fwupgrade.zip'],
            'DFU command contract differs')
    return expected



def compiled_input(receipt, manifest):
    require(receipt['status'] == 'built-candidate-not-installed', 'expected a completed candidate receipt')
    current = copy.deepcopy(manifest)
    current['build']['dfu'] = receipt['dfu']
    previous = hashlib.sha256((json.dumps(current, indent=2) + '\n').encode()).hexdigest()
    require(previous == receipt['manifest_sha256'], 'manifest changed beyond DFU packaging inputs')
    expected = {'source': {**manifest['source'], 'submodules': manifest['submodules']},
                'submodules': manifest['build']['submoduleSources'], 'patches': manifest['patches'],
                'identity': build_identity(manifest)}
    require(all(receipt['sources'][name] == value for name, value in expected.items()), 'compilation source identity differs')
    require(receipt['archives'] == manifest['archives'] and receipt['compiler_version'] == '14.3.1', 'compilation archive/compiler identity differs')
    memory = receipt['target_evidence']['memory_map']
    symbols = ''.join(f'{value:x} A {name}\n' for name, value in memory.items())
    memory_map(symbols, manifest['build'])
    require(receipt['application_start'] == manifest['build']['flash']['start'] == 0x1000, 'application origin differs')
    return {'original_manifest_sha256': previous, 'application_inputs_sha256': expected['identity']['inputsSha256'],
            'manifest_changed': previous != hashlib.sha256((json.dumps(manifest, indent=2) + '\n').encode()).hexdigest(),
            'accepted_manifest_difference': 'build.dfu only; exact prior manifest reconstructed',
            'firmware_recompiled': False}



def varint(data, offset):
    value = 0
    for shift in range(0, 70, 7):
        require(offset < len(data), 'truncated DFU varint')
        byte = data[offset]
        offset += 1
        require(shift < 63 or byte <= 1, 'DFU varint exceeds64bits')
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
    raise ValueError('DFU varint too long')



def fields(data):
    require(isinstance(data, bytes) and len(data) <= 512, 'DFU metadata exceeds bounded format')
    result, offset = {}, 0
    while offset < len(data):
        tag, offset = varint(data, offset)
        number, wire = tag >> 3, tag & 7
        require(0 < number <= 0x1FFFFFFF and number not in result, 'duplicate/invalid DFU field')
        if wire == 0:
            value, offset = varint(data, offset)
        elif wire == 2:
            size, offset = varint(data, offset)
            require(size <= len(data) - offset, 'truncated DFU bytes field')
            value, offset = data[offset:offset + size], offset + size
        else:
            raise ValueError('unexpected DFU wire type')
        result[number] = value
    return result



def metadata(data, application):
    packet = fields(data)
    require(set(packet) == {1}, 'expected delivered unsigned DFU command format')
    command = fields(packet[1])
    require(set(command) == {1, 2} and command[1] == 1, 'expected DFU INIT application command')
    init = fields(command[2])
    require(set(init) == set(range(1, 11)), 'DFU init fields differ')
    expected = {1: 0xFFFFFFFF, 2: 52, 3: b'\x00', 4: 0, 5: 0, 6: 0, 7: len(application), 9: 1}
    require(all(init[key] == value for key, value in expected.items()), 'DFU metadata policy/size differs')
    digest = hashlib.sha256(application).digest()
    require(fields(init[8]) == {1: 3, 2: digest[::-1]}, 'DFU application hash differs')
    require(fields(init[10]) == {1: 1, 2: b''}, 'DFU generated-CRC boot validation differs')
    return {'unsigned': True, 'opcode': 1, 'hardware_version': 52, 'firmware_version': 0xFFFFFFFF,
            'softdevice_requirements': [0], 'debug_mode': True, 'application_bytes': len(application),
            'application_sha256': digest.hex(), 'boot_validation': 'generated-crc-empty',
            'dat_sha256': hashlib.sha256(data).hexdigest(), 'dat_bytes': len(data)}



def hex_application(path, origin, size):
    require(path.stat().st_size <= 8 << 20 and 0 < size <= 0xDF000, 'HEX input exceeds board budget')
    result, seen, upper, ended = bytearray(b'\xff' * size), set(), 0, False
    for line in path.read_text().splitlines():
        require(not ended and line.startswith(':') and len(line) <= 521, 'invalid HEX record')
        raw = bytes.fromhex(line[1:])
        require(len(raw) >= 5 and len(raw) == raw[0] + 5 and sum(raw) % 256 == 0, 'HEX checksum/length differs')
        count, address, kind, value = raw[0], int.from_bytes(raw[1:3], 'big'), raw[3], raw[4:-1]
        if kind == 0:
            for index, byte in enumerate(value):
                target = upper + address + index
                require(origin <= target < origin + size and target not in seen, 'HEX address overlap/outside application')
                seen.add(target)
                result[target - origin] = byte
        elif kind in (2, 4):
            require(count == 2 and address == 0, 'invalid HEX address extension')
            upper = int.from_bytes(value, 'big') << (4 if kind == 2 else 16)
        elif kind in (3, 5):
            require(count == 4 and address == 0, 'invalid HEX entry record')
        elif kind == 1:
            require(count == address == 0, 'invalid HEX EOF')
            ended = True
        else:
            raise ValueError('unsupported HEX record')
    require(ended and seen and min(seen) == origin and max(seen) == origin + size - 1, 'HEX application span differs')
    return bytes(result)



def verify_package(path, application):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 2 << 20, 'invalid DFU ZIP')
    names = {'manifest.json', 'butterfly-candidate.bin', 'butterfly-candidate.dat'}
    limits = {'manifest.json': 1024, 'butterfly-candidate.bin': len(application), 'butterfly-candidate.dat': 512}
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        require(len(entries) == 3 and {item.filename for item in entries} == names, 'DFU ZIP members differ')
        require(all(item.file_size <= limits[item.filename] and not item.flag_bits & 1 and not item.is_dir() and
                    stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG) for item in entries),
                'DFU ZIP member bounds/type differ')
        declaration = json.loads(archive.read('manifest.json'), object_pairs_hook=unique)
        require(declaration == {'manifest': {'application': {'bin_file': 'butterfly-candidate.bin', 'dat_file': 'butterfly-candidate.dat'}}},
                'DFU package manifest differs')
        packaged, dat = archive.read('butterfly-candidate.bin'), archive.read('butterfly-candidate.dat')
        require(packaged == application, 'official package contains a different application')
        observed = metadata(dat, application)
        hashes = {item.filename: {'bytes': item.file_size, 'sha256': hashlib.sha256(archive.read(item)).hexdigest()} for item in entries}
    return dat, observed, hashes


MAX_JSON = 1 << 20
PACKAGE_FIELDS = {'schema', 'status', 'application_output', 'packaging_recipe_revision', 'environment_policy',
                  'application_receipt_sha256', 'compilation_compatibility', 'original_compilation',
                  'current_manifest_sha256', 'application_identity', 'tool', 'tool_version_output', 'policy',
                  'metadata', 'members', 'network_isolation', 'zip_reproducibility', 'command', 'verification', 'files'}
APPLICATION_FIELDS = {'application_start', 'archives', 'build_command', 'bytes', 'compilation', 'compiler_version',
                      'dfu', 'files', 'host', 'initial_stack', 'licenses', 'manifest_sha256', 'post_validation',
                      'reset_vector', 'sources', 'status', 'target_evidence', 'verification'}
PACKAGE_FILES = {'LICENSE.nrfutil.txt': 16384, 'application-receipt.json': MAX_JSON,
                 'butterfly-candidate.bin': 0xDF000, 'butterfly-candidate.dat': 512,
                 'butterfly-candidate.hex': 8 << 20, 'butterfly-matching.zip': 2 << 20}


def same(actual, expected):
    # JSON comparison preserves the protocol's bool/integer distinction.
    return json.dumps(actual, sort_keys=True, separators=(',', ':')) == json.dumps(expected, sort_keys=True, separators=(',', ':'))


def identity(data):
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def read_file(path, limit):
    path = Path(path).absolute()
    require('..' not in path.parts, 'traversal in firmware input path')
    for item in (path, *path.parents):
        require(not item.is_symlink(), 'linked firmware input path')
    info = path.stat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit, 'expected bounded regular firmware input: '+path.name)
    with path.open('rb') as stream:
        data = stream.read(limit+1)
    require(len(data) == info.st_size and len(data) <= limit, 'firmware input changed size during read')
    return data


def document(data):
    result = json.loads(data.decode('utf-8'), object_pairs_hook=unique,
                        parse_constant=lambda value: (_ for _ in ()).throw(ValueError('nonfinite JSON value')))
    require(isinstance(result, dict), 'firmware receipt must be an object')
    return result


def record(value, limit):
    require(isinstance(value, dict) and set(value) == {'bytes', 'sha256'} and type(value['bytes']) is int and
            0 < value['bytes'] <= limit and isinstance(value['sha256'], str) and
            re.fullmatch('[a-f0-9]{64}', value['sha256']), 'invalid firmware file identity')
    return value


def load_package(directory, manifest_path):
    """Return immutable (init, app) bytes after closed current-package admission.

    All referenced files are fixed names inside this directory. Receipt build
    commands/source paths are provenance text, never filesystem instructions.
    The trusted component manifest selects the current source/board identity;
    informational firmware URL is not device or binary attestation.
    """
    directory = Path(directory).absolute()
    require(directory.is_dir() and '..' not in directory.parts, 'package directory missing or unsafe')
    for path in (directory, *directory.parents):
        require(not path.is_symlink(), 'linked package directory')
    expected_names = set(PACKAGE_FILES)|{'package-receipt.json'}
    names = set()
    for path in directory.iterdir():
        names.add(path.name)
        require(len(names) <= len(expected_names), 'unexpected package directory entries')
    require(names == expected_names, 'package directory must contain the exact completed packager output')
    manifest_raw = read_file(manifest_path, MAX_JSON)
    manifest = document(manifest_raw)
    require(set(manifest) == {'source', 'toolchain', 'submodules', 'patches', 'archives', 'build'}, 'firmware manifest fields differ')
    layout = manifest['build']
    require(isinstance(layout, dict) and set(layout) == {'board', 'target', 'flash', 'ram', 'heap', 'stack', 'submoduleSources', 'dfu', 'identity'} and
            layout['board'] == 'BOARD_PCA10059' and layout['target'] == 'nrf52840_xxaa' and
            layout['flash'] == {'start': 0x1000, 'length': 0xDF000} and
            layout['ram'] == {'start': 0x20000008, 'length': 0x3FF00}, 'unsupported dongle board/layout')
    selected_identity = build_identity(manifest)
    expected_policy = policy(manifest)
    package_raw = read_file(directory/'package-receipt.json', MAX_JSON)
    package = document(package_raw)
    require(set(package) == PACKAGE_FIELDS and type(package['schema']) is int and package['schema'] == 1 and
            package['status'] == 'packaged-candidate-not-installed' and
            type(package['packaging_recipe_revision']) is int and package['packaging_recipe_revision'] == 2,
            'expected a completed current candidate-package receipt')
    require(re.fullmatch('[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}', package['application_output']), 'invalid application output identifier')
    require(package['current_manifest_sha256'] == identity(manifest_raw)['sha256'] and
            same(package['application_identity'], selected_identity), 'candidate source manifest/identity differs')
    require(same(package['policy'], expected_policy) and same(package['tool'], layout['dfu']['tool']),
            'candidate package policy/tool differs')
    require(same(package['verification'], {'device_write': False, 'bootloader_acceptance': False, 'radio_qualification': False}) and
            same(package['environment_policy'], {'home': 'inherited-unchanged', 'cwd': 'private-stage',
                'tmpdir': 'private-stage/tmp', 'outputs': 'explicit-private-stage/result'}), 'candidate package provenance fields differ')
    require(isinstance(package['files'], dict) and set(package['files']) == set(PACKAGE_FILES), 'candidate package file inventory differs')
    files = {}
    for name, limit in PACKAGE_FILES.items():
        declared = record(package['files'][name], limit)
        files[name] = read_file(directory/name, limit)
        require(same(identity(files[name]), declared), 'candidate file identity differs: '+name)
    require(package['application_receipt_sha256'] == identity(files['application-receipt.json'])['sha256'],
            'application receipt identity differs')
    application = document(files['application-receipt.json'])
    require(set(application) == APPLICATION_FIELDS, 'application receipt fields differ')
    require(isinstance(application['sources'], dict) and isinstance(application['files'], dict) and
            isinstance(application['compilation'], dict) and isinstance(application['target_evidence'], dict),
            'application receipt records have invalid types')
    memory = application['target_evidence'].get('memory_map')
    require(isinstance(memory, dict) and set(memory) == {'__HeapBase', '__HeapLimit', '__StackLimit', '__StackTop'} and
            all(type(value) is int for value in memory.values()), 'application memory map differs')
    coupling = compiled_input(application, manifest)
    require(same(package['compilation_compatibility'], coupling) and
            same(package['original_compilation'], application['compilation']), 'compiled application provenance differs')
    app, init = files['butterfly-candidate.bin'], files['butterfly-candidate.dat']
    observed_vector = vector(app, layout)
    require(all(application.get(name) == value for name, value in observed_vector.items()), 'application target vector differs')
    require(selected_identity['url'].encode() in app, 'selected firmware identity bytes absent')
    for name in ('butterfly-candidate.bin', 'butterfly-candidate.hex'):
        require(same(application['files'][name], identity(files[name])), 'compiled application file differs: '+name)
    require(hex_application(directory/'butterfly-candidate.hex', 0x1000, len(app)) == app, 'candidate HEX differs from application')
    observed = metadata(init, app)
    require(same(package['metadata'], observed), 'candidate DFU metadata differs')
    try:
        zipped_init, zipped_metadata, members = verify_package(directory/'butterfly-matching.zip', app)
    except zipfile.BadZipFile as error:
        raise ValueError('invalid candidate DFU ZIP') from error
    require(zipped_init == init and same(zipped_metadata, observed) and same(package['members'], members),
            'candidate DFU ZIP differs from selected pair')
    notice = layout['dfu']['tool']['license']
    require(same(identity(files['LICENSE.nrfutil.txt']), {key: notice[key] for key in ('bytes', 'sha256')}), 'candidate license differs')
    # Ensure path-based HEX/ZIP checks did not race a changing package directory.
    require(read_file(manifest_path, MAX_JSON) == manifest_raw and
            read_file(directory/'package-receipt.json', MAX_JSON) == package_raw, 'candidate provenance changed during admission')
    for name, limit in PACKAGE_FILES.items():
        require(read_file(directory/name, limit) == files[name], 'candidate input changed during admission: '+name)
    return init, app

