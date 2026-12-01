#include <cstdint>

#ifdef _WIN32
#include <windows.h>
#ifdef AURA_STATIC_TELEMETRY
#define AURA_EXPORT
#else
#define AURA_EXPORT __declspec(dllexport)
#endif
#else
#include <dlfcn.h>
#define AURA_EXPORT __attribute__((visibility("default")))
#endif

namespace {
// Layouts and enum values from the NVML C API.
using Device = void*;
struct Utilization {
    unsigned gpu;
    unsigned memory;
};
struct Memory {
    unsigned long long total;
    unsigned long long free;
    unsigned long long used;
};

class Driver {
public:
#ifdef _WIN32
    Driver() : handle_(LoadLibraryExW(L"nvml.dll", nullptr,
        LOAD_LIBRARY_SEARCH_SYSTEM32)) {}
    ~Driver() { if (handle_) FreeLibrary(handle_); }
#else
    Driver() : handle_(dlopen("libnvidia-ml.so.1", RTLD_NOW | RTLD_LOCAL)) {}
    ~Driver() { if (handle_) dlclose(handle_); }
#endif

    template <typename Function>
    Function get(const char* name) const {
        if (!handle_) return nullptr;
#ifdef _WIN32
        // FARPROC is the generic loader type. Use the actual NVML signature,
        // including its C calling convention on 32-bit Windows.
        return reinterpret_cast<Function>(
            reinterpret_cast<void (*)()>(GetProcAddress(handle_, name)));
#else
        return reinterpret_cast<Function>(dlsym(handle_, name));
#endif
    }

private:
#ifdef _WIN32
    HMODULE handle_;
#else
    void* handle_;
#endif
};

enum Metric {
    Temperature, Load, GraphicsClock, MemoryClock, UsedMemory,
    TotalMemory, Power, Fan, MetricCount
};
}  // namespace

// Values use Celsius, percent, MHz, bytes, milliwatts and fan percent.
extern "C" AURA_EXPORT unsigned aura_gpu_sample_v1(
    char* name, unsigned name_size, std::uint64_t* values) {
    if (!name || name_size == 0 || !values) return 0;
    name[0] = '\0';
    static const Driver driver;
    using Lifecycle = int (*)();
    const auto init = driver.get<Lifecycle>("nvmlInit_v2");
    const auto shutdown = driver.get<Lifecycle>("nvmlShutdown");
    const auto device_at = driver.get<int (*)(unsigned, Device*)>(
        "nvmlDeviceGetHandleByIndex_v2");
    if (!init || !shutdown || !device_at || init() != 0) return 0;

    unsigned mask = 0;
    Device device = nullptr;
    if (device_at(0, &device) == 0) {
        const auto get_name = driver.get<int (*)(Device, char*, unsigned)>(
            "nvmlDeviceGetName");
        if (get_name && get_name(device, name, name_size) != 0) name[0] = '\0';

        const auto record = [&](Metric metric, std::uint64_t value) {
            values[metric] = value;
            mask |= 1u << metric;
        };
        const auto temperature = driver.get<int (*)(Device, int, unsigned*)>(
            "nvmlDeviceGetTemperature");
        const auto utilization = driver.get<int (*)(Device, Utilization*)>(
            "nvmlDeviceGetUtilizationRates");
        const auto clock = driver.get<int (*)(Device, int, unsigned*)>(
            "nvmlDeviceGetClockInfo");
        const auto memory_info = driver.get<int (*)(Device, Memory*)>(
            "nvmlDeviceGetMemoryInfo");
        const auto power = driver.get<int (*)(Device, unsigned*)>(
            "nvmlDeviceGetPowerUsage");
        const auto fan = driver.get<int (*)(Device, unsigned*)>(
            "nvmlDeviceGetFanSpeed");
        unsigned value = 0;
        Utilization usage{};
        Memory memory{};
        if (temperature && temperature(device, 0, &value) == 0)
            record(Temperature, value);
        if (utilization && utilization(device, &usage) == 0)
            record(Load, usage.gpu);
        if (clock && clock(device, 0, &value) == 0) record(GraphicsClock, value);
        if (clock && clock(device, 2, &value) == 0) record(MemoryClock, value);
        if (memory_info && memory_info(device, &memory) == 0) {
            record(UsedMemory, memory.used);
            record(TotalMemory, memory.total);
        }
        if (power && power(device, &value) == 0) record(Power, value);
        if (fan && fan(device, &value) == 0) record(Fan, value);
    }
    shutdown();
    return mask;
}
