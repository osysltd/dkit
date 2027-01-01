"""Passive backend inventory; software evidence is not hardware qualification."""
import importlib.metadata
import os
import re
import subprocess
from lib import session
from lib.cards import apdu, type4

VERSION = 2
EVIDENCE = ('source', 'simulation', 'documented', 'hardware', 'user_reported')
USB_ROOT = '/sys/bus/usb/devices'

def check(value):
    """Strict schema for saved capability evidence; support is not qualification."""
    from lib.cards import capture
    capture.fields(value, 'format schema_version backend fixture_alias device_profile os_build kernel daemon_version plugin_version client_version interface_version adapter_interface_version supported_modes supported_technologies capabilities')
    capture.need(value['format'] == 'dkit-nfc-capabilities' and type(value['schema_version']) is int and value['schema_version'] == VERSION)
    capture.need(capture.code(value['backend']) and capture.code(value['fixture_alias']))
    for key in ('device_profile', 'os_build', 'kernel'):
        capture.need(value[key] is None or isinstance(value[key], str) and len(value[key]) <= 1024)
    for key in ('plugin_version', 'client_version'):
        capture.need(value[key] is None or isinstance(value[key], str) and 0 < len(value[key]) <= 128)
    for key in ('daemon_version', 'interface_version', 'adapter_interface_version', 'supported_modes', 'supported_technologies'):
        capture.need(value[key] is None or type(value[key]) is int and 0 <= value[key] < 1 << 32)
    capture.need(isinstance(value['capabilities'], list) and len(value['capabilities']) <= 256)
    seen = set()
    for item in value['capabilities']:
        capture.fields(item, 'id status reason evidence basis observed role technology software_version device_version reference qualification_reference qualified max_command_bytes max_response_bytes max_application_bytes')
        capture.need(capture.code(item['id']) and item['id'] not in seen and capture.code(item['reason']))
        capture.need(item['status'] in ('supported', 'unsupported', 'unknown') and item['evidence'] in EVIDENCE)
        capture.need(item['basis'] in ('source_inspection', 'passive_query', 'qualification', 'unestablished'))
        capture.need(type(item['observed']) is bool and item['role'] in ('reader', 'listener', 'both', 'none'))
        capture.need(item['technology'] in ('unknown', 'iso14443_a', 'iso14443_b', 'iso_dep', 'felica', 'iso15693', 'any'))
        capture.need(isinstance(item['reference'], str) and 0 < len(item['reference']) <= 256)
        for key in ('software_version', 'device_version', 'qualification_reference'):
            capture.need(item[key] is None or isinstance(item[key], str) and 0 < len(item[key]) <= 256)
        for key in ('max_command_bytes', 'max_response_bytes', 'max_application_bytes'):
            capture.need(item[key] is None or capture.integer(item[key]))
        capture.need(type(item['qualified']) is bool and (not item['qualified'] or item['status'] == 'supported'
                     and item['evidence'] == 'hardware' and item['qualification_reference'] is not None))
        capture.need(item['basis'] != 'passive_query' or item['evidence'] == 'documented' and not item['qualified'])
        seen.add(item['id'])
    return value

DAEMON = 'org.sailfishos.nfc.daemon'
READS = {'Daemon': {'GetInterfaceVersion', 'GetDaemonVersion', 'GetAdapters'},
         'Adapter': {'GetInterfaceVersion', 'GetSupportedModes', 'GetSupportedTechs'}}

def reader():
    from gi.repository import Gio
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
    def call(path, interface, method):
        if method not in READS.get(interface, set()):
            raise ValueError('capability inventory permits read-only methods only')
        return bus.call_sync(DAEMON, path, 'org.sailfishos.nfc.' + interface, method,
                             None, None, Gio.DBusCallFlags.NO_AUTO_START, 3000, None).unpack()
    return call

def package_version(package):
    try:
        result = subprocess.run(['dpkg-query', '-W', '-f=${Version}', package], capture_output=True, text=True, timeout=2)
        value = result.stdout.strip()
        return value if result.returncode == 0 and value and len(value) <= 128 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def add(result, name, supported=None, why=None, *, role='both', technology='unknown', query=None, reference=None,
        command=None, response=None, application=None):
    known = supported is not None
    result['capabilities'].append({'id': name, 'status': 'unknown' if supported is None else 'supported' if supported else 'unsupported',
        'reason': why or 'unestablished', 'evidence': 'documented' if query else 'source',
        'basis': 'passive_query' if query else 'source_inspection' if known else 'unestablished',
        'observed': known if query else False, 'role': role, 'technology': technology,
        'software_version': str(result['daemon_version']) if query and result['daemon_version'] is not None else result['client_version'] if not query else None,
        'device_version': result['kernel'] if result['backend'] == 'nfcd' else None,
        'reference': query or reference or 'tools/lib/cards/capabilities.py',
        'qualification_reference': None, 'qualified': False,
        'max_command_bytes': command, 'max_response_bytes': response, 'max_application_bytes': application})


def library_version(name):
    """Inspect installed package metadata without importing its device APIs."""
    try:
        value = importlib.metadata.version(name)
        return value if value and len(value) <= 128 else None
    except (importlib.metadata.PackageNotFoundError, OSError, ValueError):
        return None


def application_functions(result, available=True):
    """Describe maintained software entry points, never a qualified card family."""
    references = {'type4': 'tools/lib/cards/read.py:exchange',
                  'emv': 'tools/lib/cards/application_read.py:read_emv',
                  'desfire': 'tools/lib/cards/application_read.py:read_desfire',
                  'document': 'tools/lib/cards/document_read.py:exchange'}
    scopes = {'type4_inspect': 'select_ndef_application_only', 'type4_read': 'ndef_file_only',
              'emv_inspect': 'directory_only_no_gpo', 'emv_read': 'gpo_requires_explicit_consent',
              'desfire_inspect': 'open_metadata_only', 'desfire_read': 'open_file_data_only',
              'document_inspect': 'public_access_metadata_only', 'document_read': 'private_access_and_read_consent'}
    for profile, reference in references.items():
        for operation in ('inspect', 'read'):
            name = profile + '_' + operation
            add(result, name, available,
                scopes[name] if available else 'dependency_unavailable',
                role='reader', technology='iso_dep', reference=reference)
    version = library_version('fido2') if result['backend'] == 'pcsc' else None
    if result['backend'] != 'pcsc':
        supported, reason = False, 'pcsc_transport_required'
    elif available is None or version is None:
        supported, reason = None, 'dependency_unavailable'
    else:
        supported = version == '2.2.1'
        reason = 'implemented_in_dkit' if supported else 'fido2_version_unsupported'
    add(result, 'fido_client', supported, reason, role='reader', technology='iso_dep',
        reference='tools/lib/cards/fido_client.py:device')
    result['capabilities'][-1]['software_version'] = version


def usb_presence(backend):
    """Read only bounded USB class/product descriptors, never identifiers."""
    def descriptor(entry, name, width):
        try:
            with open(os.path.join(entry.path, name), 'rb') as source:
                value = source.read(17).strip()
        except FileNotFoundError:
            return None
        if not re.fullmatch(b'[0-9a-fA-F]{%d}' % width, value):
            raise ValueError('invalid USB descriptor')
        return int(value, 16)
    try:
        with os.scandir(USB_ROOT) as entries:
            for count, entry in enumerate(entries, 1):
                if count > 512:
                    return None, 'device_inventory_limit'
                if backend == 'pcsc':
                    present = descriptor(entry, 'bInterfaceClass', 2) == 11
                else:
                    present = (descriptor(entry, 'idVendor', 4) == 0x16d0 and
                               descriptor(entry, 'idProduct', 4) == 0x04b2)
                if present:
                    return True, 'usb_descriptor_present'
    except (OSError, ValueError):
        return None, 'device_inventory_unavailable'
    return None, 'no_matching_usb_device'


def passive_backend(backend, fixture_alias):
    facts = session.system_facts()
    dependency = library_version('pyscard' if backend == 'pcsc' else 'pyserial')
    result = {'format': 'dkit-nfc-capabilities', 'schema_version': VERSION, 'backend': backend,
              'fixture_alias': fixture_alias, 'device_profile': 'usb_ccid' if backend == 'pcsc' else 'chameleon_usb',
              'os_build': facts['os_build'][0], 'kernel': facts['kernel'][0], 'daemon_version': None,
              'plugin_version': dependency, 'client_version': session.tool_version(), 'interface_version': None,
              'adapter_interface_version': None, 'supported_modes': None, 'supported_technologies': None, 'capabilities': []}
    present, reason = usb_presence(backend)
    add(result, 'device_connected', present, reason, role='none', technology='any', query='sysfs_usb_descriptor')
    add(result, 'reader', None, 'reader_not_opened' if backend == 'pcsc' else 'firmware_not_queried', role='reader')
    for role in ('reader', 'emulation'):
        for technology in ('a', 'b'):
            add(result, role + '_nfc_' + technology, None, 'role_requires_hardware_qualification',
                role='reader' if role == 'reader' else 'listener', technology='iso14443_' + technology)
    available = True if dependency else None
    reason = 'implemented_in_dkit' if dependency else 'dependency_unavailable'
    add(result, 'short_apdu', available, reason, role='reader', technology='iso_dep',
        reference='tools/lib/cards/apdu.py:parse', command=261, response=258)
    add(result, 'extended_apdu', available, reason, role='reader', technology='iso_dep',
        reference='tools/lib/cards/apdu.py:parse', command=apdu.MAX_APDU, response=apdu.MAX_APDU)
    add(result, 'exclusive_aid_routing', None, 'routing_not_queried', role='listener')
    if backend == 'pcsc':
        add(result, 'smartcard_inventory', available, reason, role='reader', reference='tools/apps/cards/smart-card.py')
        add(result, 'iso_dep_exchange', available, reason, role='reader', technology='iso_dep',
            reference='tools/lib/cards/pcsc_transport.py:sender', command=apdu.MAX_APDU, response=apdu.MAX_APDU)
        add(result, 'card_emulation', None, 'backend_listener_not_implemented', role='listener')
    else:
        add(result, 'card_emulation', None, 'firmware_not_queried', role='listener')
        add(result, 'iso_dep_exchange', available, reason, role='reader', technology='iso_dep',
            reference='tools/lib/cards/iso_dep.py', command=apdu.MAX_APDU, response=apdu.MAX_APDU)
        add(result, 'live_sniff', available, reason, role='reader', reference='tools/lib/cards/chameleon_sniff.py')
        add(result, 'native_image_validation', True, 'implemented_in_dkit', role='none',
            reference='tools/lib/cards/chameleon_import.py', application=8192)
        add(result, 'inert_archive_storage', None, 'not_implemented', role='none')
    for name in ('uid_control', 'ats_control', 'preselection_commands', 'screen_off', 'locked_screen'):
        add(result, name, None, 'requires_independent_qualification')
    application_functions(result, available)
    return check(result)


def collect(call=None, fixture_alias='local_device', backend='nfcd'):
    if backend != 'nfcd':
        if backend not in ('pcsc', 'chameleon'):
            raise ValueError('unknown capability backend')
        return passive_backend(backend, fixture_alias)
    facts = session.system_facts()
    result = {'format': 'dkit-nfc-capabilities', 'schema_version': VERSION, 'backend': 'nfcd', 'fixture_alias': fixture_alias,
              'device_profile': facts['device_profile'][0] if facts['device_profile'][0] in ('vidofnir', 'generic') else 'unknown', 'os_build': facts['os_build'][0],
              'kernel': facts['kernel'][0], 'daemon_version': None, 'interface_version': None,
              'adapter_interface_version': None, 'plugin_version': package_version('nfcd-binder-plugin'), 'client_version': session.tool_version(),
              'supported_modes': None, 'supported_technologies': None, 'capabilities': []}
    version = modes = techs = None
    reason = 'service_unavailable'
    try:
        call = call or reader()
        version = call('/', 'Daemon', 'GetInterfaceVersion')[0]
        result['interface_version'] = version
        result['daemon_version'] = call('/', 'Daemon', 'GetDaemonVersion')[0]
        adapters = call('/', 'Daemon', 'GetAdapters')[0]
        if not isinstance(adapters, (list, tuple)) or not all(isinstance(path, str) and path.startswith('/') for path in adapters):
            raise ValueError('invalid adapter list')
        if '/nfc0' not in adapters:
            reason = 'adapter_unavailable'
        else:
            modes = call('/nfc0', 'Adapter', 'GetSupportedModes')[0]
            adapter_version = call('/nfc0', 'Adapter', 'GetInterfaceVersion')[0]
            if type(adapter_version) is not int or adapter_version < 1:
                raise ValueError('invalid adapter interface version')
            result['adapter_interface_version'] = adapter_version
            if adapter_version >= 3:
                techs = call('/nfc0', 'Adapter', 'GetSupportedTechs')[0]
            result['supported_modes'], result['supported_technologies'] = modes, techs
            reason = 'advertised_by_daemon'
        if type(version) is not int or version < 1 or any(value is not None and (type(value) is not int or value < 0)
                                                       for value in (modes, techs, result['daemon_version'])):
            raise ValueError('invalid capability reply')
    except Exception as error:
        version = modes = techs = None
        reason = 'dependency_unavailable' if isinstance(error, ImportError) else 'service_unavailable'
        result.update(interface_version=None, daemon_version=None, adapter_interface_version=None, supported_modes=None, supported_technologies=None)
    def append(name, supported=None, why=None, *, role='both', technology='unknown', query=None, reference=None,
            command=None, response=None, application=None):
        add(result, name, supported, why or reason, role=role, technology=technology, query=query, reference=reference,
            command=command, response=response, application=application)
    append('reader', None if modes is None else bool(modes & 2), role='reader', query='org.sailfishos.nfc.Adapter.GetSupportedModes')
    append('auto_inspect', None if modes is None else bool(modes & 2), role='reader',
           technology='any', query='org.sailfishos.nfc.Adapter.GetSupportedModes')
    for profile, technology, bit in (('felica', 'felica', 4), ('type5', 'iso15693', 8)):
        present = None if modes is None or techs is None else bool(modes & 2 and techs & bit)
        for operation in ('inspect', 'read'):
            append(profile + '_' + operation, present, role='reader', technology=technology,
                   query='org.sailfishos.nfc.Adapter.GetSupportedTechs')
    append('host_application_api', None if version is None else version >= 4, role='listener', query='org.sailfishos.nfc.Daemon.GetInterfaceVersion')
    append('card_emulation', None if modes is None or version is None else bool(modes & 8) and version >= 4,
        role='listener', query='org.sailfishos.nfc.Adapter.GetSupportedModes')
    for role in ('reader', 'emulation'):
        for technology in ('a', 'b'):
            append(role + '_nfc_' + technology, None, 'role_requires_hardware_qualification',
                role='reader' if role == 'reader' else 'listener', technology='iso14443_' + technology)
    append('iso_dep_exchange', True, 'implemented_in_dkit', role='reader', technology='iso_dep', reference='tools/lib/cards/iso_dep.py', command=apdu.MAX_APDU, response=apdu.MAX_APDU)
    append('short_apdu', True, 'implemented_in_dkit', technology='iso_dep', reference='tools/lib/cards/apdu.py:parse', command=261, response=258)
    append('extended_apdu', False, 'nfcd_mixes_length_forms', role='reader', technology='iso_dep', reference='tools/apps/cards/cards.py:transmit')
    append('type4_readonly', True, 'implemented_in_dkit', role='listener', technology='iso14443_a', reference='tools/lib/cards/type4.py', command=261, response=type4.MAX_READ + 2, application=type4.MAX_MESSAGE)
    append('type4_writable', True, 'implemented_unqualified_commit_path', role='listener', technology='iso14443_a', reference='tools/lib/cards/type4.py', command=261, response=type4.MAX_READ + 2, application=type4.MAX_MESSAGE)
    for capability in ('uid_control', 'ats_control', 'screen_off', 'locked_screen', 'preselection_commands'):
        append(capability, None, 'requires_independent_qualification')
    append('exclusive_aid_routing', None, 'daemon_has_no_registered_aid_inventory')
    application_functions(result)
    return check(result)

def show(result):
    check(result)
    print('NFC capabilities: passive inventory and software evidence, not hardware qualification.')
    print('Backend: %s; fixture: %s; device class: %s; interface: %s; daemon: %s; plugin: %s' % (
        result['backend'], result['fixture_alias'], result['device_profile'], result['interface_version'], result['daemon_version'], result['plugin_version']))
    for item in result['capabilities']:
        print('  %s [%s/%s]: %s (%s; %s; %s)' % (item['id'], item['role'], item['technology'], item['status'], item['reason'], item['evidence'], item['basis']))
        limits = ['%s=%s' % (name, item[key] if item[key] is not None else 'unknown')
                  for name, key in (('command', 'max_command_bytes'), ('response', 'max_response_bytes'), ('application', 'max_application_bytes'))]
        print('    Bytes: %s. Qualification: %s.' % (', '.join(limits), item['qualification_reference'] or 'not recorded'))
