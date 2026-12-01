#include "../sampler.h"

#include <windows.h>
#include <algorithm>
#include <cstring>
#include <iostream>

namespace {

bool stale_process_rejected() {
    wchar_t image[MAX_PATH]{};
    const auto length = GetModuleFileNameW(nullptr, image, MAX_PATH);
    if (!length || length >= MAX_PATH) return false;
    std::wstring command = L"\"" + std::wstring(image) + L"\" --test-child";
    STARTUPINFOW startup{};
    startup.cb = sizeof(startup);
    PROCESS_INFORMATION process{};
    if (!CreateProcessW(image, command.data(), nullptr, nullptr, FALSE, 0, nullptr, nullptr,
                        &startup, &process))
        return false;
    CloseHandle(process.hThread);
    FILETIME creation{}, exit{}, kernel{}, user{};
    bool passed = false;
    if (GetProcessTimes(process.hProcess, &creation, &exit, &kernel, &user)) {
        const auto started = (std::uint64_t{creation.dwHighDateTime} << 32) | creation.dwLowDateTime;
        const auto rejected = aura::terminate_process({process.dwProcessId, started + 1});
        passed = rejected == aura::Termination::unavailable &&
                 WaitForSingleObject(process.hProcess, 0) == WAIT_TIMEOUT;
        if (passed)
            passed = aura::terminate_process({process.dwProcessId, started}) == aura::Termination::sent;
    }
    // Only the child created by this test is eligible for cleanup.
    if (!passed) TerminateProcess(process.hProcess, 1);
    const bool exited = WaitForSingleObject(process.hProcess, 3000) == WAIT_OBJECT_0;
    CloseHandle(process.hProcess);
    return passed && exited;
}

bool sampler_shuts_down() {
    aura::Sampler sampler;
    sampler.show_page(true, true);
    if (!sampler.start(nullptr, 0)) return false;
    aura::SlowSample sample;
    const auto started = GetTickCount();
    bool received = false;
    while (GetTickCount() - started < 5000 && !(received = sampler.take(sample))) Sleep(20);
    const auto sampled = GetTickCount() - started;
    sampler.stop();
    const auto stopping = GetTickCount();
    while (GetTickCount() - stopping < 3000 && !sampler.finished()) Sleep(20);
    std::cout << "  snapshot " << sampled << " ms, stop " << GetTickCount() - stopping << " ms\n";
    return received && sample.has_processes && sample.processes_ok && !sample.devices.empty() &&
           sampler.finished();
}

}  // namespace

int main(int argc, char** argv) {
    if (argc == 2 && std::strcmp(argv[1], "--test-child") == 0) {
        Sleep(30000);
        return 0;
    }

    bool all_passed = true;
    const auto check = [&](bool passed, const char* item) {
        std::cout << (passed ? "PASS " : "FAIL ") << item << '\n';
        all_passed = all_passed && passed;
    };
    aura::CpuTimes before{}, after{};
    const bool first_sample = aura::read_cpu(before);
    Sleep(200);
    check(first_sample && aura::read_cpu(after) && aura::cpu_percent(before, after) >= 0,
          "CPU samples");
    const auto memory = aura::read_memory();
    check(aura::valid_capacity(memory), "physical memory capacity");
    if (memory.available > memory.total)
        std::cout << "  Available bytes " << memory.available << " exceed total " << memory.total << '\n';
    check(aura::valid_capacity(aura::read_commit()), "virtual memory commit capacity");
    check(aura::valid_capacity(aura::read_system_disk()) && !aura::read_volumes().empty(),
          "fixed system drive and volume inventory");
    check(aura::read_network().valid, "legacy network interface table");

    std::vector<aura::Process> processes;
    check(aura::read_processes(processes), "process snapshot");
    const auto self = std::find_if(processes.begin(), processes.end(), [](const aura::Process& process) {
        return process.identity.pid == GetCurrentProcessId();
    });
    const bool have_self = self != processes.end() && self->identity.valid() &&
                           !self->name.empty() && self->threads && self->has_memory;
    check(have_self && !self->image_path.empty(), "current process identity, memory and executable path");
    check(have_self && aura::terminate_process(self->identity) == aura::Termination::unavailable &&
              aura::terminate_process({}) == aura::Termination::unavailable,
          "self-termination and incomplete identity guards");
    check(stale_process_rejected(), "stale identity rejected and owned test child terminated");
    check(!aura::system_summary().empty(), "system description");
    check(sampler_shuts_down(), "worker snapshot and cooperative shutdown");
    return all_passed ? 0 : 1;
}
