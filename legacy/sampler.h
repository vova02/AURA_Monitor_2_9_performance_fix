#pragma once

#include "resources.h"

#include <windows.h>

namespace aura {

struct SlowSample {
    unsigned cpu_mhz = 0;
    Capacity disk;
    bool has_processes = false;
    bool processes_ok = false;
    std::vector<Process> processes;
    std::wstring devices;
};

// This worker owns slow system queries. Only value snapshots are shared with the UI.
class Sampler {
public:
    Sampler();
    ~Sampler();
    Sampler(const Sampler&) = delete;
    Sampler& operator=(const Sampler&) = delete;

    bool start(HWND window, UINT notification);
    void show_page(bool processes, bool devices);
    void stop();
    bool finished() const;
    bool take(SlowSample& sample);

private:
    static unsigned __stdcall worker_entry(void* self);
    void run();

    CRITICAL_SECTION lock_{};
    HANDLE stop_event_ = nullptr;
    HANDLE wake_event_ = nullptr;
    HANDLE thread_ = nullptr;
    HWND window_ = nullptr;
    UINT notification_ = 0;
    volatile LONG page_ = 0;
    bool pending_ = false;
    SlowSample latest_;
};

}  // namespace aura
