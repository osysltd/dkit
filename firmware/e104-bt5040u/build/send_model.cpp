// Independent register model. Exact plain-source spans are inserted by runner.
#include <algorithm>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

enum Field { State, Shorts, Disabled, Ready, End, Match, EdEnd, EdStop,
             DisableTask, Frequency, WhiteIv, PacketPtr, Interrupt, TxTask };
struct Model;
static Model* active = nullptr;
struct Register {
    Field field;
    uintptr_t value = 0;
    explicit Register(Field field) : field(field) {}
    operator uintptr_t() const;
    Register& operator=(uintptr_t value);
    Register& operator|=(uintptr_t value);
};
struct Registers {
    Register STATE{State}, SHORTS{Shorts}, EVENTS_DISABLED{Disabled};
    Register EVENTS_READY{Ready}, EVENTS_END{End}, EVENTS_BCMATCH{Match}, EVENTS_EDEND{EdEnd};
    Register TASKS_EDSTOP{EdStop}, TASKS_DISABLE{DisableTask};
    Register FREQUENCY{Frequency}, DATAWHITEIV{WhiteIv}, PACKETPTR{PacketPtr};
    Register INTENSET{Interrupt}, TASKS_TXEN{TxTask};
};
constexpr uint32_t RADIO_SHORTS_READY_START_Msk = 1u << 0;
constexpr uint32_t RADIO_SHORTS_END_DISABLE_Msk = 1u << 1;
constexpr uint32_t RADIO_SHORTS_DISABLED_TXEN_Msk = 1u << 2;
constexpr uint32_t RADIO_SHORTS_DISABLED_RXEN_Msk = 1u << 3;
constexpr uint32_t RADIO_SHORTS_ADDRESS_RSSISTART_Msk = 1u << 4;
constexpr int RADIO_IRQn = 1;
enum RadioState { RX = 3, TX = 11 };
class Radio {
public:
    static Radio* instance;
    RadioState state = RX;
    bool rssi = false;
    uint8_t rxBuffer[255]{};
    bool disable();
    bool send(uint8_t* data, int size, int frequency, uint8_t channel);
    RadioState getState() { return state; }
    bool setState(RadioState value) { state = value; return true; }
};
Radio* Radio::instance = nullptr;
struct Model {
    Registers hw;
    bool irqEnabled = true, pending = false, lateEnd = false;
    int ticks = 0, polls = 0, disableTasks = 0, txTasks = 0;
    int autoRx = 0, autoTx = 0, staleCallbacks = 0, invalidWrites = 0;
    uintptr_t latchedTx = 0;
    std::vector<std::string> log;
    bool asserted() const { return (hw.INTENSET.value & 8) && hw.EVENTS_END.value; }
    void callback();
    void completeDisable() {
        hw.STATE.value = 0;
        hw.EVENTS_DISABLED.value = 1;
        log.push_back("disabled_event");
        if (lateEnd) { hw.EVENTS_END.value = 1; pending = true; }
        if (hw.SHORTS.value & RADIO_SHORTS_DISABLED_RXEN_Msk) { ++autoRx; hw.STATE.value = 1; }
        if (hw.SHORTS.value & RADIO_SHORTS_DISABLED_TXEN_Msk) { ++autoTx; hw.STATE.value = 9; }
    }
    uintptr_t read(const Register& reg) {
        if (reg.field == Disabled) {
            if (++polls > 100) throw std::runtime_error("disable wait never completed");
            if (ticks && --ticks == 0) completeDisable();
        }
        return reg.value;
    }
    void write(Register& reg, uintptr_t value) {
        reg.value = value;
        switch (reg.field) {
        case Shorts: log.push_back(value ? "arm_shortcuts" : "clear_shortcuts"); break;
        case Disabled: log.push_back("clear_disabled"); break;
        case End: log.push_back("clear_end"); break;
        case Ready: log.push_back("clear_ready"); break;
        case DisableTask:
            if (value) {
                ++disableTasks;
                log.push_back("disable_task");
                // Already DISABLED does not produce a new transition/event.
                if (hw.STATE.value) ticks = 2;
            }
            break;
        case Frequency:
        case WhiteIv:
        case PacketPtr:
            if (hw.STATE.value) ++invalidWrites;
            log.push_back(reg.field == PacketPtr ? "packet_pointer" : "configuration");
            break;
        case TxTask:
            if (value) {
                ++txTasks;
                log.push_back("txen");
                if (hw.STATE.value) ++invalidWrites;
                latchedTx = hw.PACKETPTR.value;
                hw.STATE.value = 11;
            }
            break;
        default: break;
        }
    }
};
Register::operator uintptr_t() const { return active->read(*this); }
Register& Register::operator=(uintptr_t value) { active->write(*this, value); return *this; }
Register& Register::operator|=(uintptr_t value) { return *this = this->value | value; }
#define NRF_RADIO (&active->hw)
void NVIC_DisableIRQ(int irq) {
    if (irq != RADIO_IRQn) throw std::runtime_error("wrong IRQ");
    active->irqEnabled = false;
    active->log.push_back("nvic_off");
}
void NVIC_ClearPendingIRQ(int irq) {
    if (irq != RADIO_IRQn) throw std::runtime_error("wrong IRQ");
    active->pending = active->asserted();
    active->log.push_back("nvic_clear");
}
void NVIC_EnableIRQ(int irq) {
    if (irq != RADIO_IRQn) throw std::runtime_error("wrong IRQ");
    active->irqEnabled = true;
    active->log.push_back("nvic_on");
    if (active->pending || active->asserted()) active->callback();
}

// Host address width only: preserve target cast semantics without truncating
// a 64-bit host pointer. All inserted C++ statements remain unchanged.
#define uint32_t uintptr_t
// ACTUAL_FUNCTIONS
#undef uint32_t

void Model::callback() {
    pending = false;
    if (!hw.EVENTS_END.value) return;
    hw.EVENTS_END.value = 0;
    ++staleCallbacks;
    // ACTUAL_TX_END_BRANCH
}
static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
static size_t position(const std::vector<std::string>& log, const std::string& value) {
    auto found = std::find(log.begin(), log.end(), value);
    return found == log.end() ? log.size() : size_t(found - log.begin());
}
struct Case {
    const char* name;
    uintptr_t state;
    bool staleEnd, pendingOnly, lateEnd, staleDisabled, rssi;
};
static void verify(const Case& test) {
    Model model;
    active = &model;
    Radio radio;
    Radio::instance = &radio;
    radio.rssi = test.rssi;
    model.hw.STATE.value = test.state;
    model.hw.SHORTS.value = RADIO_SHORTS_DISABLED_RXEN_Msk | RADIO_SHORTS_DISABLED_TXEN_Msk;
    model.hw.EVENTS_END.value = test.staleEnd;
    model.hw.EVENTS_DISABLED.value = test.staleDisabled;
    model.hw.INTENSET.value = 8;
    model.pending = test.pendingOnly || test.staleEnd;
    model.lateEnd = test.lateEnd;
    uint8_t bytes[32]{};
    require(!radio.send(bytes, 32, 10, 0), "legacy false return changed");
    require(model.staleCallbacks == 0, "old RX END callback ran with newly published TX state");
    require(radio.state == TX, "old RX END falsely published RX before new TX");
    require(model.latchedTx == reinterpret_cast<uintptr_t>(bytes), "new TX latched RX backing");
    require(model.txTasks == 1, "TX was not initiated exactly once");
    require(model.disableTasks == (test.state ? 1 : 0), "already-disabled handling started another DISABLE");
    require(model.autoRx == 0 && model.autoTx == 0, "shutdown automatic shortcut restarted radio");
    require(model.invalidWrites == 0, "configuration changed before stable disabled state");
    require(model.irqEnabled && !model.pending, "submission did not restore clean IRQ ownership");
    require(position(model.log, "clear_end") < position(model.log, "nvic_on"), "END cleared after IRQ enabled");
    require(position(model.log, "nvic_clear") < position(model.log, "nvic_on"), "pending IRQ was not cleared before enable");
    require(position(model.log, "nvic_on") < position(model.log, "txen"), "TX started before IRQ ready");
    uintptr_t expected = RADIO_SHORTS_READY_START_Msk | RADIO_SHORTS_END_DISABLE_Msk |
        RADIO_SHORTS_DISABLED_RXEN_Msk | (test.rssi ? RADIO_SHORTS_ADDRESS_RSSISTART_Msk : 0);
    require(model.hw.SHORTS.value == expected, "existing post-TX receive/RSSI shortcuts changed");
    require(model.hw.FREQUENCY.value == 10 && model.hw.DATAWHITEIV.value == 0, "send configuration changed");
    model.hw.STATE.value = 0;
    model.hw.EVENTS_END.value = 1;
    model.callback();
    require(radio.state == RX && model.hw.PACKETPTR.value == reinterpret_cast<uintptr_t>(radio.rxBuffer),
            "actual new TX END no longer publishes the existing RX backing");
}
int main() {
    const std::vector<Case> tests = {
        {"pending_rx_end", 3, true, true, false, false, false},
        {"late_rx_end_during_disable", 3, false, false, true, false, false},
        {"already_disabled_stale_end", 0, true, true, false, true, false},
        {"already_disabled_clean", 0, false, false, false, false, false},
        {"pending_without_event", 3, false, true, false, false, false},
        {"active_tx_stale_disabled", 11, true, true, false, true, false},
        {"active_rx_rssi", 3, false, false, false, false, true},
        {"clean_rx_control", 3, false, false, false, false, false}
    };
    int failed = 0;
    for (const auto& test : tests) {
        try { verify(test); std::cout << "PASS " << test.name << '\n'; }
        catch (const std::exception& error) { ++failed; std::cout << "FAIL " << test.name << ": " << error.what() << '\n'; }
    }
    std::cout << "cases=" << tests.size() << " failed=" << failed << '\n';
    return failed ? 1 : 0;
}
