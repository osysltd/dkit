"""Render independent controller fixture with selected exact non-crypto source."""
import re


def extract(text, signature):
    start = text.index(signature)
    end = text.index('{', start) + 1
    depth = 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end]


def strip_includes(text):
    return ''.join(line for line in text.splitlines(True) if not line.startswith('#include '))


def render(read, root):
    generic, esb, radio, core = (read(path) for path in ('src/controllers/genericcontroller.cpp',
                                                      'src/controllers/esbcontroller.cpp', 'src/radio.cpp', 'src/core.cpp'))
    send = extract(radio, 'bool Radio::send(')
    assert send.index('this->disable();') < send.index('NRF_RADIO->PACKETPTR')
    assert send.index('NRF_RADIO->EVENTS_END = 0') < send.index('NVIC_EnableIRQ')
    assert send.index('NVIC_ClearPendingIRQ') < send.index('NVIC_EnableIRQ')
    generic_methods = ('GenericController::GenericController(Radio* radio)', 'void GenericController::start()',
                       'void GenericController::stop()', 'bool GenericController::configure(',
                       'void GenericController::setHardwareConfiguration()')
    generic_send = 'bool GenericController::send(' if 'bool GenericController::send(' in generic else 'void GenericController::send('
    esb_methods = ('ESBController::ESBController(Radio *radio)', 'void ESBController::stop()',
                   'void ESBController::stopScanning()', 'void ESBController::stopTimeout()',
                   'void ESBController::stopPairingSniffing()', 'void ESBController::setAutofind(',
                   'void ESBController::setFollowMode(', 'void ESBController::disableAcknowledgementsSniffing()',
                   'void ESBController::disableAcknowledgementsTransmission()', 'void ESBController::setChannel(',
                   'void ESBController::setPromiscuousConfiguration()', 'bool ESBController::send(')
    methods = [extract(generic, signature) for signature in (*generic_methods, generic_send)]
    methods.extend(extract(esb, signature) for signature in esb_methods)
    if 'bool ESBController::isRawTransmissionPending()' in esb:
        methods.append(extract(esb, 'bool ESBController::isRawTransmissionPending()'))
    accessor_signatures = ('RadioState Radio::getState()', 'bool Radio::setState(', 'RadioMode Radio::getMode()',
                           'Header Radio::getHeader()', 'Crc Radio::getCrc()', 'uint8_t Radio::getPayloadLength()',
                           'uint8_t Radio::getExpandPayloadLength()', 'Controller* Radio::getController()',
                           'bool Radio::isAutoTXafterRXenabled()', 'bool Radio::disableAutoTXafterRX()',
                           'bool Radio::isFilterEnabled()', 'bool Radio::disableFilter()')
    accessors = '\n\n'.join(extract(radio, signature) for signature in accessor_signatures)
    accessors += '\n\n' + (extract(radio, 'bool Radio::isEncryptionEnabled()') if 'bool Radio::isEncryptionEnabled()' in radio
                            else 'bool Radio::isEncryptionEnabled() { return this->encryption; }')
    replacements = {
        '// RADIO_DEFS': strip_includes(read('src/radio_defs.h')),
        '// ACTUAL_STATE_FIELD': re.search(r'(?m)^\s*(?:volatile\s+)?RadioState state;', read('src/radio.h')).group().strip(),
        '// GENERIC_HEADER': strip_includes(read('src/controllers/genericcontroller.h')),
        '// ESB_HEADER': strip_includes(read('src/controllers/esbcontroller.h')),
        '// ACTUAL_TX_END_BRANCH': extract(radio, 'if (Radio::instance->getState() == TX)'),
        '// ACTUAL_RADIO_ACCESSORS': accessors,
        '// ACTUAL_CONTROLLER_METHODS': '\n\n'.join(methods)}
    for domain, label in (('phy', 'PHY'), ('esb', 'ESB'), ('unifying', 'UNIFYING')):
        send_case = 'SendMsg' if domain == 'phy' else 'SendRawMsg'
        replacements['// ACTUAL_CORE_' + label] = extract(core, 'case whad::' + domain + '::' + send_case + ':').split('{', 1)[1][:-1]
        replacements['// ACTUAL_CORE_' + label + '_START'] = extract(core, 'case whad::' + domain + '::StartMsg:').split('{', 1)[1][:-1]
    support = (root / 'controller_support.hpp').read_text()
    model = (root / 'controller_model.cpp').read_text().replace('// MODEL_SUPPORT\n', support)
    for marker, content in replacements.items():
        assert model.count(marker + '\n') == 1, marker
        model = model.replace(marker + '\n', content + '\n')
    return model
