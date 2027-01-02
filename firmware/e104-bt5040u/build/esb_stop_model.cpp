// Independent scheduler fixture. Actual constructor/stop/helper functions are
// inserted from exact pinned source, not reimplemented in this fixture.
#include <algorithm>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

struct Model;
static Model* active = nullptr;
struct Timer {
    std::string name;
    bool started = false, used = false;
    int releases = 0;
    explicit Timer(const char* name) : name(name) {}
    void stop();
    void release();
};
struct TimerModule {};
struct Core {
    static Core* instance;
    TimerModule module;
    TimerModule* getTimerModule() { return &module; }
};
Core* Core::instance = nullptr;
struct Radio {
    bool enabled = true;
    int disables = 0;
    void disable();
};
struct Controller {
    Radio* radio;
    explicit Controller(Radio* radio) : radio(radio) {}
};
class ESBController : public Controller {
public:
    TimerModule* timerModule;
    Timer *scanTimer, *timeoutTimer, *pairingTimer;
    bool showAcknowledgements = true, sendAcknowledgements = true;
    bool follow = true, autofind = true, activeScanning = false;
    struct { unsigned char bytes[5] = {}; } filter;
    explicit ESBController(Radio* radio);
    void stop();
    void stopScanning();
    void stopTimeout();
    void stopPairingSniffing();
    void setAutofind(bool autofind);
    void setFollowMode(bool follow);
    void disableAcknowledgementsSniffing();
    void disableAcknowledgementsTransmission();
    void startTimeout();
    void setFollowConfiguration(unsigned char*);
};
struct Model {
    Timer scan{"scan"}, timeout{"timeout"}, pairing{"pairing"}, resurrected{"resurrected-scan"};
    Radio radio;
    ESBController* controller = nullptr;
    bool injectDuringStop = false, injected = false;
    int callbacks = 0, callbacksAfterStop = 0;
    std::vector<std::string> log;

    void fireTimeout(bool afterStop) {
        if (!timeout.started) return;
        ++callbacks;
        callbacksAfterStop += afterStop;
        log.push_back("timeout:callback");
        resurrected.started = resurrected.used = true;
        controller->scanTimer = &resurrected;
    }
    void dispatchPendingAfterStop() {
        fireTimeout(true);
        for (Timer* timer : {&scan, &resurrected, &pairing}) {
            if (timer->started) {
                ++callbacks;
                ++callbacksAfterStop;
                radio.enabled = true;
                log.push_back(timer->name + ":callback");
            }
        }
    }
    bool allStopped() const {
        return !scan.started && !timeout.started && !pairing.started && !resurrected.started;
    }
    void maybeInterrupt() {
        if (injectDuringStop && !injected) {
            injected = true;
            fireTimeout(false);
        }
    }
};
void Timer::stop() {
    // Interface semantics verified at pinned timer.cpp160–169: started=false,
    // compare disabled. IRQ handlers gate inline dispatch on isStarted().
    started = false;
    active->log.push_back(name + ":stop");
}
void Timer::release() {
    if (started || !used) throw std::runtime_error("release without stopped live ownership");
    used = false;
    ++releases;
    active->log.push_back(name + ":release");
}
void Radio::disable() {
    if (!active->allStopped()) active->log.push_back("disable_with_live_producer");
    enabled = false;
    ++disables;
    active->log.push_back("radio:disable");
}
void ESBController::startTimeout() {
    throw std::runtime_error("Stop unexpectedly armed a timeout");
}
void ESBController::setFollowConfiguration(unsigned char*) {
    // Existing setter reloads the receiver. This is intentionally preserved;
    // final disable must still occur after all producers have been cancelled.
    active->maybeInterrupt();
    radio->enabled = true;
    active->log.push_back("follow:configure");
}

// ACTUAL_FUNCTIONS

static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
struct Case {
    const char* name;
    bool scan, timeout, pairing, inject = false, repeat = false;
};
static void verify(const Case& test) {
    Model model;
    active = &model;
    Core core;
    Core::instance = &core;
    ESBController controller(&model.radio);
    model.controller = &controller;
    require(!controller.scanTimer && !controller.timeoutTimer && !controller.pairingTimer,
            "constructor did not initialize timer ownership");
    model.scan.started = model.scan.used = test.scan;
    model.timeout.started = model.timeout.used = test.timeout;
    model.pairing.started = model.pairing.used = test.pairing;
    controller.scanTimer = test.scan ? &model.scan : nullptr;
    controller.timeoutTimer = test.timeout ? &model.timeout : nullptr;
    controller.pairingTimer = test.pairing ? &model.pairing : nullptr;
    model.injectDuringStop = test.inject;
    controller.stop();
    require(model.allStopped(), "a producer remains armed after Stop");
    require(!controller.scanTimer && !controller.timeoutTimer && !controller.pairingTimer,
            "stopped timer ownership was not cleared");
    require(std::find(model.log.begin(), model.log.end(), "disable_with_live_producer") == model.log.end(),
            "radio disabled before all producers stopped");
    require(!model.radio.enabled && model.radio.disables == 1, "Stop did not leave radio disabled once");
    require(!controller.autofind && !controller.follow && !controller.showAcknowledgements && !controller.sendAcknowledgements,
            "existing Stop mode/ACK contract changed");
    require(model.timeout.releases == int(test.timeout) && model.pairing.releases == int(test.pairing) &&
            model.scan.releases == int(test.scan), "initial timer ownership was not released exactly once");
    require(!model.resurrected.started && model.callbacks == 0, "timeout recreated scanning during Stop");
    model.dispatchPendingAfterStop();
    require(model.callbacksAfterStop == 0 && !model.radio.enabled, "pending timer callback restarted RF after Stop");
    if (test.repeat) {
        int releases = model.scan.releases + model.timeout.releases + model.pairing.releases;
        // A released slot can belong to a different controller now; a repeated
        // Stop must not hold or cancel that new ownership through stale pointers.
        model.pairing.used = true;
        controller.stop();
        require(model.pairing.used, "repeated Stop released another owner's timer");
        require(releases == model.scan.releases + model.timeout.releases + model.pairing.releases,
                "repeated Stop released a timer twice");
    }
}
int main() {
    const std::vector<Case> tests = {
        {"cold_stop", false, false, false}, {"scan_only", true, false, false},
        {"timeout_only_indirect_cleanup_control", false, true, false},
        {"pairing_only", false, false, true}, {"scan_and_pairing", true, false, true},
        {"timeout_and_pairing", false, true, true}, {"all_timers", true, true, true},
        {"timeout_recreates_scan_race", true, true, false, true},
        {"timeout_creates_scan_race", false, true, false, true},
        {"repeated_stop_and_reallocated_timer", true, true, true, false, true}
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
