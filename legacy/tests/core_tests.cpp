#include "../monitor.h"

#include <iostream>
#include <limits>

int main() {
    using aura::CpuTimes;
    using aura::ProcessIdentity;
    using aura::cpu_percent;
    const auto maximum = std::numeric_limits<std::uint64_t>::max();

    const bool cpu_ok = cpu_percent({10, 20, 10}, {14, 30, 20}) == 80 &&
                        cpu_percent({0, 0, 0}, {20, 20, 0}) == 0 &&
                        cpu_percent({0, 0, 0}, {0, 0, 20}) == 100 &&
                        cpu_percent({0, 0, 0}, {0, maximum, maximum}) == 100 &&
                        cpu_percent({0, 0, 0}, {0, 0, 0}) == -1 &&
                        cpu_percent({0, 0, 0}, {2, 1, 0}) == -1 &&
                        cpu_percent({10, 20, 10}, {9, 19, 9}) == -1;
    const bool identity_ok = ProcessIdentity{425, 123}.matches({425, 123}) &&
                             !ProcessIdentity{425, 123}.matches({425, 124}) &&
                             !ProcessIdentity{425, 123}.matches({426, 123}) &&
                             !ProcessIdentity{425, 0}.matches({425, 0}) &&
                             !ProcessIdentity{0, 123}.matches({0, 123});
    if (!cpu_ok || !identity_ok) {
        std::cerr << "CPU arithmetic: " << cpu_ok << ", process identity: " << identity_ok << '\n';
        return 1;
    }
    std::cout << "CPU arithmetic (7 cases) and process identity (5 cases) passed\n";
}
