#include "resources.h"
#include "sampler.h"

#include <windows.h>
#include <commctrl.h>

#include <algorithm>
#include <array>
#include <string>
#include <vector>

namespace {

constexpr wchar_t window_class[] = L"AuraMonitorLegacyWindow";
constexpr wchar_t graph_class[] = L"AuraMonitorLegacyGraph";
constexpr wchar_t app_title[] = L"AURA Monitor Legacy";
constexpr UINT_PTR dashboard_timer = 1;
constexpr UINT_PTR shutdown_timer = 2;
constexpr UINT sample_ready = WM_APP + 1;
constexpr int search_id = 100;
constexpr int terminate_id = 101;
constexpr int interval_id = 102;

struct App {
    HWND window = nullptr;
    HWND tabs = nullptr;
    HWND summary = nullptr;
    HWND readings = nullptr;
    HWND graph = nullptr;
    HWND interval_label = nullptr;
    HWND interval = nullptr;
    HWND search_label = nullptr;
    HWND search = nullptr;
    HWND list = nullptr;
    HWND end_process = nullptr;
    HWND process_status = nullptr;
    HWND process_path = nullptr;
    HWND devices = nullptr;
    aura::Sampler sampler;
    aura::Capacity system_disk;
    unsigned cpu_mhz = 0;
    bool closing = false;
    std::vector<aura::Process> processes;
    std::vector<size_t> visible_processes;
    int sort_column = 0;
    bool ascending = true;
    aura::CpuTimes last_cpu{};
    bool has_baseline = false;
    struct GraphReading { int cpu; int ram; };
    std::array<GraphReading, 90> history{};
    size_t graph_count = 0;
    size_t graph_next = 0;
};

HWND control(const App& app, const wchar_t* type, const wchar_t* text = L"",
             DWORD style = 0, int id = 0, DWORD extended_style = 0) {
    const auto instance = reinterpret_cast<HINSTANCE>(GetWindowLongPtrW(app.window, GWLP_HINSTANCE));
    HWND item = CreateWindowExW(extended_style, type, text, WS_CHILD | style,
                                0, 0, 0, 0, app.window,
                                reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)),
                                instance, nullptr);
    if (item) SendMessageW(item, WM_SETFONT, reinterpret_cast<WPARAM>(GetStockObject(DEFAULT_GUI_FONT)), TRUE);
    return item;
}

bool showing_processes(const App& app) {
    const int tab = TabCtrl_GetCurSel(app.tabs);
    return tab == 1 || tab == 2;
}

void layout(App& app) {
    RECT area{};
    GetClientRect(app.window, &area);
    MoveWindow(app.tabs, 8, 8, std::max<LONG>(0, area.right - 16), std::max<LONG>(0, area.bottom - 16), TRUE);
    GetClientRect(app.tabs, &area);
    TabCtrl_AdjustRect(app.tabs, FALSE, &area);
    OffsetRect(&area, 8, 8);

    const int left = area.left + 12;
    const int top = area.top + 10;
    const int width = std::max<LONG>(0, area.right - left - 12);
    const int height = std::max<LONG>(0, area.bottom - top - 10);
    MoveWindow(app.summary, left, top, width, 46, TRUE);
    MoveWindow(app.readings, left, top + 50, width, 80, TRUE);
    MoveWindow(app.graph, left, top + 132, width, std::max(0, height - 168), TRUE);
    MoveWindow(app.interval_label, left, top + height - 27, 150, 23, TRUE);
    MoveWindow(app.interval, left + 150, top + height - 30, 115, 150, TRUE);

    MoveWindow(app.search_label, left, top + 4, 50, 23, TRUE);
    MoveWindow(app.search, left + 50, top, std::max(0, width - 240), 25, TRUE);
    MoveWindow(app.end_process, left + width - 180, top, 180, 25, TRUE);
    MoveWindow(app.list, left, top + 34, width, std::max(0, height - 87), TRUE);
    MoveWindow(app.process_path, left, top + height - 49, width, 23, TRUE);
    MoveWindow(app.devices, left, top, width, height, TRUE);
    MoveWindow(app.process_status, left, top + height - 22, width, 22, TRUE);
    ListView_SetColumnWidth(app.list, 0, std::max(160, width - 350));
}

void show_tab(App& app) {
    const int tab = TabCtrl_GetCurSel(app.tabs);
    const bool processes = showing_processes(app);
    for (HWND item : {app.summary, app.readings, app.graph, app.interval_label, app.interval})
        ShowWindow(item, tab == 0 ? SW_SHOW : SW_HIDE);
    for (HWND item : {app.search_label, app.search, app.list, app.process_status, app.process_path})
        ShowWindow(item, processes ? SW_SHOW : SW_HIDE);
    ShowWindow(app.end_process, tab == 1 ? SW_SHOW : SW_HIDE);
    ShowWindow(app.devices, tab == 3 ? SW_SHOW : SW_HIDE);
    app.sampler.show_page(processes, tab == 3);
}

void refresh_dashboard(App& app) {
    aura::CpuTimes current{};
    const bool have_sample = aura::read_cpu(current);
    const int load = have_sample && app.has_baseline ? aura::cpu_percent(app.last_cpu, current) : -1;
    app.has_baseline = have_sample;
    if (have_sample) app.last_cpu = current;

    const auto memory = aura::read_memory();
    const int ram = aura::valid_capacity(memory) ?
        static_cast<int>(100.0 * (memory.total - memory.available) / memory.total) : -1;
    app.history[app.graph_next] = {load, ram};
    app.graph_next = (app.graph_next + 1) % app.history.size();
    app.graph_count = std::min(app.graph_count + 1, app.history.size());
    const std::wstring cpu = load >= 0 ? std::to_wstring(load) + L" %" : L"Недоступно";
    const std::wstring mhz = app.cpu_mhz ? std::to_wstring(app.cpu_mhz) + L" МГц" : L"Недоступно";
    const std::wstring readings = L"CPU: " + cpu + L"   |   Частота ОС: " + mhz +
        L"\r\nRAM: " + aura::capacity_text(memory) +
        L"\r\nВиртуальная память (commit): " + aura::capacity_text(aura::read_commit()) +
        L"\r\nСистемный диск: " + aura::capacity_text(app.system_disk);
    SetWindowTextW(app.readings, readings.c_str());
    InvalidateRect(app.graph, nullptr, FALSE);
}

std::wstring lower(std::wstring text) {
    if (!text.empty()) CharLowerBuffW(&text[0], static_cast<DWORD>(text.size()));
    return text;
}

const aura::Process* selected_process(const App& app) {
    const int row = ListView_GetNextItem(app.list, -1, LVNI_SELECTED);
    if (row < 0 || static_cast<size_t>(row) >= app.visible_processes.size()) return nullptr;
    return &app.processes[app.visible_processes[row]];
}

void update_process_button(const App& app) {
    const auto* process = selected_process(app);
    EnableWindow(app.end_process, process && process->identity.valid() &&
                                  process->identity.pid != GetCurrentProcessId());
    const auto* path = process && !process->image_path.empty() ?
        process->image_path.c_str() : L"Путь к EXE недоступен";
    SetWindowTextW(app.process_path, path);
}

void rebuild_process_list(App& app, const aura::ProcessIdentity& selected) {
    wchar_t search[129]{};
    GetWindowTextW(app.search, search, 129);
    const auto filter = lower(search);
    app.visible_processes.clear();
    std::vector<std::wstring> names;
    names.reserve(app.processes.size());
    for (size_t i = 0; i < app.processes.size(); ++i) {
        const auto& process = app.processes[i];
        names.push_back(lower(process.name));
        if (filter.empty() || names.back().find(filter) != std::wstring::npos ||
            std::to_wstring(process.identity.pid).find(filter) != std::wstring::npos)
            app.visible_processes.push_back(i);
    }

    auto sort_key = [](const aura::Process& process, int column) -> std::uint64_t {
        switch (column) {
        case 1: return process.identity.pid;
        case 2: return process.cpu_ticks;
        case 3: return process.working_set;
        default: return process.threads;
        }
    };
    std::sort(app.visible_processes.begin(), app.visible_processes.end(), [&](size_t a, size_t b) {
        if (!app.ascending) std::swap(a, b);
        const auto& first = app.processes[a];
        const auto& second = app.processes[b];
        if (app.sort_column == 0) {
            if (names[a] != names[b]) return names[a] < names[b];
        } else {
            const auto one = sort_key(first, app.sort_column);
            const auto two = sort_key(second, app.sort_column);
            if (one != two) return one < two;
        }
        return first.identity.pid < second.identity.pid;
    });

    SendMessageW(app.list, WM_SETREDRAW, FALSE, 0);
    ListView_SetItemState(app.list, -1, 0, LVIS_SELECTED | LVIS_FOCUSED);
    ListView_SetItemCountEx(app.list, static_cast<int>(app.visible_processes.size()), LVSICF_NOSCROLL);
    for (size_t i = 0; i < app.visible_processes.size(); ++i) {
        if (selected.matches(app.processes[app.visible_processes[i]].identity)) {
            ListView_SetItemState(app.list, static_cast<int>(i), LVIS_SELECTED | LVIS_FOCUSED,
                                  LVIS_SELECTED | LVIS_FOCUSED);
            break;
        }
    }
    SendMessageW(app.list, WM_SETREDRAW, TRUE, 0);
    InvalidateRect(app.list, nullptr, FALSE);
    update_process_button(app);
    const auto status = L"Процессов: " + std::to_wstring(app.processes.size()) + L"  |  Найдено: " +
                        std::to_wstring(app.visible_processes.size());
    SetWindowTextW(app.process_status, status.c_str());
}

void accept_sample(App& app) {
    aura::SlowSample sample;
    if (!app.sampler.take(sample) || app.closing) return;
    app.system_disk = sample.disk;
    app.cpu_mhz = sample.cpu_mhz;
    if (!sample.devices.empty() && TabCtrl_GetCurSel(app.tabs) == 3)
        SetWindowTextW(app.devices, sample.devices.c_str());
    if (!sample.has_processes || !showing_processes(app)) return;

    const auto* old = selected_process(app);
    const auto selected = old ? old->identity : aura::ProcessIdentity{};
    app.processes.swap(sample.processes);
    rebuild_process_list(app, selected);
    if (!sample.processes_ok)
        SetWindowTextW(app.process_status, L"Список процессов недоступен.");
}

void show_process_cell(const App& app, LVITEMW& item) {
    if (!(item.mask & LVIF_TEXT) || !item.pszText || item.cchTextMax <= 0 ||
        item.iItem < 0 || static_cast<size_t>(item.iItem) >= app.visible_processes.size())
        return;

    const auto& process = app.processes[app.visible_processes[item.iItem]];
    std::wstring text = L"—";
    switch (item.iSubItem) {
    case 0: text = process.name; break;
    case 1: text = std::to_wstring(process.identity.pid); break;
    case 2:
        if (process.identity.valid()) text = std::to_wstring(process.cpu_ticks / 10000000);
        break;
    case 3:
        if (process.has_memory) text = std::to_wstring(process.working_set / (1024 * 1024));
        break;
    case 4: text = std::to_wstring(process.threads); break;
    }
    lstrcpynW(item.pszText, text.c_str(), item.cchTextMax);
}

void confirm_termination(App& app) {
    const auto* process = selected_process(app);
    if (!process || !process->identity.valid() || process->identity.pid == GetCurrentProcessId()) return;

    const auto identity = process->identity;
    const auto prompt = L"Завершить «" + process->name + L"» (PID " +
                        std::to_wstring(identity.pid) + L")?\nНесохранённые данные могут быть потеряны.";
    if (MessageBoxW(app.window, prompt.c_str(), app_title, MB_YESNO | MB_DEFBUTTON2 | MB_ICONWARNING) != IDYES)
        return;

    const auto result = aura::terminate_process(identity);
    const wchar_t* message = L"Процесс завершился или его нельзя подтвердить.";
    if (result == aura::Termination::sent) message = L"Запрос на завершение отправлен.";
    if (result == aura::Termination::denied) message = L"Windows не разрешила завершить процесс.";
    MessageBoxW(app.window, message, app_title, MB_OK | MB_ICONINFORMATION);
}

bool create_controls(App& app) {
    app.tabs = control(app, WC_TABCONTROLW, L"", WS_VISIBLE | WS_TABSTOP | WS_CLIPSIBLINGS);
    app.summary = control(app, L"STATIC", aura::system_summary().c_str(), SS_NOPREFIX);
    app.readings = control(app, L"STATIC", L"", SS_NOPREFIX);
    app.graph = control(app, graph_class, L"", WS_BORDER);
    if (app.graph) SetWindowLongPtrW(app.graph, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(&app));
    app.interval_label = control(app, L"STATIC", L"Обновление панели:");
    app.interval = control(app, L"COMBOBOX", L"", CBS_DROPDOWNLIST | WS_TABSTOP, interval_id);
    app.search_label = control(app, L"STATIC", L"Поиск:");
    app.search = control(app, L"EDIT", L"", ES_AUTOHSCROLL | WS_TABSTOP, search_id, WS_EX_CLIENTEDGE);
    app.end_process = control(app, L"BUTTON", L"Завершить процесс…", WS_TABSTOP, terminate_id);
    app.list = control(app, WC_LISTVIEWW, L"", LVS_REPORT | LVS_OWNERDATA | LVS_SINGLESEL |
                       LVS_SHOWSELALWAYS | WS_TABSTOP, 0, WS_EX_CLIENTEDGE);
    app.process_status = control(app, L"STATIC", L"Ожидание снимка процессов");
    app.process_path = control(app, L"STATIC", L"", SS_NOPREFIX | SS_PATHELLIPSIS);
    app.devices = control(app, L"EDIT", L"Ожидание показаний дисков и сети", WS_VSCROLL |
                          ES_MULTILINE | ES_READONLY | WS_TABSTOP, 0, WS_EX_CLIENTEDGE);

    if (!app.tabs || !app.summary || !app.readings || !app.graph || !app.interval_label ||
        !app.interval || !app.search_label || !app.search || !app.list || !app.end_process ||
        !app.process_status || !app.process_path || !app.devices)
        return false;
    SetWindowPos(app.tabs, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);

    const wchar_t* titles[] = {L"Панель", L"Процессы", L"Журнал приложений", L"Диски и сеть"};
    for (int i = 0; i < 4; ++i) {
        TCITEMW tab{};
        tab.mask = TCIF_TEXT;
        tab.pszText = const_cast<wchar_t*>(titles[i]);
        if (TabCtrl_InsertItem(app.tabs, i, &tab) == -1) return false;
    }

    SendMessageW(app.search, EM_SETLIMITTEXT, 128, 0);
    for (const wchar_t* label : {L"1 секунда", L"2 секунды", L"5 секунд"})
        SendMessageW(app.interval, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(label));
    SendMessageW(app.interval, CB_SETCURSEL, 0, 0);
    ListView_SetExtendedListViewStyle(app.list, LVS_EX_FULLROWSELECT | LVS_EX_DOUBLEBUFFER);

    const wchar_t* headers[] = {L"Процесс", L"PID", L"Время CPU, с", L"Память, МиБ", L"Потоки"};
    for (int i = 0; i < 5; ++i) {
        LVCOLUMNW column{};
        column.mask = LVCF_TEXT | LVCF_WIDTH;
        column.pszText = const_cast<wchar_t*>(headers[i]);
        column.cx = i == 0 ? 240 : (i == 2 || i == 3 ? 100 : 65);
        if (ListView_InsertColumn(app.list, i, &column) == -1) return false;
    }
    show_tab(app);
    update_process_button(app);
    refresh_dashboard(app);
    return app.sampler.start(app.window, sample_ready);
}

LRESULT CALLBACK graph_procedure(HWND graph, UINT message, WPARAM wparam, LPARAM lparam) {
    if (message != WM_PAINT) return DefWindowProcW(graph, message, wparam, lparam);
    PAINTSTRUCT paint{};
    HDC dc = BeginPaint(graph, &paint);
    RECT client{};
    GetClientRect(graph, &client);
    FillRect(dc, &client, GetSysColorBrush(COLOR_WINDOW));
    SelectObject(dc, GetStockObject(DEFAULT_GUI_FONT));
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, GetSysColor(COLOR_WINDOWTEXT));
    RECT title = client;
    title.left += 8;
    title.top += 5;
    DrawTextW(dc, L"История, 0–100 %   |   CPU — сплошная линия, RAM — пунктир", -1, &title, DT_SINGLELINE | DT_NOPREFIX);
    const auto* app = reinterpret_cast<const App*>(GetWindowLongPtrW(graph, GWLP_USERDATA));
    const int bottom = client.bottom - 8;
    const int height = std::max(0, bottom - 25);
    const int width = std::max<LONG>(0, client.right - 16);
    if (app && app->graph_count && height && width) {
        for (const bool cpu : {true, false}) {
            HPEN pen = CreatePen(cpu ? PS_SOLID : PS_DOT, 1,
                                 GetSysColor(cpu ? COLOR_HIGHLIGHT : COLOR_WINDOWTEXT));
            if (!pen) continue;
            const HGDIOBJ previous = SelectObject(dc, pen);
            const size_t size = app->history.size();
            const size_t start = (app->graph_next + size - app->graph_count) % size;
            bool connected = false;
            for (size_t i = 0; i < app->graph_count; ++i) {
                const auto& sample = app->history[(start + i) % size];
                const int value = cpu ? sample.cpu : sample.ram;
                if (value < 0) {
                    connected = false;
                    continue;
                }
                const int x = 8 + width * static_cast<int>(size - app->graph_count + i) / static_cast<int>(size - 1);
                const int y = bottom - height * value / 100;
                if (connected) LineTo(dc, x, y);
                else MoveToEx(dc, x, y, nullptr);
                connected = true;
            }
            SelectObject(dc, previous);
            DeleteObject(pen);
        }
    }
    EndPaint(graph, &paint);
    return 0;
}

LRESULT CALLBACK window_procedure(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
    if (message == WM_NCCREATE) {
        auto* create = reinterpret_cast<CREATESTRUCTW*>(lparam);
        auto* app = static_cast<App*>(create->lpCreateParams);
        app->window = window;
        SetWindowLongPtrW(window, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(app));
    }
    auto* app = reinterpret_cast<App*>(GetWindowLongPtrW(window, GWLP_USERDATA));
    switch (message) {
    case WM_CREATE:
        if (!SetTimer(window, dashboard_timer, 1000, nullptr) || !create_controls(*app))
            return -1;
        break;
    case WM_SIZE:
        if (app && app->tabs && app->list) layout(*app);
        return 0;
    case WM_GETMINMAXINFO: {
        auto* limits = reinterpret_cast<MINMAXINFO*>(lparam);
        limits->ptMinTrackSize = {620, 400};
        return 0;
    }
    case WM_TIMER:
        if (app->closing) {
            if (app->sampler.finished()) DestroyWindow(window);
        } else if (wparam == dashboard_timer) {
            accept_sample(*app);
            refresh_dashboard(*app);
        }
        return 0;
    case sample_ready:
        accept_sample(*app);
        return 0;
    case WM_CLOSE:
        if (!app->closing) {
            app->closing = true;
            app->sampler.stop();
            if (SetTimer(window, shutdown_timer, 150, nullptr))
                KillTimer(window, dashboard_timer);
            SetWindowTextW(window, L"AURA Monitor Legacy — завершение опроса…");
        }
        if (app->sampler.finished()) DestroyWindow(window);
        return 0;
    case WM_COMMAND:
        if (app->closing) return 0;
        if (LOWORD(wparam) == terminate_id && HIWORD(wparam) == BN_CLICKED &&
            TabCtrl_GetCurSel(app->tabs) == 1)
            confirm_termination(*app);
        if (LOWORD(wparam) == search_id && HIWORD(wparam) == EN_CHANGE && app->list) {
            const auto* row = selected_process(*app);
            rebuild_process_list(*app, row ? row->identity : aura::ProcessIdentity{});
        }
        if (LOWORD(wparam) == interval_id && HIWORD(wparam) == CBN_SELCHANGE) {
            const auto index = SendMessageW(app->interval, CB_GETCURSEL, 0, 0);
            constexpr UINT intervals[] = {1000, 2000, 5000};
            if (index >= 0 && index < 3) SetTimer(window, dashboard_timer, intervals[index], nullptr);
        }
        return 0;
    case WM_NOTIFY: {
        if (app->closing) return 0;
        const auto* notification = reinterpret_cast<const NMHDR*>(lparam);
        if (notification->hwndFrom == app->tabs && notification->code == TCN_SELCHANGE) {
            show_tab(*app);
            if (showing_processes(*app)) {
                app->sort_column = TabCtrl_GetCurSel(app->tabs) == 2 ? 2 : 0;
                app->ascending = app->sort_column == 0;
                rebuild_process_list(*app, {});
            }
        }
        if (notification->hwndFrom == app->list) {
            if (notification->code == LVN_GETDISPINFOW)
                show_process_cell(*app, reinterpret_cast<NMLVDISPINFOW*>(lparam)->item);
            if (notification->code == LVN_COLUMNCLICK) {
                const auto* row = selected_process(*app);
                const int column = reinterpret_cast<NMLISTVIEW*>(lparam)->iSubItem;
                app->ascending = column != app->sort_column || !app->ascending;
                app->sort_column = column;
                rebuild_process_list(*app, row ? row->identity : aura::ProcessIdentity{});
            }
            if (notification->code == LVN_ITEMCHANGED || notification->code == LVN_ODSTATECHANGED)
                update_process_button(*app);
        }
        return 0;
    }
    case WM_DESTROY:
        KillTimer(window, dashboard_timer);
        app->sampler.stop();
        KillTimer(window, shutdown_timer);
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

}  // namespace

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int show) {
    // Available on the XP SP3 baseline. Omit the current directory from later DLL searches.
    if (!SetDllDirectoryW(L"")) return 1;
    INITCOMMONCONTROLSEX controls{sizeof(controls), ICC_TAB_CLASSES | ICC_LISTVIEW_CLASSES};
    if (!InitCommonControlsEx(&controls)) return 1;

    WNDCLASSW type{};
    type.hInstance = instance;
    type.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    type.hbrBackground = GetSysColorBrush(COLOR_BTNFACE);
    type.lpszClassName = graph_class;
    type.lpfnWndProc = graph_procedure;
    if (!RegisterClassW(&type)) return 1;
    type.lpszClassName = window_class;
    type.lpfnWndProc = window_procedure;
    if (!RegisterClassW(&type)) return 1;

    App app;
    HWND window = CreateWindowExW(WS_EX_CONTROLPARENT, window_class, app_title, WS_OVERLAPPEDWINDOW |
                                  WS_CLIPCHILDREN, CW_USEDEFAULT, CW_USEDEFAULT, 760, 510,
                                  nullptr, nullptr, instance, &app);
    if (!window) return 1;
    ShowWindow(window, show);
    MSG message{};
    BOOL result;
    while ((result = GetMessageW(&message, nullptr, 0, 0)) > 0) {
        if (!IsDialogMessageW(window, &message)) {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }
    return result == 0 ? static_cast<int>(message.wParam) : 1;
}
