"""One short, explicitly selected BLE reactive-interference test over WHAD.

Interface evidence: WHAD 1.2.18 BLE.reactive_jam/can_reactive_jam/start,
and ButteRFly 693e17e blecontroller.cpp:setReactiveJammerConfiguration.
Only four bytes become a radio matching pattern. Position is a whitening
byte offset from the LL PDU header, not a peer/address or physical-offset filter.
No broadband mode, other protocol, peer isolation or RF effect is inferred.
Configuration reloads/enables the pinned firmware radio, even before Start.
"""
import time

from lib.bluetooth import gatt, lifecycle, operations, whad_backend
from lib.bluetooth.problems import Invalid, Problem, Unavailable

# Host restriction: 2-byte LL header + 6-byte AdvA + 31-byte legacy AdvData.
# Pinned firmware has no position bound; do not expose its unbounded skip loop.
MAX_POSITION = 35
COMMAND_SECONDS = 2
COMMON_ACCESS_ADDRESSES = ('8e89bed6', 'd6be898e')


def checked(value):
    operations.fields(value, 'interference', ('channel', 'pattern', 'position'))
    channel = operations.number(value['channel'], 37, 39, 'interference channel')
    position = operations.number(value['position'], 0, MAX_POSITION, 'interference position')
    pattern = operations.octets(value['pattern'], 4, 'interference pattern')
    if len(pattern) != 8 or len(set(bytes.fromhex(pattern))) < 3 or pattern in COMMON_ACCESS_ADDRESSES:
        raise Invalid('The interference pattern must be exactly four nontrivial fixture bytes, not a common access address.')
    return {'channel': channel, 'pattern': pattern, 'position': position}


def library():
    """Import only when a validated radio operation actually needs WHAD."""
    try:
        from whad.ble.connector.base import BLE
        from whad.helpers import message_filter
        from whad.hub.generic.cmdresult import CommandResult, Success
    except ImportError as error:
        raise Unavailable('WHAD is not installed. Run tools/install.sh again.', 'whad_missing') from error
    return BLE, CommandResult, Success, message_filter


def _call(owner, action, stage, seconds=None):
    try:
        return owner.call(action, COMMAND_SECONDS if seconds is None else seconds)
    except Problem:
        raise
    except gatt.NoAnswer:
        raise Unavailable('The interference %s command timed out.' % stage,
                          'interference_%s_timeout' % stage) from None
    except Exception:
        raise Unavailable('The interference %s command failed.' % stage,
                          'interference_%s_failed' % stage) from None


def run(context, *, device=None, clock=time.monotonic, wait=time.sleep):
    """Run within assessment.Run; always attempt unconditional Stop before close.

    The deadline is managed by this host. It is not a firmware watchdog and
    cannot guarantee a stop after a killed host, USB failure or lost response.
    """
    plan, record = context.plan, context.run
    if plan['backend'] != 'whad':
        raise Unavailable('The built-in Bluetooth host stack cannot perform reactive interference.',
                          'interference_needs_raw_radio')
    if plan['transport'] != 'le' or plan['role'] != 'observer':
        raise Invalid('Reactive interference requires the LE observer role.')
    if 'interference' not in plan.get('consent', ()):
        raise Invalid('This needs your consent to the interference test.', 'no_consent')
    spec = checked(plan['interference'])
    seconds = operations.number(plan['limits']['interference_seconds'], 1, 10, 'interference seconds')
    for reason in ('reactive_filter_four_bytes', 'peer_isolation_unverified',
                   'receiver_effect_unverified', 'host_managed_rf_deadline',
                   'configuration_may_activate_rf', 'reactive_position_whitening_only'):
        record.limit(reason)
    record.save()  # Evidence failure must prevent device/RF acquisition.
    Connector, CommandResult, Success, message_filter = library()
    owner = (device or whad_backend.open_device)()
    state = {'link': None, 'stopped': False, 'stop_acknowledged': False}

    def unconditional_stop():
        link = state['link']
        if link is None:
            return True
        # BLE.stop() is guarded by its successful-Start flag. A lost Start
        # response leaves that flag false even if firmware has begun the mode.
        reply = link.send_command(link.hub.ble.create_stop(), message_filter(CommandResult))
        state['stop_acknowledged'] = isinstance(reply, Success)
        return state['stop_acknowledged']

    def cleanup():
        if state['stopped']:
            return
        # Owner waits for a still-running configure/start worker before Stop;
        # it retains ownership and reports failure if cleanup remains pending.
        owner.close(unconditional_stop)
        state['stopped'] = True
        if state['stop_acknowledged']:
            record.value['events'].append({'event': 'interference', 'result': 'stop_acknowledged'})
            record.save()

    record.close_with('interference', cleanup)
    primary = None
    try:
        def create():
            state['link'] = Connector(owner.device)
            return state['link']

        link = _call(owner, create, 'initialize', seconds=20)
        if not _call(owner, link.can_reactive_jam, 'capability'):
            raise Unavailable('Reactive interference is not available in this firmware.',
                              'interference_not_in_firmware')
        if not _call(owner, unconditional_stop, 'stop'):
            raise Unavailable('The firmware refused the preflight Stop command.', 'interference_stop_refused')
        record.say('Reactive BLE test on channel %d for up to %d s, including configuration; four-byte match only. '
                   'The host manages Stop; receiver effect is unverified.' % (spec['channel'], seconds))
        record.value['events'].append({'event': 'interference', 'result': 'configure_requested',
                                       'channel': spec['channel'], 'position': spec['position'], 'seconds': seconds,
                                       'pattern_bytes': 4})
        record.save()
        # setReactiveJammerConfiguration() invokes Radio::reload(), which
        # enables RF. The budget must begin before that command, not Start.
        requested = clock()
        deadline = requested + seconds
        state['stop_acknowledged'] = False
        try:
            configured = _call(owner, lambda: link.reactive_jam(bytes.fromhex(spec['pattern']),
                                                               position=spec['position'], channel=spec['channel']),
                               'configure', seconds=min(COMMAND_SECONDS, seconds))
        except BaseException:
            record.limit('interference_configuration_unconfirmed')
            raise
        if not configured:
            raise Unavailable('The firmware refused the reactive-interference configuration.',
                              'interference_configure_refused')
        record.value['events'].append({'event': 'interference', 'result': 'configured',
                                       'channel': spec['channel'], 'position': spec['position'], 'pattern_bytes': 4})
        remaining = deadline - clock()
        if remaining <= 0:
            raise Unavailable('The interference deadline was reached during configuration.',
                              'interference_deadline_during_configure')
        record.value['events'].append({'event': 'interference', 'result': 'start_requested', 'seconds': seconds})
        try:
            started = _call(owner, link.start, 'start', seconds=min(COMMAND_SECONDS, remaining))
            if not started:
                raise Unavailable('The firmware refused to start reactive interference.', 'interference_start_refused')
        except BaseException:
            record.limit('interference_start_unconfirmed')
            raise
        record.value['events'].append({'event': 'interference', 'result': 'start_acknowledged'})
        while clock() < deadline:
            lifecycle.go_on()
            remaining = deadline - clock()
            if remaining > 0:
                wait(min(0.05, remaining))
        lifecycle.go_on()
        record.value['events'].append({'event': 'interference', 'result': 'deadline_reached',
                                       'host_elapsed_seconds': round(clock() - requested, 3)})
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            cleanup()
        except BaseException as error:
            if primary is not None:
                primary.bluetooth_cleanup_failure = 'dongle'
                raise primary from error
            raise
