#include "sampler.h"

#include <process.h>
#include <utility>

namespace aura {

Sampler::Sampler() {
    InitializeCriticalSection(&lock_);
    stop_event_ = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    wake_event_ = CreateEventW(nullptr, FALSE, FALSE, nullptr);
}

Sampler::~Sampler() {
    stop();
    if (thread_) {
        WaitForSingleObject(thread_, INFINITE);
        CloseHandle(thread_);
    }
    if (wake_event_) CloseHandle(wake_event_);
    if (stop_event_) CloseHandle(stop_event_);
    DeleteCriticalSection(&lock_);
}

bool Sampler::start(HWND window, UINT notification) {
    if (!stop_event_ || !wake_event_ || thread_) return false;
    window_ = window;
    notification_ = notification;
    thread_ = reinterpret_cast<HANDLE>(_beginthreadex(nullptr, 0, worker_entry, this, 0, nullptr));
    return thread_ != nullptr;
}

void Sampler::show_page(bool processes, bool devices) {
    const LONG value = (processes ? 1 : 0) | (devices ? 2 : 0);
    if (InterlockedExchange(&page_, value) != value && wake_event_) SetEvent(wake_event_);
}

void Sampler::stop() {
    if (stop_event_) SetEvent(stop_event_);
}

bool Sampler::finished() const {
    return !thread_ || WaitForSingleObject(thread_, 0) == WAIT_OBJECT_0;
}

bool Sampler::take(SlowSample& sample) {
    EnterCriticalSection(&lock_);
    const bool ready = pending_;
    if (ready) {
        sample = std::move(latest_);
        pending_ = false;
    }
    LeaveCriticalSection(&lock_);
    return ready;
}

unsigned __stdcall Sampler::worker_entry(void* self) {
    static_cast<Sampler*>(self)->run();
    return 0;
}

void Sampler::run() {
    const HANDLE signals[] = {stop_event_, wake_event_};
    NetworkSample previous;
    std::vector<Volume> volumes;
    bool first = true;
    DWORD last_disk = 0;
    DWORD last_volumes = 0;
    bool had_devices = false;
    Capacity system_disk{};
    unsigned cpu_mhz = 0;
    while (WaitForSingleObject(stop_event_, 0) == WAIT_TIMEOUT) {
        const auto now = GetTickCount();
        SlowSample sample;
        // Fixed volumes can be slower than counters, especially when waking a disk.
        if (first || now - last_disk >= 12000) {
            system_disk = read_system_disk();
            cpu_mhz = read_cpu_mhz();
            last_disk = now;
            first = false;
        }
        sample.disk = system_disk;
        sample.cpu_mhz = cpu_mhz;
        if (WaitForSingleObject(stop_event_, 0) != WAIT_TIMEOUT) break;
        const LONG page = InterlockedCompareExchange(&page_, 0, 0);
        const bool devices = (page & 2) != 0;
        if (devices) {
            if (!had_devices || now - last_volumes >= 12000) {
                volumes = read_volumes();
                last_volumes = now;
            }
            NetworkSample current = read_network();
            sample.devices = volumes_text(volumes) + L"\r\n" + network_text(previous, current);
            previous = std::move(current);
        } else if (had_devices) {
            previous = {};
        }
        had_devices = devices;
        sample.has_processes = (page & 1) != 0;
        if (sample.has_processes) sample.processes_ok = aura::read_processes(sample.processes);
        if (WaitForSingleObject(stop_event_, 0) != WAIT_TIMEOUT) break;

        EnterCriticalSection(&lock_);
        // The channel holds at most one snapshot and one outstanding notification.
        const bool post = !pending_;
        latest_ = std::move(sample);
        pending_ = true;
        LeaveCriticalSection(&lock_);
        if (post && window_ && notification_) PostMessageW(window_, notification_, 0, 0);

        const auto result = WaitForMultipleObjects(2, signals, FALSE, 4000);
        if (result != WAIT_TIMEOUT && result != WAIT_OBJECT_0 + 1) break;
    }
}

}  // namespace aura
