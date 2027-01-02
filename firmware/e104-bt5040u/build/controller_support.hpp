// Independent host model; actual controller declarations/methods and selected
// non-crypto Core cases/TX-END branch are inserted from exact source.
#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <vector>

// RADIO_DEFS

struct Model;
class Controller;
static Model* active = nullptr;
struct Hardware { uint32_t STATE = 0, PACKETPTR = 0, EVENTS_END = 0; } hardware;
#define NRF_RADIO (&hardware)
struct PointerToken {
    operator uint32_t() const { return 1; } // Host handle for persistent rxBuffer.
};
class Radio {
    // ACTUAL_STATE_FIELD
public:
    static Radio* instance;
    PointerToken rxBuffer;
    RadioMode mode = MODE_NORMAL;
    Header header{0, 0, 0};
    Crc crc = NO_CRC;
    uint8_t payloadLength = 0, expandPayloadLength = 0;
    Controller* controller = nullptr;
    bool autoTXafterRXenabled = false;
    bool encryption = false, filterEnabled = false;
    struct { uint8_t bytes[6]{}; } filter;
    Radio() { instance = this; state = NONE; }
    RadioState getState();
    bool setState(RadioState state);
    RadioMode getMode();
    Header getHeader();
    Crc getCrc();
    uint8_t getPayloadLength();
    uint8_t getExpandPayloadLength();
    Controller* getController();
    bool isAutoTXafterRXenabled();
    bool disableAutoTXafterRX();
    bool isEncryptionEnabled();
    bool isFilterEnabled();
    bool disableFilter();
    bool setPreamble(uint8_t*, size_t);
    template<class... T> bool setPrefixes(T...) { return true; }
    bool setMode(RadioMode value) { mode = value; return true; }
    bool setFastRampUpTime(bool) { return true; }
    bool setEndianness(Endianness) { return true; }
    bool setTxPower(TxPower) { return true; }
    bool enableRssi() { return true; }
    bool disableRssi() { return true; }
    bool setPhy(Phy) { return true; }
    bool setHeader(uint8_t s0, uint8_t length, uint8_t s1) { header = {s0, length, s1}; return true; }
    bool setWhitening(Whitening) { return true; }
    bool setWhiteningDataIv(uint8_t) { return true; }
    bool disableJammingPatterns() { return true; }
    bool setCrc(Crc value) { crc = value; return true; }
    bool setCrcSkipAddress(bool) { return true; }
    bool setCrcSize(uint8_t) { return true; }
    bool setCrcInit(uint32_t) { return true; }
    bool setCrcPoly(uint32_t) { return true; }
    bool setPayloadLength(uint8_t value) { payloadLength = value; return true; }
    bool setInterFrameSpacing(int) { return true; }
    bool setExpandPayloadLength(uint8_t value) { expandPayloadLength = value; return true; }
    bool setFrequency(int) { return true; }
    bool reload();
    bool send(uint8_t* data, int size, int frequency, uint8_t channel);
    bool disable();
    bool fastFrequencyChange(int, uint8_t);
    void configure(Controller* owner, uint8_t extent);
    bool publishedStateIsVolatile() const { return std::is_volatile<decltype(state)>::value; }
    bool stateAccessIsAtomicWidth() const {
        return sizeof(state) <= sizeof(uint32_t) &&
            reinterpret_cast<uintptr_t>(&state) % alignof(RadioState) == 0;
    }
};
Radio* Radio::instance = nullptr;
struct Controller {
protected:
    Radio* radio;
public:
    explicit Controller(Radio* radio) : radio(radio) {}
};
struct Timer { void stop() {} void release() {} };
struct TimerModule { static TimerModule* instance; uint32_t getTimestamp(); } timerModule;
TimerModule* TimerModule::instance = &timerModule;
struct Core {
    static Core* instance;
    TimerModule* getTimerModule() { return &timerModule; }
} core;
Core* Core::instance = &core;
class ESBPacket;

// GENERIC_HEADER
// ESB_HEADER

struct Model {
    Radio radio;
    uint8_t* dma = nullptr;
    size_t dmaExtent = 0;
    bool dmaActive = false, publishedBarrier = false;
    int submissions = 0, aborts = 0, retunes = 0, barriers = 0, delays = 0;
    int configurationWrites = 0, memoryWrites = 0, controllerStarts = 0;
    Model() { active = this; hardware = {}; }
    void end(bool deliver = true, bool receiveBeforeIrq = false);
};
uint32_t TimerModule::getTimestamp() { return 0; }
void nrf_delay_us(unsigned) { ++active->delays; } // Never invent a TX-END event from elapsed time.
void __DMB() { active->publishedBarrier = true; ++active->barriers; }
bool Radio::setPreamble(uint8_t*, size_t) { ++active->configurationWrites; return true; }
bool Radio::disable() {
    // Contract independently tested by the actual-source D27 register model.
    bool wasActive = hardware.STATE != 0;
    if (active->dmaActive) ++active->aborts;
    active->dmaActive = false;
    hardware.STATE = 0;
    hardware.EVENTS_END = 0;
    return wasActive;
}
void Radio::configure(Controller* owner, uint8_t extent) {
    disable();
    controller = owner;
    mode = MODE_NORMAL;
    header = {0, 0, 0};
    crc = NO_CRC;
    payloadLength = expandPayloadLength = extent;
    hardware.PACKETPTR = uint32_t(rxBuffer);
    state = RX; // Source enable publication follows confirmed D27 disable.
    hardware.STATE = 3;
}
bool Radio::fastFrequencyChange(int, uint8_t) {
    ++active->retunes;
    disable();
    hardware.STATE = 3;
    return true; // Like actual fastFrequencyChange, it does not publish state=RX.
}
bool Radio::reload() {
    disable();
    hardware.PACKETPTR = uint32_t(rxBuffer);
    state = RX;
    hardware.STATE = 3;
    return true;
}
bool Radio::send(uint8_t* data, int, int, uint8_t) {
    // Model only the existing plain send API, not encryption/packet algorithms.
    disable();
    active->dma = data;
    active->dmaExtent = expandPayloadLength;
    active->dmaActive = true;
    ++active->submissions;
    state = TX;
    hardware.STATE = 11;
    hardware.PACKETPTR = 2;
    return false; // Existing Radio.send always returns false; controller owns acceptance.
}
static void deliverEnd() {
    if (!hardware.EVENTS_END) return;
    hardware.EVENTS_END = 0;
    // ACTUAL_TX_END_BRANCH
}
void Model::end(bool deliver, bool receiveBeforeIrq) {
    // With delayed END IRQ, hardware can already have latched TX backing for
    // automatic RX. A later PACKETPTR write cannot replace that active latch.
    dmaActive = receiveBeforeIrq;
    hardware.STATE = 3;
    hardware.EVENTS_END = 1;
    if (deliver) deliverEnd();
}

// ACTUAL_RADIO_ACCESSORS
static void checkDmaWrite(void* destination) {
    ++active->memoryWrites;
    if (active->dmaActive && destination == active->dma)
        throw std::runtime_error("controller writes backing still latched by active DMA");
}
[[maybe_unused]] static void* checkedMemset(void* destination, int value, size_t count) {
    checkDmaWrite(destination);
    return std::memset(destination, value, count);
}
[[maybe_unused]] static void* checkedMemcpy(void* destination, const void* source, size_t count) {
    checkDmaWrite(destination);
    return std::memcpy(destination, source, count);
}
#define memset checkedMemset
#define memcpy checkedMemcpy
// ACTUAL_CONTROLLER_METHODS
#undef memset
#undef memcpy

// Keep hardware configuration mocks explicit; the selected send/stop functions
// above are actual source. Their complete config bodies are source-audited.
void ESBController::setFollowConfiguration(uint8_t[5]) { mode = ESB_FOLLOW; radio->configure(this, 32); }
void ESBController::startTimeout() {}
// Core Start admission is the selected actual source; this downstream mock
// detects entry without importing unrelated follow/scanning algorithms.
void ESBController::start() { ++active->controllerStarts; setPromiscuousConfiguration(); }
struct FixtureGeneric : GenericController {
    explicit FixtureGeneric(Radio* radio) : GenericController(radio) {}
    void ready(uint8_t extent = 32) { packetSize = extent; channel = 10; radio->configure(this, extent); }
    void requestedSize(uint8_t size) { packetSize = size; }
    void startFromInheritedAutoTX() { txPower = LOW; radio->autoTXafterRXenabled = true; start(); }
};
struct FixtureESB : ESBController {
    explicit FixtureESB(Radio* radio) : ESBController(radio) {}
    void ready() { mode = ESB_PROMISCUOUS; sendAcknowledgements = false; channel = 10; radio->configure(this, 250); }
    void followQueue() { mode = ESB_FOLLOW; sendAcknowledgements = true; }
    void rawModeWithoutConfig() { mode = ESB_PROMISCUOUS; sendAcknowledgements = false; }
    bool ackPrepared() const { return preparedAck.available; }
};

