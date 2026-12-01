#include "hardware.h"
#include "resources.h"

#include <windows.h>

#include <algorithm>
#include <climits>
#include <cwchar>
#include <sstream>

namespace {

HANDLE stop_event = nullptr;

BOOL WINAPI on_break(DWORD kind) {
    if (kind != CTRL_C_EVENT && kind != CTRL_BREAK_EVENT) return FALSE;
    SetEvent(stop_event);
    return TRUE;
}

bool write_output(const std::wstring& text) {
    const HANDLE output = GetStdHandle(STD_OUTPUT_HANDLE);
    if (!output || output == INVALID_HANDLE_VALUE) return false;
    DWORD mode = 0;
    if (GetConsoleMode(output, &mode)) {
        std::size_t offset = 0;
        while (offset < text.size()) {
            const auto chars = static_cast<DWORD>(std::min<std::size_t>(8192, text.size() - offset));
            DWORD written = 0;
            if (!WriteConsoleW(output, text.data() + offset, chars, &written, nullptr) || !written)
                return false;
            offset += written;
        }
        return true;
    }
    if (text.size() > INT_MAX) return false;
    const auto length = static_cast<int>(text.size());
    const int size = WideCharToMultiByte(CP_UTF8, 0, text.data(), length, nullptr, 0, nullptr, nullptr);
    if (size <= 0) return text.empty();
    std::string bytes(size, '\0');
    if (WideCharToMultiByte(CP_UTF8, 0, text.data(), length, &bytes[0], size, nullptr, nullptr) != size)
        return false;
    DWORD offset = 0;
    while (offset < bytes.size()) {
        DWORD written = 0;
        if (!WriteFile(output, bytes.data() + offset, static_cast<DWORD>(bytes.size()) - offset,
                       &written, nullptr) || !written)
            return false;
        offset += written;
    }
    return true;
}

void print_sample(std::wostream& output, const aura::CpuTimes& before, bool had_cpu,
                  const aura::NetworkSample& network, bool print_details,
                  aura::CpuTimes& latest_cpu, bool& has_cpu, aura::NetworkSample& latest_network) {
    has_cpu = aura::read_cpu(latest_cpu);
    const int load = has_cpu && had_cpu ? aura::cpu_percent(before, latest_cpu) : -1;
    const unsigned mhz = aura::read_cpu_mhz();
    output << L"CPU: " << (load < 0 ? L"Недоступно" : std::to_wstring(load) + L" %")
               << L" | Частота ОС: " << (mhz ? std::to_wstring(mhz) + L" МГц" : L"Недоступно")
               << L"\nRAM: " << aura::capacity_text(aura::read_memory())
               << L"\nВиртуальная память (commit): " << aura::capacity_text(aura::read_commit()) << L'\n';
    if (print_details) output << aura::volumes_text(aura::read_volumes());
    latest_network = aura::read_network();
    output << aura::network_text(network, latest_network);
}

void print_processes(std::wostream& output) {
    std::vector<aura::Process> processes;
    if (!aura::read_processes(processes)) {
        output << L"Список процессов недоступен\n";
        return;
    }
    output << L"PID\tCPU (с)\t    Процесс\n";
    for (const auto& process : processes) {
        output << process.identity.pid << L'\t'
                   << (process.identity.valid() ? std::to_wstring(process.cpu_ticks / 10000000) : L"—")
                   << L'\t' << process.name << L'\n';
    }
}

unsigned parse_interval(const wchar_t* input) {
    if (!input[0] || std::wcslen(input) > 2) return 0;
    unsigned value = 0;
    for (; *input; ++input) {
        if (*input < L'0' || *input > L'9') return 0;
        value = value * 10 + (*input - L'0');
    }
    return value <= 60 ? value : 0;
}

}  // namespace

int wmain(int argc, wchar_t** argv) {
    if (!SetDllDirectoryW(L"")) return 1;
    if (argc == 2 && std::wcscmp(argv[1], L"--hardware") == 0) {
        std::wostringstream output;
        aura::print_hardware(output);
        return write_output(output.str()) ? 0 : 1;
    }
    if (argc == 2 && std::wcscmp(argv[1], L"--processes") == 0) {
        std::wostringstream output;
        print_processes(output);
        return write_output(output.str()) ? 0 : 1;
    }
    const unsigned interval = argc == 3 && std::wcscmp(argv[1], L"--watch") == 0 ?
        parse_interval(argv[2]) : 0;
    if (argc != 1 && !interval) {
        if (!write_output(L"Usage: AuraMonitorLegacy-cli [--watch 1..60 | --processes | --hardware]\n")) return 1;
        return argc == 2 && std::wcscmp(argv[1], L"--help") == 0 ? 0 : 2;
    }

    if (!write_output(aura::system_summary() + L'\n')) return 1;
    aura::CpuTimes previous{};
    bool had_cpu = aura::read_cpu(previous);
    auto network = aura::read_network();
    Sleep(1000);
    if (interval) {
        stop_event = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        if (!stop_event || !SetConsoleCtrlHandler(on_break, TRUE)) {
            if (stop_event) CloseHandle(stop_event);
            return 1;
        }
    }

    bool first = true;
    bool output_ok = true;
    do {
        aura::CpuTimes current{};
        bool has_cpu = false;
        aura::NetworkSample latest;
        std::wostringstream output;
        print_sample(output, previous, had_cpu, network, first, current, has_cpu, latest);
        previous = current;
        had_cpu = has_cpu;
        network = std::move(latest);
        first = false;
        if (interval) output << L'\n';
        output_ok = write_output(output.str());
    } while (output_ok && interval && WaitForSingleObject(stop_event, interval * 1000) == WAIT_TIMEOUT);

    if (interval) {
        SetConsoleCtrlHandler(on_break, FALSE);
        // Keep the event live until process exit: an in-flight console
        // handler may still have the event while the callback is removed.
    }
    return output_ok ? 0 : 1;
}
