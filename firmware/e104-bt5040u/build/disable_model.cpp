// Independent host register model; the two Radio methods are inserted verbatim
// from pinned source/candidate by run_model.py. No target SDK or radio is used.
#include <algorithm>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

enum Field { State, Shorts, Disabled, Ready, End, Match, EdEnd, EdStop,
             DisableTask, Frequency, WhiteIv, RxTask };
struct Model;
static Model* active = nullptr;
struct Register {
    Field field;
    uint32_t value = 0;
    explicit Register(Field field) : field(field) {}
    operator uint32_t() const;
    Register& operator=(uint32_t value);
};
struct Registers {
    Register STATE{State}, SHORTS{Shorts}, EVENTS_DISABLED{Disabled};
    Register EVENTS_READY{Ready}, EVENTS_END{End}, EVENTS_BCMATCH{Match}, EVENTS_EDEND{EdEnd};
    Register TASKS_EDSTOP{EdStop}, TASKS_DISABLE{DisableTask};
    Register FREQUENCY{Frequency}, DATAWHITEIV{WhiteIv}, TASKS_RXEN{RxTask};
};
constexpr uint32_t RADIO_SHORTS_READY_START_Msk = 1u << 0;
constexpr uint32_t RADIO_SHORTS_END_DISABLE_Msk = 1u << 1;
constexpr uint32_t RADIO_SHORTS_DISABLED_TXEN_Msk = 1u << 2;
constexpr uint32_t RADIO_SHORTS_DISABLED_RXEN_Msk = 1u << 3;
constexpr int RADIO_IRQn = 1;
constexpr uint32_t RX = 3, TX = 11, RXRU = 1, TXRU = 9;

struct Model {
    Registers hw;
    bool irqEnabled = true, pending = true, lateInterrupt = false;
    int disableTicks = 0, polls = 0, disableTasks = 0;
    int autoRx = 0, autoTx = 0, explicitRx = 0, illegalReconfigure = 0, exposedCallback = 0;
    std::vector<std::string> log;

    bool assertedInterrupt() const {
        return hw.EVENTS_END.value || hw.EVENTS_BCMATCH.value || hw.EVENTS_EDEND.value;
    }
    void finishDisable() {
        hw.STATE.value = 0;
        hw.EVENTS_DISABLED.value = 1;
        log.push_back("disabled_event");
        if (lateInterrupt) {
            hw.EVENTS_END.value = 1;
            pending = true;
        }
        // Hardware shortcuts operate independently of NVIC state.
        if (hw.SHORTS.value & RADIO_SHORTS_DISABLED_RXEN_Msk) {
            hw.STATE.value = RXRU;
            ++autoRx;
            log.push_back("automatic_rxen");
        }
        if (hw.SHORTS.value & RADIO_SHORTS_DISABLED_TXEN_Msk) {
            hw.STATE.value = TXRU;
            ++autoTx;
            log.push_back("automatic_txen");
        }
    }
    uint32_t read(const Register& reg) {
        if (reg.field == Disabled) {
            if (++polls > 100) {
                throw std::runtime_error("wait did not reach quiescent hardware");
            }
            if (disableTicks && --disableTicks == 0) {
                finishDisable();
            }
        }
        return reg.value;
    }
    void write(Register& reg, uint32_t value) {
        reg.value = value;
        switch (reg.field) {
        case Shorts:
            log.push_back(value ? "arm_shortcuts" : "clear_shortcuts");
            break;
        case Disabled:
            log.push_back(value ? "set_disabled" : "clear_disabled");
            break;
        case Ready: log.push_back("clear_ready"); break;
        case End: log.push_back("clear_end"); break;
        case Match: log.push_back("clear_match"); break;
        case EdEnd: log.push_back("clear_edend"); break;
        case EdStop: log.push_back("edstop"); break;
        case DisableTask:
            if (value) {
                ++disableTasks;
                disableTicks = 2;
                log.push_back("disable_task");
            }
            break;
        case Frequency:
        case WhiteIv:
            if (hw.STATE.value != 0) {
                ++illegalReconfigure;
            }
            log.push_back(reg.field == Frequency ? "frequency" : "whitening");
            break;
        case RxTask:
            if (value) {
                if (hw.STATE.value != 0) {
                    ++illegalReconfigure;
                }
                hw.STATE.value = RX;
                ++explicitRx;
                log.push_back("explicit_rxen");
            }
            break;
        default: break;
        }
    }
};
Register::operator uint32_t() const { return active->read(*this); }
Register& Register::operator=(uint32_t value) { active->write(*this, value); return *this; }
#define NRF_RADIO (&active->hw)
void NVIC_DisableIRQ(int irq) {
    if (irq != RADIO_IRQn) throw std::runtime_error("unexpected IRQ");
    active->irqEnabled = false;
    active->log.push_back("nvic_off");
}
void NVIC_ClearPendingIRQ(int irq) {
    if (irq != RADIO_IRQn) throw std::runtime_error("unexpected IRQ");
    active->pending = active->assertedInterrupt();
    active->log.push_back("nvic_clear");
}
void NVIC_EnableIRQ(int irq) {
    if (irq != RADIO_IRQn) throw std::runtime_error("unexpected IRQ");
    active->irqEnabled = true;
    if (active->pending || active->assertedInterrupt()) ++active->exposedCallback;
    active->log.push_back("nvic_on");
}
class Radio {
public:
    int frequency = -1;
    uint8_t whiteningDataIv = 0;
    bool autoTXafterRXenabled = false;
    bool disable();
    bool fastFrequencyChange(int frequency, uint8_t iv);
};

// ACTUAL_FUNCTIONS

struct Case {
    const char* name;
    bool retune;
    uint32_t state, shortcuts;
    bool staleDisabled = false, staleIrqEvents = false, lateInterrupt = false, autoTxMode = false;
};
static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
static size_t position(const std::vector<std::string>& log, const std::string& value) {
    auto found = std::find(log.begin(), log.end(), value);
    return found == log.end() ? log.size() : size_t(found - log.begin());
}
static void verify(const Case& test) {
    Model model;
    active = &model;
    model.hw.STATE.value = test.state;
    model.hw.SHORTS.value = test.shortcuts;
    model.hw.EVENTS_DISABLED.value = test.staleDisabled;
    model.hw.EVENTS_READY.value = test.staleIrqEvents;
    model.hw.EVENTS_END.value = test.staleIrqEvents;
    model.hw.EVENTS_BCMATCH.value = test.staleIrqEvents;
    model.hw.EVENTS_EDEND.value = test.staleIrqEvents;
    model.lateInterrupt = test.lateInterrupt;
    Radio radio;
    radio.autoTXafterRXenabled = test.autoTxMode;
    bool result = test.retune ? radio.fastFrequencyChange(45, 38) : radio.disable();
    require(result == (test.retune || test.state > 0), "caller return contract changed");
    require(model.autoRx == 0 && model.autoTx == 0, "DISABLED shortcut restarted DMA");
    require(model.disableTasks == (test.state > 0 ? 1 : 0), "already-disabled handling started an unnecessary disable task");
    require(!model.pending, "interrupt remains pending after stopped-mode event cleanup");
    require(model.exposedCallback == 0, "old-mode callback exposed during configuration");
    require(position(model.log, "nvic_off") == 0, "IRQ was not excluded before shutdown changes");
    require(position(model.log, "clear_shortcuts") < position(model.log, "disable_task"), "shortcuts cleared after disable task");
    require(position(model.log, "clear_disabled") < position(model.log, "disable_task"), "fresh disabled event was not required");
    require(position(model.log, "clear_end") < position(model.log, "nvic_clear"), "pending IRQ cleared before peripheral event");
    if (test.state > 0) {
        require(model.polls >= 2, "stale event escaped the fresh completion wait");
        require(position(model.log, "disabled_event") < position(model.log, "clear_end"), "old-mode events cleared before hardware stopped");
    }
    if (!test.retune) {
        require(model.hw.STATE.value == 0, "Stop returned while DMA-capable hardware remained enabled");
        require(model.hw.SHORTS.value == 0 && !model.irqEnabled, "Stop left restart shortcuts or IRQ enabled");
        require(model.explicitRx == 0, "Stop explicitly restarted RX");
    } else {
        require(model.illegalReconfigure == 0, "frequency/whitening/RX task used while not disabled");
        require(model.explicitRx == 1 && model.hw.STATE.value == RX, "retune did not start RX exactly once");
        require(model.irqEnabled, "retune did not restore IRQ");
        require(model.hw.FREQUENCY.value == 45 && radio.frequency == 45, "frequency cache/register mismatch");
        require(model.hw.DATAWHITEIV.value == 38 && radio.whiteningDataIv == 38, "whitening cache/register mismatch");
        uint32_t expected = RADIO_SHORTS_READY_START_Msk | RADIO_SHORTS_END_DISABLE_Msk |
            (test.autoTxMode ? RADIO_SHORTS_DISABLED_TXEN_Msk : RADIO_SHORTS_DISABLED_RXEN_Msk);
        require(model.hw.SHORTS.value == expected, "retune changed configured automatic-mode semantics");
        require(position(model.log, "frequency") < position(model.log, "nvic_on"), "IRQ enabled before frequency configuration");
        require(position(model.log, "clear_end") < position(model.log, "nvic_on"), "IRQ enabled before stale END cleanup");
        require(position(model.log, "nvic_on") < position(model.log, "explicit_rxen"), "retune started RX before IRQ preparation");
    }
}
int main() {
    const uint32_t rx = RADIO_SHORTS_DISABLED_RXEN_Msk, tx = RADIO_SHORTS_DISABLED_TXEN_Msk;
    const std::vector<Case> tests = {
        {"stop_rx_shortcut", false, RX, rx}, {"stop_tx_shortcut", false, TX, tx},
        {"stop_both_shortcuts", false, TX, rx | tx},
        {"stop_stale_disabled", false, TX, 0, true},
        {"stop_late_interrupt", false, RX, 0, false, false, true},
        {"stop_already_disabled", false, 0, rx | tx, true, true},
        {"stop_active_tx", false, TX, 0}, {"stop_active_rx", false, RX, 0},
        {"retune_rx_shortcut", true, RX, rx}, {"retune_tx_shortcut", true, TX, tx},
        {"retune_stale_events", true, TX, rx, true, true, true},
        {"retune_already_disabled", true, 0, rx | tx, true, true},
        {"retune_auto_tx_mode", true, RX, rx, false, false, false, true},
        {"retune_no_shortcut", true, TX, 0}
    };
    int failed = 0;
    for (const auto& test : tests) {
        try {
            verify(test);
            std::cout << "PASS " << test.name << '\n';
        } catch (const std::exception& error) {
            ++failed;
            std::cout << "FAIL " << test.name << ": " << error.what() << '\n';
        }
    }
    std::cout << "cases=" << tests.size() << " failed=" << failed << '\n';
    return failed ? 1 : 0;
}
