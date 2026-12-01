#include "resources.h"

#include <winsock2.h>
#include <windows.h>
#include <iphlpapi.h>
#include <powrprof.h>
#include <psapi.h>

#include <algorithm>
#include <cstddef>
#include <limits>
#include <memory>
#include <new>

namespace aura {

std::wstring capacity_text(Capacity capacity) {
    if (!valid_capacity(capacity)) return L"Недоступно";
    constexpr std::uint64_t mib = 1024 * 1024;
    return std::to_wstring((capacity.total - capacity.available) / mib) + L" / " +
           std::to_wstring(capacity.total / mib) + L" МиБ";
}

Capacity read_commit() {
    PERFORMANCE_INFORMATION info{};
    if (!GetPerformanceInfo(&info, sizeof(info)) || !info.PageSize ||
        info.CommitTotal > info.CommitLimit ||
        info.CommitLimit > std::numeric_limits<std::uint64_t>::max() / info.PageSize)
        return {};
    return {static_cast<std::uint64_t>(info.CommitLimit - info.CommitTotal) * info.PageSize,
            static_cast<std::uint64_t>(info.CommitLimit) * info.PageSize};
}

unsigned read_cpu_mhz() {
    SYSTEM_INFO system{};
    GetSystemInfo(&system);
    constexpr DWORD max_cpus = 256;
    if (!system.dwNumberOfProcessors || system.dwNumberOfProcessors > max_cpus) return 0;
    // The ProcessorInformation level returns an array with this documented layout.
    struct ProcessorPower {
        ULONG number, max_mhz, current_mhz, limit_mhz, max_idle, current_idle;
    };
    ProcessorPower values[max_cpus]{};
    const auto bytes = static_cast<ULONG>(system.dwNumberOfProcessors * sizeof(values[0]));
    if (CallNtPowerInformation(ProcessorInformation, nullptr, 0, values, bytes) != 0) return 0;
    std::uint64_t total = 0;
    unsigned measured = 0;
    for (DWORD i = 0; i < system.dwNumberOfProcessors; ++i) {
        if (values[i].current_mhz && values[i].current_mhz <= 20000) {
            total += values[i].current_mhz;
            ++measured;
        }
    }
    return measured ? static_cast<unsigned>(total / measured) : 0;
}

std::vector<Volume> read_volumes() {
    auto mask = GetLogicalDrives();
    if (const auto letter = system_drive()) mask |= 1u << (letter - L'A');
    std::vector<Volume> volumes;
    for (unsigned i = 0; i < 26; ++i) {
        if (!(mask & (1u << i))) continue;
        const wchar_t letter = static_cast<wchar_t>(L'A' + i);
        const wchar_t path[] = {letter, L':', L'\\', L'\0'};
        if (GetDriveTypeW(path) != DRIVE_FIXED) continue;

        ULARGE_INTEGER available{}, total{};
        Capacity capacity{};
        if (GetDiskFreeSpaceExW(path, &available, &total, nullptr))
            capacity = {available.QuadPart, total.QuadPart};
        volumes.push_back({letter, capacity});
    }
    return volumes;
}

std::wstring volumes_text(const std::vector<Volume>& volumes) {
    std::wstring text = L"Локальные диски (занято / всего)\r\n";
    if (volumes.empty()) return text + L"Недоступно\r\n";
    for (const auto& volume : volumes)
        text += std::wstring(1, volume.letter) + L":  " + capacity_text(volume.capacity) + L"\r\n";
    return text;
}

NetworkSample read_network() {
    NetworkSample result;
    result.timestamp = GetTickCount();
    ULONG bytes = 0;
    if (GetIfTable(nullptr, &bytes, FALSE) != ERROR_INSUFFICIENT_BUFFER) return result;
    constexpr ULONG max_bytes = 1024 * 1024;
    const auto offset = offsetof(MIB_IFTABLE, table);
    if (bytes < offset || bytes > max_bytes) return result;
    const ULONG allocated = bytes;
    const std::unique_ptr<unsigned char[]> buffer(new (std::nothrow) unsigned char[allocated]);
    if (!buffer) return result;
    auto* table = reinterpret_cast<MIB_IFTABLE*>(buffer.get());
    if (GetIfTable(table, &bytes, FALSE) != NO_ERROR ||
        bytes < offset || bytes > allocated ||
        !table_count_fits(bytes, offset, sizeof(MIB_IFROW), table->dwNumEntries))
        return result;

    for (DWORD i = 0; i < table->dwNumEntries; ++i) {
        // The API uses a variable-length array after the entry count.
        const auto* row = reinterpret_cast<const MIB_IFROW*>(buffer.get() + offset + i * sizeof(MIB_IFROW));
        if (row->dwType == IF_TYPE_SOFTWARE_LOOPBACK) continue;
        const auto length = std::find(row->wszName, row->wszName + MAX_INTERFACE_NAME_LEN, L'\0') - row->wszName;
        // The legacy Unicode field is often an internal GUID. The system code page
        // is used for the bounded display description supplied by the driver.
        wchar_t description[MAXLEN_IFDESCR]{};
        const auto description_length = std::min<DWORD>(row->dwDescrLen, MAXLEN_IFDESCR);
        const int chars = description_length ?
            MultiByteToWideChar(CP_ACP, 0, reinterpret_cast<const char*>(row->bDescr),
                                 static_cast<int>(description_length), description, MAXLEN_IFDESCR) : 0;
        const auto name = chars > 0 ? clean_label(description, chars) : clean_label(row->wszName, length);
        result.interfaces.push_back({row->dwIndex, name, row->dwInOctets, row->dwOutOctets, row->dwSpeed,
                                     row->dwOperStatus == IF_OPER_STATUS_OPERATIONAL ||
                                     row->dwOperStatus == IF_OPER_STATUS_CONNECTED});
    }
    result.valid = true;
    return result;
}

std::wstring network_text(const NetworkSample& before, const NetworkSample& current) {
    std::wstring text = L"Сетевые интерфейсы (приём / передача, КиБ/с)\r\n";
    if (!current.valid || current.interfaces.empty()) return text + L"Недоступно\r\n";
    for (const auto& now : current.interfaces) {
        text += now.name + L" [" + std::to_wstring(now.index) + L"]: ";
        if (!now.connected) {
            text += L"Отключён\r\n";
            continue;
        }
        const auto last = std::find_if(before.interfaces.begin(), before.interfaces.end(),
            [&](const Interface& item) {
                return item.index == now.index && item.name == now.name && item.connected &&
                       item.speed == now.speed;
            });
        if (!before.valid || last == before.interfaces.end()) {
            text += L"Ожидание замера\r\n";
            continue;
        }
        const auto elapsed = current.timestamp - before.timestamp;
        const auto received = bytes_per_second(last->received, now.received, now.speed, elapsed);
        const auto sent = bytes_per_second(last->sent, now.sent, now.speed, elapsed);
        const auto rate = [](std::int64_t bytes) {
            return bytes < 0 ? std::wstring(L"Недоступно") : std::to_wstring(bytes / 1024);
        };
        text += rate(received) + L" / " + rate(sent) + L"\r\n";
    }
    return text;
}

}  // namespace aura
