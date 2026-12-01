#include "hardware.h"
#include "resources.h"

#include <windows.h>
#include <wbemidl.h>

#include <algorithm>
#include <iomanip>
#include <ostream>

extern "C" unsigned aura_gpu_sample_v1(char*, unsigned, std::uint64_t*);

namespace aura {
namespace {

template <typename T>
class ComPtr {
public:
    ComPtr() = default;
    ~ComPtr() { if (pointer_) pointer_->Release(); }
    ComPtr(const ComPtr&) = delete;
    ComPtr& operator=(const ComPtr&) = delete;
    T* get() const { return pointer_; }
    T** receive() { return &pointer_; }
    T* operator->() const { return pointer_; }

private:
    T* pointer_ = nullptr;
};

class Bstr {
public:
    explicit Bstr(const wchar_t* text) : value(SysAllocString(text)) {}
    ~Bstr() { SysFreeString(value); }
    Bstr(const Bstr&) = delete;
    Bstr& operator=(const Bstr&) = delete;
    const BSTR value;
};

class Property {
public:
    Property(IWbemClassObject& row, const wchar_t* name) {
        VariantInit(&value);
        row.Get(name, 0, &value, nullptr, nullptr);
    }
    ~Property() { VariantClear(&value); }
    Property(const Property&) = delete;
    Property& operator=(const Property&) = delete;
    VARIANT value{};
};

std::wstring text_property(IWbemClassObject& row, const wchar_t* name) {
    const Property property(row, name);
    if (property.value.vt != VT_BSTR || !property.value.bstrVal) return L"";
    return clean_label(property.value.bstrVal,
                       (std::min<UINT>)(SysStringLen(property.value.bstrVal), 256));
}

class ComSession {
public:
    ComSession() : started_(SUCCEEDED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) {
        if (started_)
            ready = SUCCEEDED(CoInitializeSecurity(nullptr, -1, nullptr, nullptr,
                RPC_C_AUTHN_LEVEL_PKT_PRIVACY, RPC_C_IMP_LEVEL_IMPERSONATE,
                nullptr, EOAC_NONE, nullptr));
    }
    ~ComSession() { if (started_) CoUninitialize(); }
    ComSession(const ComSession&) = delete;
    ComSession& operator=(const ComSession&) = delete;
    bool ready = false;
private:
    const bool started_;
};

class Wmi {
public:
    Wmi(IWbemLocator* locator, const wchar_t* space) {
        const Bstr name(space);
        if (!locator || !name.value ||
            FAILED(locator->ConnectServer(name.value, nullptr, nullptr, nullptr,
                  WBEM_FLAG_CONNECT_USE_MAX_WAIT, nullptr, nullptr, services_.receive())))
            return;
        ready_ = SUCCEEDED(CoSetProxyBlanket(services_.get(), RPC_C_AUTHN_WINNT,
                  RPC_C_AUTHZ_NONE, nullptr, RPC_C_AUTHN_LEVEL_PKT_PRIVACY,
                  RPC_C_IMP_LEVEL_IMPERSONATE, nullptr, EOAC_NONE));
    }

    template<typename Read>
    bool query(const wchar_t* statement, Read read) const {
        if (!ready_) return false;
        const Bstr language(L"WQL");
        const Bstr sql(statement);
        ComPtr<IEnumWbemClassObject> rows;
        if (!language.value || !sql.value ||
            FAILED(services_->ExecQuery(language.value, sql.value,
                WBEM_FLAG_FORWARD_ONLY | WBEM_FLAG_RETURN_IMMEDIATELY, nullptr, rows.receive())))
            return false;

        bool any = false;
        const auto started = GetTickCount();
        for (unsigned count = 0; count < 32; ++count) {
            const auto elapsed = GetTickCount() - started;
            if (elapsed >= 4000) break;
            ComPtr<IWbemClassObject> row;
            ULONG fetched = 0;
            const HRESULT result = rows->Next(4000 - elapsed, 1, row.receive(), &fetched);
            if (FAILED(result) || !fetched || !row.get()) break;
            any = read(*row.get()) || any;
        }
        return any;
    }

private:
    bool ready_ = false;
    ComPtr<IWbemServices> services_;
};

void print_names(std::wostream& output, const Wmi& source, const wchar_t* title,
                 const wchar_t* statement, const wchar_t* property) {
    output << title << L":\n";
    if (!source.query(statement, [&](IWbemClassObject& row) {
        const auto name = text_property(row, property);
        if (name.empty()) return false;
        output << L"  " << name << L'\n';
        return true;
    })) output << L"  Недоступно\n";
}

void print_nvml(std::wostream& output) {
    output << L"NVIDIA NVML (первый GPU):\n";
    // The safe loader flag must be supported. The XP loader is never asked
    // to find a vendor DLL. On patched Win7+ this is a System32-only load.
    const auto kernel = GetModuleHandleW(L"kernel32.dll");
    if (!kernel || !GetProcAddress(kernel, "SetDefaultDllDirectories")) {
        output << L"  Не поддерживается безопасная загрузка NVML\n";
        return;
    }
    std::uint64_t values[8]{};
    char name[96]{};
    const auto mask = aura_gpu_sample_v1(name, sizeof(name), values);
    if (!mask) {
        output << L"  Недоступно\n";
        return;
    }
    const wchar_t* labels[] = {L"Температура, °C", L"Загрузка, %", L"Частота GPU, МГц",
                               L"Частота памяти, МГц", L"Занято VRAM, МиБ", L"Всего VRAM, МиБ",
                               L"Мощность, мВт", L"Скорость вентилятора, %"};
    for (unsigned i = 0; i < 8; ++i) {
        output << L"  " << labels[i] << L": ";
        if (mask & (1u << i)) {
            output << (i == 4 || i == 5 ? values[i] / (1024 * 1024) : values[i]);
        } else {
            output << L"Недоступно";
        }
        output << L'\n';
    }
}

}  // namespace

void print_hardware(std::wostream& output) {
    const ComSession session;
    ComPtr<IWbemLocator> locator;
    if (session.ready)
        CoCreateInstance(CLSID_WbemLocator, nullptr, CLSCTX_INPROC_SERVER,
                         IID_IWbemLocator, reinterpret_cast<void**>(locator.receive()));
    const Wmi devices(locator.get(), L"ROOT\\CIMV2");
    print_names(output, devices, L"Процессор", L"SELECT Name FROM Win32_Processor", L"Name");
    print_names(output, devices, L"Системная плата", L"SELECT Product FROM Win32_BaseBoard", L"Product");
    print_names(output, devices, L"Видеокарты (инвентаризация)", L"SELECT Name FROM Win32_VideoController", L"Name");
    print_names(output, devices, L"Накопители", L"SELECT Model FROM Win32_DiskDrive", L"Model");

    const Wmi drivers(locator.get(), L"ROOT\\WMI");
    output << L"Температура зон ACPI (не температура ядра CPU):\n";
    if (!drivers.query(L"SELECT InstanceName,CurrentTemperature FROM MSAcpi_ThermalZoneTemperature",
        [&](IWbemClassObject& row) {
            const Property temp(row, L"CurrentTemperature");
            if (temp.value.vt != VT_I4 && temp.value.vt != VT_UI4) return false;
            const auto raw = temp.value.vt == VT_I4 ? static_cast<ULONG>(temp.value.lVal) : temp.value.ulVal;
            double celsius = 0;
            if (!acpi_temperature(raw, celsius)) return false;
            const auto name = text_property(row, L"InstanceName");
            output << L"  " << name << L": " << std::fixed << std::setprecision(1)
                   << celsius << L" °C\n";
            return true;
        })) output << L"  Недоступно\n";

    output << L"SMART (прогноз отказа, предоставленный драйвером):\n";
    if (!drivers.query(L"SELECT Active,InstanceName,PredictFailure FROM MSStorageDriver_FailurePredictStatus",
        [&](IWbemClassObject& row) {
            const Property active(row, L"Active");
            const Property failure(row, L"PredictFailure");
            if (active.value.vt != VT_BOOL || active.value.boolVal != VARIANT_TRUE ||
                failure.value.vt != VT_BOOL || (failure.value.boolVal != VARIANT_TRUE &&
                                                 failure.value.boolVal != VARIANT_FALSE))
                return false;
            const auto name = text_property(row, L"InstanceName");
            output << L"  " << name << L": " << (failure.value.boolVal == VARIANT_TRUE ?
                L"драйвер сообщает о риске отказа" : L"драйвер не сообщает о риске отказа") << L'\n';
            return true;
        })) output << L"  Недоступно\n";

    print_nvml(output);
    output << L"Температура ядер CPU, напряжение, обороты вентилятора в RPM и "
              L"телеметрия GPU AMD/Intel: не поддерживаются в этой сборке.\n";
}

}  // namespace aura
