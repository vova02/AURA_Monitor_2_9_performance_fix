#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace aura {

struct CpuTimes {
    std::uint64_t idle;
    std::uint64_t kernel;
    std::uint64_t user;
};

// GetSystemTimes includes idle ticks in the kernel count.
inline int cpu_percent(const CpuTimes& before, const CpuTimes& after) {
    if (after.idle < before.idle || after.kernel < before.kernel || after.user < before.user)
        return -1;
    const auto idle = after.idle - before.idle;
    const auto kernel = after.kernel - before.kernel;
    const auto user = after.user - before.user;
    if (idle > kernel || (kernel == 0 && user == 0))
        return -1;
    const double busy = static_cast<double>(kernel - idle) + static_cast<double>(user);
    const double total = static_cast<double>(kernel) + static_cast<double>(user);
    return static_cast<int>(100 * busy / total + 0.5);
}

struct Capacity {
    std::uint64_t available = 0;
    std::uint64_t total = 0;
};

struct ProcessIdentity {
    unsigned pid = 0;
    std::uint64_t started = 0;

    bool valid() const { return pid != 0 && started != 0; }
    bool matches(const ProcessIdentity& other) const {
        return valid() && pid == other.pid && started == other.started;
    }
};

struct Process {
    ProcessIdentity identity;
    std::wstring name;
    unsigned threads = 0;
    std::uint64_t cpu_ticks = 0;
    std::uint64_t working_set = 0;
    bool has_memory = false;
};

enum class Termination { sent, unavailable, denied };

bool read_cpu(CpuTimes& times);
Capacity read_memory();
Capacity read_system_disk();
std::wstring system_summary();
bool read_processes(std::vector<Process>& processes);
Termination terminate_process(const ProcessIdentity& identity);

}  // namespace aura
