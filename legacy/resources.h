#pragma once

#include "monitor.h"

namespace aura {

struct Volume {
    wchar_t letter;
    Capacity capacity;
};

struct Interface {
    std::uint32_t index;
    std::wstring name;
    std::uint32_t received;
    std::uint32_t sent;
    std::uint32_t speed;
    bool connected;
};
struct NetworkSample {
    std::uint32_t timestamp = 0;
    bool valid = false;
    std::vector<Interface> interfaces;
};

// The XP IPv4 table exposes 32-bit byte counters. Reject deltas when a wrap
// would be ambiguous or the observed delta exceeds the stated link speed.
inline std::int64_t bytes_per_second(std::uint32_t before, std::uint32_t after,
                                     std::uint32_t speed, std::uint32_t milliseconds) {
    if (!milliseconds || !speed || speed == UINT32_MAX) return -1;
    const auto maximum = static_cast<std::uint64_t>(speed) * milliseconds / 8000;
    const auto delta = static_cast<std::uint32_t>(after - before);
    if (maximum >= (std::uint64_t{1} << 32) || delta > maximum) return -1;
    return static_cast<std::uint64_t>(delta) * 1000 / milliseconds;
}

inline bool valid_capacity(Capacity capacity) {
    return capacity.total != 0 && capacity.available <= capacity.total;
}

inline bool table_count_fits(std::size_t bytes, std::size_t offset, std::size_t row_size,
                             std::size_t count) {
    return row_size != 0 && bytes >= offset && count <= (bytes - offset) / row_size;
}

inline bool acpi_temperature(unsigned tenths_kelvin, double& celsius) {
    if (tenths_kelvin < 1800 || tenths_kelvin > 5000) return false;
    celsius = tenths_kelvin / 10.0 - 273.15;
    return true;
}

std::wstring capacity_text(Capacity capacity);
std::wstring volumes_text(const std::vector<Volume>& volumes);
std::wstring network_text(const NetworkSample& before, const NetworkSample& current);
Capacity read_commit();
unsigned read_cpu_mhz();
std::vector<Volume> read_volumes();
NetworkSample read_network();

}  // namespace aura
