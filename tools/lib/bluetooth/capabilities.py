"""What each backend can do here, and why not. "supported" is about the software and the adapter, "ready" about
this moment, and neither says that it was tried on a real device: that is in docs/qualification.md.

A row that cannot be known without trying is unknown, never yes."""
import contextlib
import errno
import os
import shutil
import socket

STATES = ('yes', 'no', 'unknown')
WHAD = '/opt/whad/bin/python'


def row(name, supported, ready, reason=None, role='client', transport='le', permission='user', conflicts=(), evidence='source'):
    assert supported in STATES and ready in STATES
    return {'operation': name, 'supported': supported, 'ready': ready, 'reason': reason, 'role': role, 'transport': transport,
            'permission': permission, 'conflicts': list(conflicts), 'evidence': evidence}


def network_support():
    """None if the kernel can do Bluetooth networks (BNEP), else a reason. Opening the socket asks the kernel"""
    try:
        socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, 4).close() # BTPROTO_BNEP
    except OSError as e:
        return 'kernel_without_bnep' if e.errno in (errno.EPROTONOSUPPORT, errno.EPERM, errno.ESOCKTNOSUPPORT, errno.EAFNOSUPPORT, errno.EINVAL) else 'unknown'
    except AttributeError:
        return 'kernel_without_bluetooth'
    return None


def bluez(bus, adapter):
    """The rows for one adapter. Reads properties, and changes nothing"""
    from lib.bluetooth.bluez_backend import BLUEZ, BusError
    objects = bus.objects()
    has, values = objects.get(adapter.path, {}), adapter.values
    on = 'yes' if values.get('Powered') else 'no'
    off = None if on == 'yes' else 'adapter_off'
    busy = ['discovery_of_another_program'] if values.get('Discovering') else []
    roles = values.get('Roles', [])
    sudo = 'user' if os.geteuid() == 0 or shutil.which('sudo') else 'missing'
    le = lambda name, there=True, why=None, **more: row(name, 'yes' if there else 'no', on if there else 'no', off if there else why, evidence='bluez', **more)
    classic = lambda name, **more: row(name, 'yes', on, off, transport='classic', evidence='bluez', **more)
    out = [
        classic('discovery', conflicts=busy), classic('service_inventory'), classic('spp_client', permission='pairing'), classic('opp_client', permission='pairing'),
        classic('pbap_client', permission='pairing'), classic('map_client', permission='pairing'), classic('hid_host', permission='pairing'),
        classic('hfp_client', permission='pairing'), classic('a2dp_client', permission='pairing', conflicts=['pulseaudio'])]
    bnep = network_support()
    out.append(row('pan_client', 'no' if bnep else 'unknown', 'no', bnep or 'not_qualified', transport='classic', permission='pairing', evidence='kernel'))
    out += [
        classic('spp_server', role='server', permission='pairing'), classic('opp_server', role='server', permission='pairing'),
        classic('a2dp_observer', role='server', permission='pairing', conflicts=['pulseaudio']),
        row('hfp_server', 'no', 'no', 'owned_by_pulseaudio', 'server', 'classic', 'pairing', ['pulseaudio'], 'source'),
        row('hid_device', 'no', 'no', 'owned_by_bluetoothd', 'server', 'classic', 'pairing', ['bluetoothd'], 'source'),
        row('pan_server', 'no', 'no', bnep or 'not_qualified', 'server', 'classic', 'pairing', [], 'kernel')]
    out += [
        le('discovery', conflicts=busy), le('gatt_client_unpaired', 'central' in roles, 'no_central_role'),
        le('gatt_client_paired', 'central' in roles, 'no_central_role', permission='pairing'),
        le('gatt_server', 'org.bluez.GattManager1' in has and 'peripheral' in roles, 'no_peripheral_role', role='server')]
    advertising = 'org.bluez.LEAdvertisingManager1' in has
    out.append(le('advertising', advertising, 'no_advertising_manager', role='server'))
    phys = []
    with contextlib.suppress(BusError):
        phys = bus.get(BLUEZ, adapter.path, 'org.bluez.LEAdvertisingManager1', 'SupportedSecondaryChannels') if advertising else []
    out.append(row('extended_advertising', 'yes' if phys else 'unknown', 'unknown', 'not_qualified', 'server', evidence='bluez'))
    for name in ('2M', 'Coded'):
        out.append(row('phy_' + name.lower(), 'yes' if name in phys else 'unknown', 'unknown', 'not_qualified', 'server', evidence='bluez'))
    out += [
        row('pairing', 'yes', on, off, transport='both', permission='pairing', evidence='bluez'),
        row('capture_local_hci', 'yes', on if sudo == 'user' else 'no', off if sudo == 'user' else 'no_sudo', 'observer', 'both', 'root', evidence='kernel'),
        row('capture_classic_radio', 'no', 'no', 'needs_other_hardware', 'observer', 'classic'),
        row('robustness_application', 'yes', on, off, transport='both', evidence='bluez'),
        row('robustness_lower_layers', 'no', 'no', 'checked_by_host_stack', transport='both'),
        le('advertisement_monitor'),
        row('reactive_interference', 'no', 'no', 'not_exposed_by_host_controller', role='observer'),
        row('initial_connection_fixture', 'no', 'no', 'not_exposed_by_host_controller')]
    out += [row('rf_packets', 'no', 'no', 'not_exposed_by_host_controller', role='transmitter', transport=t)
            for t in ('phy', 'esb', 'dot15d4')]
    return out


def whad(found=None):
    """The rows for the dongle. found: the abilities its firmware has told, or None if there is no dongle"""
    there = os.path.exists(WHAD)
    ready = 'no' if found is None else 'yes'
    why = 'whad_missing' if not there else 'no_dongle' if found is None else None
    out = []
    for name, role, need in (('scan', 'observer', 'scan'), ('capture_radio', 'observer', 'sniff'), ('gatt_client_unpaired', 'client', 'central'),
                             ('gatt_server', 'server', 'peripheral'), ('robustness_application', 'client', 'central'),
                             ('advertisement_monitor', 'observer', 'scan'), ('advertising', 'server', 'advertise'),
                             ('robustness_lower_layers', 'client', 'raw'), ('reactive_interference', 'observer', 'interference'),
                             ('initial_connection_fixture', 'client', 'connection_probe')):
        missing = found is not None and (need not in found or name in ('robustness_lower_layers', 'initial_connection_fixture') and 'central' not in found)
        supported = there and not missing
        out.append(row(name, 'yes' if supported else 'no', ready if supported else 'no',
                       'whad_missing' if not there else 'not_in_firmware' if missing else why,
                       role, evidence='firmware' if found is not None else 'source'))
    from lib.bluetooth import rf_packets
    for transport in rf_packets.DOMAINS:
        missing = found is not None and 'rf_%s_packets' % transport not in found
        qualified = found is not None and 'rf_%s_buffers' % transport in found
        supported = there and not missing and qualified
        reason = (why if why else 'not_in_firmware' if missing else
                  'firmware_buffer_lifetime_unqualified' if not qualified else why)
        out.append(row('rf_packets', 'yes' if supported else 'no', ready if supported else 'no', reason,
                       role='transmitter', transport=transport, evidence='firmware' if found is not None else 'source'))
    out += [
        row('gatt_client_paired', 'no', 'no', 'not_implemented_for_dongle', permission='pairing'), row('extended_advertising', 'no', 'no', 'not_in_firmware', 'observer'),
        row('phy_2m', 'no', 'no', 'not_qualified', 'observer'), row('phy_coded', 'no', 'no', 'not_in_firmware', 'observer'),
        row('classic', 'no', 'no', 'needs_other_hardware', 'observer', 'classic')]
    return out


def lines(rows):
    """For the narrow screen of the phone"""
    mark = {'yes': 'ok', 'no': '- ', 'unknown': '? '}
    out = []
    for r in rows:
        state = r['supported'] if r['supported'] != 'yes' else r['ready']
        text = '%s %s, %s' % (mark[state], r['operation'].replace('_', ' '), r['transport'])
        more = ', '.join(filter(None, [r['reason'], {'root': 'needs sudo', 'pairing': 'pairs with the device', 'missing': 'no permission'}.get(r['permission'])]
                                + ['shares with ' + c for c in r['conflicts']]))
        out.append(text + ('\n     ' + more.replace('_', ' ') if more else ''))
    return out
