#include "monitor.h"

#include <windows.h>
#include <psapi.h>
#include <tlhelp32.h>

namespace aura {
namespace {

class Handle {
public:
    explicit Handle(HANDLE value) : value_(value) {}
    ~Handle() { if (*this) CloseHandle(value_); }
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;

    explicit operator bool() const { return value_ && value_ != INVALID_HANDLE_VALUE; }
    HANDLE get() const { return value_; }

private:
    HANDLE value_;
};

std::uint64_t as_ticks(FILETIME value) {
    return (static_cast<std::uint64_t>(value.dwHighDateTime) << 32) | value.dwLowDateTime;
}

std::wstring process_name(const wchar_t* name) {
    std::wstring display;
    for (; *name; ++name) {
        const wchar_t c = *name;
        if (c >= L' ' && !(c >= 0x7f && c <= 0x9f) &&
            !(c >= 0x2028 && c <= 0x202e) && !(c >= 0x2066 && c <= 0x2069))
            display += c;
    }
    return display.empty() ? L"—" : display;
}

bool read_times(HANDLE process, Process& sample) {
    FILETIME creation{}, exit{}, kernel{}, user{};
    if (!GetProcessTimes(process, &creation, &exit, &kernel, &user))
        return false;
    sample.identity.started = as_ticks(creation);
    sample.cpu_ticks = as_ticks(kernel) + as_ticks(user);
    return true;
}

void read_process_usage(Process& sample) {
    if (sample.identity.pid == 0) return;

    const Handle with_memory(OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ,
                                         FALSE, sample.identity.pid));
    if (with_memory && read_times(with_memory.get(), sample)) {
        PROCESS_MEMORY_COUNTERS memory{};
        memory.cb = sizeof(memory);
        if (GetProcessMemoryInfo(with_memory.get(), &memory, sizeof(memory))) {
            sample.working_set = memory.WorkingSetSize;
            sample.has_memory = true;
        }
        return;
    }
    // Vista and later can expose time for processes that deny the stronger rights.
    const Handle limited(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, sample.identity.pid));
    if (limited && read_times(limited.get(), sample)) return;

    const Handle query(OpenProcess(PROCESS_QUERY_INFORMATION, FALSE, sample.identity.pid));
    if (query) read_times(query.get(), sample);
}

}  // namespace

bool read_cpu(CpuTimes& times) {
    FILETIME idle{}, kernel{}, user{};
    if (!GetSystemTimes(&idle, &kernel, &user)) return false;
    times = {as_ticks(idle), as_ticks(kernel), as_ticks(user)};
    return true;
}

Capacity read_memory() {
    MEMORYSTATUSEX memory{};
    memory.dwLength = sizeof(memory);
    if (!GlobalMemoryStatusEx(&memory)) return {};
    return {memory.ullAvailPhys, memory.ullTotalPhys};
}

Capacity read_system_disk() {
    wchar_t directory[MAX_PATH]{};
    const UINT length = GetWindowsDirectoryW(directory, MAX_PATH);
    if (length < 3 || length >= MAX_PATH || directory[1] != L':' || directory[2] != L'\\')
        return {};

    const wchar_t drive[] = {directory[0], L':', L'\\', L'\0'};
    if (GetDriveTypeW(drive) != DRIVE_FIXED) return {};
    ULARGE_INTEGER available{}, total{};
    if (!GetDiskFreeSpaceExW(drive, &available, &total, nullptr)) return {};
    return {available.QuadPart, total.QuadPart};
}

std::wstring system_summary() {
    SYSTEM_INFO system{};
    GetNativeSystemInfo(&system);
    std::wstring summary = L"Логических процессоров: " + std::to_wstring(system.dwNumberOfProcessors);
    const wchar_t* architecture = L"не определена";
    if (system.wProcessorArchitecture == PROCESSOR_ARCHITECTURE_AMD64) architecture = L"x64";
    if (system.wProcessorArchitecture == PROCESSOR_ARCHITECTURE_INTEL) architecture = L"x86";
    summary += L"  |  Архитектура: ";
    summary += architecture;

    OSVERSIONINFOEXW version{};
    version.dwOSVersionInfoSize = sizeof(version);
    if (GetVersionExW(reinterpret_cast<OSVERSIONINFOW*>(&version))) {
        summary += L"\r\nWindows " + std::to_wstring(version.dwMajorVersion) +
                   L"." + std::to_wstring(version.dwMinorVersion) +
                   L"  |  Сборка " + std::to_wstring(version.dwBuildNumber);
        if (version.wServicePackMajor)
            summary += L"  |  SP" + std::to_wstring(version.wServicePackMajor);
    }
    return summary;
}

bool read_processes(std::vector<Process>& processes) {
    FILETIME started{};
    GetSystemTimeAsFileTime(&started);
    const auto snapshot_time = as_ticks(started);
    const Handle snapshot(CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0));
    if (!snapshot) return false;

    PROCESSENTRY32W entry{};
    entry.dwSize = sizeof(entry);
    if (!Process32FirstW(snapshot.get(), &entry)) return false;
    std::vector<Process> rows;
    do {
        Process process;
        process.identity.pid = entry.th32ProcessID;
        process.name = process_name(entry.szExeFile);
        process.threads = entry.cntThreads;
        read_process_usage(process);
        if (process.identity.started > snapshot_time) {
            process.identity.started = 0;
            process.cpu_ticks = 0;
            process.has_memory = false;
        }
        rows.push_back(std::move(process));
    } while (Process32NextW(snapshot.get(), &entry));
    if (GetLastError() != ERROR_NO_MORE_FILES) return false;
    processes.swap(rows);
    return true;
}

Termination terminate_process(const ProcessIdentity& identity) {
    if (!identity.valid() || identity.pid == GetCurrentProcessId())
        return Termination::unavailable;

    const Handle process(OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_TERMINATE,
                                     FALSE, identity.pid));
    if (!process)
        return GetLastError() == ERROR_ACCESS_DENIED ? Termination::denied : Termination::unavailable;

    Process current;
    current.identity.pid = identity.pid;
    if (!read_times(process.get(), current) || !identity.matches(current.identity))
        return Termination::unavailable;
    // The creation time and termination refer to the same kernel process handle.
    return TerminateProcess(process.get(), 1) ? Termination::sent : Termination::denied;
}

}  // namespace aura
