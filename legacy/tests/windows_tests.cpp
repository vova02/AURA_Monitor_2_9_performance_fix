#include "../monitor.h"

#include <windows.h>
#include <algorithm>
#include <iostream>

int main() {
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
    check(memory.total && memory.available <= memory.total, "physical memory capacity");
    if (memory.available > memory.total)
        std::cout << "  Available bytes " << memory.available << " exceed total " << memory.total << '\n';
    const auto disk = aura::read_system_disk();
    check(disk.total && disk.available <= disk.total, "fixed system drive capacity");

    std::vector<aura::Process> processes;
    check(aura::read_processes(processes), "process snapshot");
    const auto self = std::find_if(processes.begin(), processes.end(), [](const aura::Process& process) {
        return process.identity.pid == GetCurrentProcessId();
    });
    const bool have_self = self != processes.end() && self->identity.valid() &&
                           !self->name.empty() && self->threads && self->has_memory;
    check(have_self, "current process name, identity, threads and working set");
    check(have_self && aura::terminate_process(self->identity) == aura::Termination::unavailable &&
              aura::terminate_process({}) == aura::Termination::unavailable,
          "self-termination and incomplete identity guards");
    check(!aura::system_summary().empty(), "system description");
    return all_passed ? 0 : 1;
}
