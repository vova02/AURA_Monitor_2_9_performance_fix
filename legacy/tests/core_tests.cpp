#include "../resources.h"

#include <cmath>
#include <iostream>
#include <limits>

int main() {
    using namespace aura;
    const auto maximum = std::numeric_limits<std::uint64_t>::max();
    unsigned failures = 0;
    const auto check = [&](bool passed, const char* description) {
        if (!passed) {
            std::cerr << "FAIL " << description << '\n';
            ++failures;
        }
    };

    check(cpu_percent({10, 20, 10}, {14, 30, 20}) == 80, "CPU kernel includes idle");
    check(cpu_percent({0, 0, 0}, {20, 20, 0}) == 0, "idle CPU");
    check(cpu_percent({0, 0, 0}, {0, 0, 20}) == 100, "busy CPU");
    check(cpu_percent({0, 0, 0}, {0, maximum, maximum}) == 100, "large CPU counters");
    check(cpu_percent({0, 0, 0}, {0, 0, 0}) == -1, "empty CPU interval");
    check(cpu_percent({0, 0, 0}, {2, 1, 0}) == -1, "inconsistent CPU interval");
    check(cpu_percent({10, 20, 10}, {9, 19, 9}) == -1, "reset CPU counters");

    check(ProcessIdentity{425, 123}.matches({425, 123}), "same process");
    check(!ProcessIdentity{425, 123}.matches({425, 124}), "reused PID");
    check(!ProcessIdentity{425, 123}.matches({426, 123}), "different PID");
    check(!ProcessIdentity{425, 0}.matches({425, 0}), "unknown creation time");
    check(!ProcessIdentity{0, 123}.matches({0, 123}), "PID zero");

    check(valid_capacity({1024, 1024}), "empty used RAM");
    check(!valid_capacity({2048, 1024}), "inconsistent RAM");
    check(!valid_capacity({0, 0}), "missing capacity");
    check(bytes_per_second(100, 500, 100000000, 2000) == 200, "network rate");
    check(bytes_per_second(UINT32_MAX - 99, 100, 100000000, 1000) == 200, "network wrap");
    check(bytes_per_second(1000, 500, 100000000, 1000) == -1, "network reset");
    check(bytes_per_second(0, 100, 1000000000, 60000) == -1, "ambiguous network wrap");
    check(bytes_per_second(0, 100, UINT32_MAX, 1000) == -1, "unknown network speed");
    check(bytes_per_second(0, 100, 100000000, 0) == -1, "zero network interval");

    check(table_count_fits(1024, 4, 12, 85), "bounded interface rows");
    check(!table_count_fits(1024, 4, 12, UINT32_MAX), "oversized declared row count");
    check(!table_count_fits(2, 4, 12, 0), "truncated interface header");
    check(!table_count_fits(1024, 4, 0, 1), "zero-sized interface row");

    double celsius = 0;
    check(acpi_temperature(3132, celsius) && std::abs(celsius - 40.05) < 0.001, "ACPI units");
    check(!acpi_temperature(UINT32_MAX, celsius), "ACPI invalid sentinel");
    check(!acpi_temperature(0, celsius), "ACPI no reading");
    if (failures) return 1;
    std::cout << "28 CPU, identity, capacity, network and ACPI checks passed\n";
}
