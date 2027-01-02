// MODEL_SUPPORT
struct Message {
    const uint8_t* data;
    size_t size;
    int channel = 10, retries = 1;
};
struct PacketBytes {
    std::array<uint8_t, 255> bytes;
    size_t size;
    explicit PacketBytes(const Message& msg) : size(msg.size) {
        bytes.fill(0xcc); // Deterministic initialized old-object tail, never uninitialized host memory.
        if (size > bytes.size()) throw std::runtime_error("fixture message too large");
        if (size) std::memcpy(bytes.data(), msg.data, size);
    }
    uint8_t* getBytes() { return bytes.data(); }
    size_t getSize() const { return size; }
};
namespace whad {
namespace phy {
using Packet = PacketBytes;
struct SendPacket {
    Packet value;
    explicit SendPacket(const Message& msg) : value(msg) {}
    Packet& getPacket() { return value; }
};
}
namespace esb {
struct SendPacketRaw {
    Message msg;
    PacketBytes value;
    explicit SendPacketRaw(const Message& msg) : msg(msg), value(msg) {}
    int getChannel() const { return msg.channel; }
    int getRetrCount() const { return msg.retries; }
    PacketBytes& getPacket() { return value; }
};
}
namespace unifying {
struct SendRawPdu {
    Message msg;
    PacketBytes value;
    explicit SendRawPdu(const Message& msg) : msg(msg), value(msg) {}
    int getChannel() const { return msg.channel; }
    int getRetrCounter() const { return msg.retries; }
    PacketBytes& getPdu() { return value; }
};
}
namespace generic {
struct Result { bool accepted; explicit Result(bool accepted) : accepted(accepted) {} virtual ~Result() = default; };
struct Success : Result { Success() : Result(true) {} };
struct Error : Result { Error() : Result(false) {} };
struct ParameterError : Result { ParameterError() : Result(false) {} };
}
}
struct CoreCases {
    GenericController* genericController;
    ESBController* esbController;
    Radio* radio = &active->radio;
    bool phy(Message msg) {
        whad::generic::Result* response = nullptr;
        do {
        // ACTUAL_CORE_PHY
        } while (false);
        bool result = response && response->accepted;
        delete response;
        return result;
    }
    bool esb(Message esbMsg) {
        whad::generic::Result* response = nullptr;
        do {
        // ACTUAL_CORE_ESB
        } while (false);
        bool result = response && response->accepted;
        delete response;
        return result;
    }
    bool unifying(Message uniMsg) {
        whad::generic::Result* response = nullptr;
        do {
        // ACTUAL_CORE_UNIFYING
        } while (false);
        bool result = response && response->accepted;
        delete response;
        return result;
    }
    bool phyStart() {
        whad::generic::Result* response = nullptr;
        do {
        // ACTUAL_CORE_PHY_START
        } while (false);
        bool result = response && response->accepted;
        delete response;
        return result;
    }
    bool esbStart() {
        whad::generic::Result* response = nullptr;
        do {
        // ACTUAL_CORE_ESB_START
        } while (false);
        bool result = response && response->accepted;
        delete response;
        return result;
    }
    bool unifyingStart() {
        whad::generic::Result* response = nullptr;
        do {
        // ACTUAL_CORE_UNIFYING_START
        } while (false);
        bool result = response && response->accepted;
        delete response;
        return result;
    }
};
static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
template<class C> static bool phySubmit(C& controller, uint8_t* data, size_t size) {
    if constexpr (std::is_void_v<decltype(controller.send(data, size))>) {
        controller.send(data, size);
        return true; // Original Core always reports Success for the void API.
    } else return controller.send(data, size);
}
template<class C> static bool inside(C& controller, const Model& model) {
    uintptr_t begin = reinterpret_cast<uintptr_t>(&controller), ptr = reinterpret_cast<uintptr_t>(model.dma);
    return ptr >= begin && ptr + model.dmaExtent <= begin + sizeof(controller);
}
static std::array<uint8_t, 255> frame() {
    std::array<uint8_t, 255> data;
    data.fill(0xa7);
    for (size_t i = 0; i < 42; ++i) data[i] = uint8_t(3 * i + 17);
    return data;
}
static void owned(bool esb) {
    Model model;
    FixtureGeneric phy(&model.radio);
    FixtureESB radio(&model.radio);
    CoreCases core{&phy, &radio};
    auto input = frame();
    if (esb) radio.ready(); else phy.ready();
    require(esb ? core.esb({input.data(), 42}) : core.phy({input.data(), 32}), "valid submission refused");
    require(esb ? inside(radio, model) : inside(phy, model), "DMA still refers to command-local/caller backing");
    require(reinterpret_cast<uintptr_t>(model.dma) % 4 == 0, "DMA backing is not word aligned");
    require(model.publishedBarrier && model.barriers == 1, "DMA publication did not order initialized RAM writes");
    auto expected = input;
    input.fill(0x55);
    require(std::equal(model.dma, model.dma + (esb ? 42 : 32), expected.begin()), "caller mutation changed pending DMA bytes");
    if (esb) {
        require(model.dmaExtent == 250, "ESB static extent differs from250");
        require(std::all_of(model.dma + 42, model.dma + 250, [](uint8_t v) { return v == 0; }), "ESB DMA tail is not initialized zero");
    }
    require(model.delays == 0, "submission still depends on a guessed TX delay");
    model.end();
}
static void busy(bool esb, bool unifying = false) {
    Model model;
    FixtureGeneric phy(&model.radio);
    FixtureESB radio(&model.radio);
    CoreCases core{&phy, &radio};
    auto input = frame();
    if (esb) radio.ready(); else phy.ready();
    require(esb ? radio.send(input.data(), 42, 1) : phySubmit(phy, input.data(), 32), "first submit refused");
    int retunes = model.retunes, submissions = model.submissions;
    bool second = esb ? (unifying ? core.unifying({input.data(), 42, 11}) : core.esb({input.data(), 42, 11})) : core.phy({input.data(), 32});
    require(!second, "pending TX was overwritten/acknowledged as another submission");
    require(model.submissions == submissions && model.retunes == retunes && model.aborts == 0,
            "busy refusal retuned/aborted active TX before rejecting it");
    model.end(false);
    require(esb ? !radio.send(input.data(), 42, 1) : !phySubmit(phy, input.data(), 32), "unpublished END released the backing");
    deliverEnd();
    require(esb ? radio.send(input.data(), 42, 1) : phySubmit(phy, input.data(), 32), "actual TX END did not permit a new submission");
}
static void invalid(bool esb, int kind) {
    Model model;
    FixtureGeneric phy(&model.radio);
    FixtureESB radio(&model.radio);
    auto input = frame();
    if (esb) radio.ready(); else phy.ready();
    size_t size = esb ? 42 : 32;
    uint8_t* data = input.data();
    int count = 1;
    if (kind == 0) size = 0;
    if (kind == 1) size = esb ? 251 : 33;
    if (kind == 2) data = nullptr;
    if (kind == 3) model.radio.header.length = 8;
    if (kind == 4) model.radio.payloadLength = esb ? 249 : 31;
    if (kind == 5) model.radio.mode = MODE_ENERGY_DETECTION;
    if (kind == 6) model.radio.crc = HARDWARE_CRC;
    if (kind == 7) model.radio.controller = nullptr;
    if (kind == 8) model.radio.disable();
    if (kind == 9) model.radio.setState(JAM_RX);
    if (kind == 10) count = 0;
    if (kind == 11) count = 2;
    if (kind == 12) model.radio.autoTXafterRXenabled = true;
    if (kind == 13) model.radio.filterEnabled = true;
    model.memoryWrites = 0;
    require(esb ? !radio.send(data, size, count) : !phySubmit(phy, data, size), "invalid/unqualified submission was accepted");
    require(model.submissions == 0 && model.barriers == 0 && model.memoryWrites == 0, "refusal touched DMA submission state");
}
static void coreRefusal() {
    Model model;
    FixtureGeneric phy(&model.radio);
    FixtureESB esb(&model.radio);
    CoreCases core{&phy, &esb};
    phy.ready();
    auto input = frame();
    require(!core.phy({input.data(), 33}), "Core acknowledged a refused PHY packet");
}
static void invalidChannel(bool unifying, int channel) {
    Model model;
    FixtureGeneric phy(&model.radio);
    FixtureESB esb(&model.radio);
    CoreCases core{&phy, &esb};
    esb.ready();
    auto input = frame();
    require(unifying ? !core.unifying({input.data(), 42, channel}) : !core.esb({input.data(), 42, channel}),
            "invalid channel fell through to a raw transmission");
    require(model.submissions == 0 && model.retunes == 0, "invalid channel changed RF submission state");
}
static void stopAndHandoff(bool esb) {
    Model model;
    FixtureGeneric phy(&model.radio), other(&model.radio);
    FixtureESB radio(&model.radio);
    auto input = frame();
    if (esb) radio.ready(); else phy.ready();
    require(esb ? radio.send(input.data(), 42, 1) : phySubmit(phy, input.data(), 32), "submit refused");
    if (esb) radio.stop(); else phy.stop();
    require(!model.dmaActive && hardware.STATE == 0, "Stop did not confirm quiescent DMA");
    if (esb) radio.rawModeWithoutConfig(); // Exercise only the repaired raw owner, not the unchanged follow algorithm.
    other.ready();
    require(phySubmit(other, input.data(), 32), "new controller could not own a handoff");
    require(esb ? !radio.send(input.data(), 42, 1) : !phySubmit(phy, input.data(), 32), "inactive old controller reclaimed DMA");
    require(model.radio.getController() == &other, "old owner changed the handoff");
}
static void staleEndAfterStop() {
    Model model;
    FixtureGeneric phy(&model.radio);
    auto input = frame();
    phy.ready();
    require(phySubmit(phy, input.data(), 32), "submit refused");
    model.end(false);
    phy.stop();
    phy.ready();
    require(phySubmit(phy, input.data(), 32), "post-Stop submit refused");
    deliverEnd();
    require(!phySubmit(phy, input.data(), 32), "old END released a new active TX");
}
static void delayedRxLatch(bool esb) {
    Model model;
    FixtureGeneric phy(&model.radio);
    FixtureESB radio(&model.radio);
    auto input = frame();
    if (esb) radio.ready(); else phy.ready();
    require(esb ? radio.send(input.data(), 42, 1) : phySubmit(phy, input.data(), 32), "first submit refused");
    require(esb ? inside(radio, model) : inside(phy, model), "pending send has no controller backing");
    model.end(false, true);
    require(esb ? !radio.send(input.data(), 42, 1) : !phySubmit(phy, input.data(), 32), "unpublished END allowed overwrite");
    deliverEnd();
    require(model.radio.getState() == RX && model.dmaActive, "fixture did not retain latched RX across state publication");
    input.fill(0x66);
    require(esb ? radio.send(input.data(), 42, 1) : phySubmit(phy, input.data(), 32), "quiescent new submission refused");
    require(model.submissions == 2, "new submission was not initiated exactly once");
    require(std::all_of(model.dma, model.dma + (esb ? 42 : 32), [](uint8_t v) { return v == 0x66; }),
            "new initialized bytes were not published");
}
static void shortPhy() {
    Model model;
    FixtureGeneric phy(&model.radio);
    auto input = frame();
    phy.ready();
    require(phySubmit(phy, input.data(), 16), "short initialized PHY payload refused");
    require(inside(phy, model), "short PHY payload did not get persistent backing");
    require(std::all_of(model.dma + 16, model.dma + 32, [](uint8_t v) { return v == 0; }), "short PHY static extent not zero initialized");
}
static void preservedAckQueue() {
    Model model;
    FixtureESB radio(&model.radio);
    auto input = frame();
    radio.ready();
    require(radio.send(input.data(), 42, 1), "raw setup refused");
    int submissions = model.submissions;
    radio.followQueue();
    require(radio.send(input.data(), 42, 1) && radio.ackPrepared(), "existing ACK preparation contract changed");
    require(model.submissions == submissions, "ACK preparation unexpectedly emitted another frame");
}
static void plainConfiguration(bool esb) {
    Model model;
    FixtureGeneric phy(&model.radio);
    FixtureESB radio(&model.radio);
    model.radio.filterEnabled = true;
    if (esb) {
        radio.ready();
        model.radio.autoTXafterRXenabled = true;
        radio.setPromiscuousConfiguration();
    } else {
        phy.ready();
        phy.startFromInheritedAutoTX();
    }
    require(!model.radio.isAutoTXafterRXenabled(), "plain fixed-packet configuration retained automatic TX responders");
    require(!model.radio.isFilterEnabled(), "plain fixed-packet configuration retained address filtering");
    require(model.radio.getState() == RX && hardware.STATE != 0, "plain configuration did not publish active RX");
}
static void protectedSend(int domain) {
    Model model;
    FixtureGeneric phy(&model.radio);
    FixtureESB esb(&model.radio);
    CoreCases core{&phy, &esb};
    auto input = frame();
    if (domain) esb.ready(); else phy.ready();
    model.radio.encryption = true;
    model.memoryWrites = 0;
    bool accepted = domain == 0 ? core.phy({input.data(), 32}) :
        (domain == 1 ? core.esb({input.data(), 42, 11}) : core.unifying({input.data(), 42, 11}));
    require(!accepted, "inherited protected mode received a successful plain-send acknowledgement");
    require(model.submissions == 0 && model.retunes == 0 && model.configurationWrites == 0 &&
            model.memoryWrites == 0 && model.barriers == 0 && hardware.STATE == 3,
            "incompatible-mode refusal configured RF or copied backing");
    require(model.radio.encryption, "plain-send admission altered existing protected state");
}
static void protectedConfiguration(bool esb) {
    Model model;
    FixtureGeneric phy(&model.radio);
    FixtureESB radio(&model.radio);
    if (esb) radio.ready(); else phy.ready();
    model.radio.encryption = model.radio.filterEnabled = model.radio.autoTXafterRXenabled = true;
    model.memoryWrites = 0;
    if (esb) radio.setPromiscuousConfiguration(); else phy.startFromInheritedAutoTX();
    require(model.configurationWrites == 0 && model.submissions == 0 && model.memoryWrites == 0 && hardware.STATE == 3,
            "protected-state configuration changed RF or memory before refusing");
    require(model.radio.encryption && model.radio.filterEnabled && model.radio.autoTXafterRXenabled,
            "incompatible configuration altered prior mode flags");
}
static void protectedStart(int domain) {
    Model model;
    FixtureGeneric phy(&model.radio);
    FixtureESB esb(&model.radio);
    CoreCases core{&phy, &esb};
    if (domain) esb.ready(); else phy.ready();
    model.radio.encryption = true;
    model.memoryWrites = 0;
    bool accepted = domain == 0 ? core.phyStart() : (domain == 1 ? core.esbStart() : core.unifyingStart());
    require(!accepted, "Core acknowledged a refused protected-state plain start");
    require(model.controllerStarts == 0 && model.configurationWrites == 0 && model.memoryWrites == 0 &&
            model.submissions == 0 && hardware.STATE == 3 && model.radio.encryption,
            "protected-state Start entered controller configuration or altered state");
}
int main() {
    std::cout << std::unitbuf;
    int total = 0, failed = 0;
    auto run = [&](const std::string& name, auto test) {
        ++total;
        try { test(); std::cout << "PASS " << name << '\n'; }
        catch (const std::exception& error) { ++failed; std::cout << "FAIL " << name << ": " << error.what() << '\n'; }
    };
    run("volatile_atomic_state_publication", [] { Model m; require(m.radio.publishedStateIsVolatile(), "shared state is not volatile"); require(m.radio.stateAccessIsAtomicWidth(), "state access is wider/unaligned"); });
    run("phy_owned_after_core_returns", [] { owned(false); });
    run("esb_initialized250_after_core_returns", [] { owned(true); });
    run("phy_busy_late_end", [] { busy(false); });
    run("esb_busy_before_retune", [] { busy(true); });
    run("unifying_busy_before_retune", [] { busy(true, true); });
    for (int kind = 0; kind < 14; ++kind) {
        if (kind < 10 || kind >= 12) run("phy_refusal_" + std::to_string(kind), [=] { invalid(false, kind); });
        run("esb_refusal_" + std::to_string(kind), [=] { invalid(true, kind); });
    }
    run("core_refusal_ack", coreRefusal);
    run("esb_invalid_low_channel", [] { invalidChannel(false, -1); });
    run("esb_invalid_high_channel", [] { invalidChannel(false, 101); });
    run("unifying_invalid_low_channel_control", [] { invalidChannel(true, -1); });
    run("unifying_invalid_high_channel_control", [] { invalidChannel(true, 101); });
    run("phy_stop_handoff", [] { stopAndHandoff(false); });
    run("esb_stop_handoff", [] { stopAndHandoff(true); });
    run("stale_end_after_stop", staleEndAfterStop);
    run("phy_delayed_rx_latch_before_copy", [] { delayedRxLatch(false); });
    run("esb_delayed_rx_latch_before_copy", [] { delayedRxLatch(true); });
    run("short_phy_zero_extent", shortPhy);
    run("preserved_ack_queue_control", preservedAckQueue);
    run("phy_plain_configuration", [] { plainConfiguration(false); });
    run("esb_plain_configuration", [] { plainConfiguration(true); });
    run("phy_protected_configuration_refusal", [] { protectedConfiguration(false); });
    run("esb_protected_configuration_refusal", [] { protectedConfiguration(true); });
    for (int domain = 0; domain < 3; ++domain) {
        run("protected_send_refusal_" + std::to_string(domain), [=] { protectedSend(domain); });
        run("protected_start_refusal_" + std::to_string(domain), [=] { protectedStart(domain); });
    }
    std::cout << "cases=" << total << " failed=" << failed << " enum_bytes=" << sizeof(RadioState) << '\n';
    return failed ? 1 : 0;
}
