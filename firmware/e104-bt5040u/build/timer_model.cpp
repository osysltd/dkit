// Independent host MMIO/scheduler model. The complete exact timer.cpp body is
// inserted below with only its target include directives removed.
#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

#define TIMER_PRESCALER 4
#define NUMBER_OF_TIMERS_4 4
#define NUMBER_OF_TIMERS_3 6
constexpr int TIMER3_IRQn = 3, TIMER4_IRQn = 4;
constexpr uint32_t TIMER_MODE_MODE_Timer = 0, TIMER_BITMODE_BITMODE_32Bit = 3;
constexpr uint32_t TIMER_INTENCLR_COMPARE0_Msk = 1u << 16;
constexpr uint32_t TIMER_INTENCLR_COMPARE1_Msk = 1u << 17;
constexpr uint32_t TIMER_INTENCLR_COMPARE2_Msk = 1u << 18;
constexpr uint32_t TIMER_INTENCLR_COMPARE3_Msk = 1u << 19;
constexpr uint32_t TIMER_INTENCLR_COMPARE4_Msk = 1u << 20;
constexpr uint32_t TIMER_INTENCLR_COMPARE5_Msk = 1u << 21;
struct Model;
struct Hardware;
static Model* active = nullptr;
enum Field { Compare, Event, Capture };
struct Cell {
    Hardware* hardware = nullptr;
    Field field = Compare;
    int channel = 0;
    uint32_t value = 0;
    operator uint32_t() const { return value; }
    Cell& operator=(uint32_t value);
};
struct Channels {
    std::array<Cell, 6> cells;
    Channels(Hardware* hardware, Field field) {
        for (int i = 0; i < 6; ++i) {
            cells[i].hardware = hardware;
            cells[i].field = field;
            cells[i].channel = i;
        }
    }
    Cell& operator[](int channel) {
        if (channel < 0 || channel >= 6) throw std::runtime_error("MMIO channel outside0..5");
        return cells[channel];
    }
};
struct InterruptMask {
    Hardware* hardware;
    bool clear;
    operator uint32_t() const;
    InterruptMask& operator=(uint32_t mask);
    InterruptMask& operator|=(uint32_t mask) { return operator=(uint32_t(*this) | mask); }
};
struct Hardware {
    int base;
    uint32_t enabled = 0;
    bool irqEnabled = false, pending = false;
    Channels CC{this, Compare}, EVENTS_COMPARE{this, Event}, TASKS_CAPTURE{this, Capture};
    InterruptMask INTENSET{this, false}, INTENCLR{this, true};
    uint32_t MODE = 0, BITMODE = 0, PRESCALER = 0, TASKS_CLEAR = 0, TASKS_START = 0;
    explicit Hardware(int base) : base(base) {}
    bool asserted() const {
        for (int i = 0; i < 6; ++i)
            if ((enabled & (1u << (16 + i))) && EVENTS_COMPARE.cells[i].value) return true;
        return false;
    }
};
struct ClockRegisters { uint32_t EVENTS_HFCLKSTARTED = 1, TASKS_HFCLKSTART = 0; } clockRegisters;
struct Controller {
    int calls = 0;
    std::vector<uint32_t> at;
    bool callback();
};
typedef bool (Controller::*ControllerCallback)(void);
enum TimerMode { SINGLE_SHOT = 1, REPEATED = 2 };
class Timer {
    int id, base, duration, lastTimestamp = 0;
    TimerMode mode;
    Controller* controller;
    ControllerCallback callback;
    bool started, used;
public:
    Timer(int id, int base);
    int getLastTimestamp();
    void setLastTimestamp(int timestamp);
    void setMode(TimerMode mode);
    void setCallback(ControllerCallback callback, Controller* controller);
    void update(int duration, int timestamp);
    void update(int duration);
    void start();
    void stop();
    bool isStarted();
    bool isUsed();
    ControllerCallback getCallback();
    Controller* getController();
    TimerMode getMode();
    int getDuration();
    void setUsed(bool used);
    void release();
    int getId();
};
class TimerModule {
public:
    Timer* timers[NUMBER_OF_TIMERS_4 + NUMBER_OF_TIMERS_3] = {};
    static TimerModule* instance;
    TimerModule();
    uint32_t getTimestamp();
    Timer* getTimer();
    void releaseTimer(Timer* timer);
    ~TimerModule() { for (Timer* timer : timers) delete timer; } // Fixture ownership only.
};
extern "C" void TIMER3_IRQHandler();
extern "C" void TIMER4_IRQHandler();
struct Model {
    Hardware hw3{3}, hw4{4};
    uint32_t now = 100;
    bool interruptBeforeDisable = false;
    std::vector<std::string> log;
    Model() { active = this; }
    Hardware& hw(int base) { return base == 4 ? hw4 : hw3; }
    void dispatch(Hardware& hardware) {
        if (!hardware.irqEnabled || (!hardware.pending && !hardware.asserted())) return;
        hardware.pending = false;
        if (hardware.base == 4) TIMER4_IRQHandler(); else TIMER3_IRQHandler();
        hardware.pending = hardware.asserted();
    }
    void advance(uint32_t until) {
        while (now < until) {
            ++now;
            for (Hardware* hardware : {&hw3, &hw4}) {
                for (int i = 0; i < 6; ++i)
                    if (hardware->CC.cells[i].value && hardware->CC.cells[i].value == now)
                        hardware->EVENTS_COMPARE.cells[i].value = 1;
                hardware->pending = hardware->asserted();
                dispatch(*hardware);
            }
        }
    }
};
bool Controller::callback() { ++calls; at.push_back(active->now); return true; }
Cell& Cell::operator=(uint32_t data) {
    if (field == Capture) {
        if (data) hardware->CC[channel].value = active->now;
    } else {
        value = data;
        active->log.push_back(std::to_string(hardware->base) + ":" +
                              (field == Event ? "event:" : "cc:") + std::to_string(channel));
    }
    return *this;
}
InterruptMask::operator uint32_t() const { return hardware->enabled; }
InterruptMask& InterruptMask::operator=(uint32_t mask) {
    if (clear) hardware->enabled &= ~mask; else hardware->enabled |= mask;
    return *this;
}
#define NRF_TIMER3 (&active->hw3)
#define NRF_TIMER4 (&active->hw4)
#define NRF_CLOCK (&clockRegisters)
void NVIC_SetPriority(int, int) {}
void NVIC_DisableIRQ(int irq) {
    auto& hardware = active->hw(irq);
    if (active->interruptBeforeDisable) {
        active->interruptBeforeDisable = false;
        active->dispatch(hardware);
    }
    hardware.irqEnabled = false;
}
void NVIC_ClearPendingIRQ(int irq) { active->hw(irq).pending = active->hw(irq).asserted(); }
void NVIC_EnableIRQ(int irq) {
    auto& hardware = active->hw(irq);
    hardware.irqEnabled = true;
    active->dispatch(hardware);
}

// ACTUAL_TIMER_CPP

static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
static int baseOf(int pool) { return pool < NUMBER_OF_TIMERS_4 ? 4 : 3; }
static int channelOf(int pool) { return pool < NUMBER_OF_TIMERS_4 ? pool : pool - NUMBER_OF_TIMERS_4; }
static void setup(Timer* timer, Controller* owner, int duration = 20) {
    timer->setCallback(&Controller::callback, owner);
    timer->setMode(SINGLE_SHOT);
    timer->update(duration);
}
static void mapping(int pool) {
    Model model;
    TimerModule module;
    Timer* timer = module.timers[pool];
    int channel = channelOf(pool);
    auto& hardware = model.hw(baseOf(pool));
    require(timer->getId() == channel, "global pool index used as physical Timer channel");
    Controller owner;
    setup(timer, &owner);
    timer->start();
    require(hardware.CC[channel].value == 120, "start programmed the wrong physical CC");
    require(hardware.enabled == (1u << (16 + channel)), "start armed the wrong channel interrupt");
    model.advance(119);
    require(owner.calls == 0, "fresh timer fired before its deadline");
    model.advance(120);
    require(owner.calls == 1 && owner.at[0] == 120, "physical ISR did not dispatch the matching pool slot");
    timer->update(30, 120);
    require(hardware.CC[channel].value == 150, "update programmed the wrong physical CC");
    model.advance(150);
    require(owner.calls == 2, "updated deadline did not dispatch");
    timer->stop();
    require(hardware.CC[channel].value == 0 && !(hardware.enabled & (1u << (16 + channel))),
            "stop cleared the wrong physical CC/interrupt");
    model.advance(200);
    require(owner.calls == 2, "stopped timer still dispatched");
}
#ifdef STALE_CASES
static void reuse(int pool, bool preempt = false) {
    Model model;
    TimerModule module;
    auto& hardware = model.hw(baseOf(pool));
    int channel = channelOf(pool);
    Timer* timer = module.timers[pool];
    Controller oldOwner, newOwner;
    setup(timer, &oldOwner, 50);
    timer->start();
    timer->stop();
    hardware.EVENTS_COMPARE[channel].value = 1; // Pending old-slot event, including a late arrival.
    hardware.pending = true;
    setup(timer, &newOwner, 50);
    model.interruptBeforeDisable = preempt;
    timer->start();
    require(newOwner.calls == 0 && oldOwner.calls == 0, "stale event invoked a callback before the new deadline");
    require(hardware.CC[channel].value == 150, "stale event consumed the newly programmed comparator");
    model.advance(149);
    require(newOwner.calls == 0, "reused slot fired early");
    model.advance(150);
    require(newOwner.calls == 1 && newOwner.at[0] == 150, "reused slot did not fire exactly at its new deadline");
}
static void stopPreservesOther(int pool) {
    Model model;
    TimerModule module;
    int base = baseOf(pool), channel = channelOf(pool);
    int otherChannel = channel == 0 ? 1 : 0;
    int otherPool = base == 4 ? otherChannel : NUMBER_OF_TIMERS_4 + otherChannel;
    auto& hardware = model.hw(base);
    Timer *timer = module.timers[pool], *other = module.timers[otherPool];
    Controller owner, otherOwner;
    setup(timer, &owner, 50);
    setup(other, &otherOwner, 60);
    timer->start();
    other->start();
    hardware.EVENTS_COMPARE[channel].value = 1;
    hardware.EVENTS_COMPARE[otherChannel].value = 1;
    bool irq = hardware.irqEnabled;
    timer->stop();
    require(hardware.EVENTS_COMPARE[channel].value == 0, "Stop retained its owned stale compare event");
    require(hardware.EVENTS_COMPARE[otherChannel].value == 1 && hardware.CC[otherChannel].value == 160,
            "Stop cleared another channel's event/deadline");
    require(hardware.irqEnabled == irq && (hardware.enabled & (1u << (16 + otherChannel))),
            "Stop changed shared IRQ or another channel's interrupt enable");
    hardware.pending = true;
    model.dispatch(hardware);
    require(owner.calls == 0 && otherOwner.calls == 1, "Stop lost or misrouted another pending callback");
}
static void startPreservesOther(int pool) {
    Model model;
    TimerModule module;
    int base = baseOf(pool), channel = channelOf(pool), otherChannel = channel == 0 ? 1 : 0;
    int otherPool = base == 4 ? otherChannel : NUMBER_OF_TIMERS_4 + otherChannel;
    auto& hardware = model.hw(base);
    Controller owner, otherOwner;
    setup(module.timers[otherPool], &otherOwner, 60);
    module.timers[otherPool]->start();
    hardware.EVENTS_COMPARE[otherChannel].value = 1;
    hardware.EVENTS_COMPARE[channel].value = 1;
    if (base == 4) hardware.EVENTS_COMPARE[4].value = 1; // Reserved channel must remain untouched.
    setup(module.timers[pool], &owner, 50);
    module.timers[pool]->start();
    require(owner.calls == 0 && otherOwner.calls == 1, "Start consumed owned stale event or discarded another event");
    require((hardware.enabled & (1u << (16 + otherChannel))) != 0, "Start masked another compare interrupt");
    if (base == 4) require(hardware.EVENTS_COMPARE[4].value == 1, "Start cleared an unrelated reserved event");
    model.advance(150);
    require(owner.calls == 1, "fresh deadline after shared IRQ start did not fire");
}
#endif
int main() {
    int total = 0, failed = 0;
    auto run = [&](const std::string& name, auto test) {
        ++total;
        try { test(); std::cout << "PASS " << name << '\n'; }
        catch (const std::exception& error) { ++failed; std::cout << "FAIL " << name << ": " << error.what() << '\n'; }
    };
    for (int pool = 0; pool < NUMBER_OF_TIMERS_4 + NUMBER_OF_TIMERS_3; ++pool) {
        run("mapping_" + std::to_string(pool), [=] { mapping(pool); });
#ifdef STALE_CASES
        run("reuse_" + std::to_string(pool), [=] { reuse(pool); });
        run("stop_other_" + std::to_string(pool), [=] { stopPreservesOther(pool); });
        run("start_other_" + std::to_string(pool), [=] { startPreservesOther(pool); });
#endif
    }
#ifdef STALE_CASES
    run("pending_before_start_critical_section", [] { reuse(0, true); });
#endif
    std::cout << "cases=" << total << " failed=" << failed << '\n';
    return failed ? 1 : 0;
}
