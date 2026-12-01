"""Reject unexpected PE imports or headers before testing on XP and Windows 7."""

import argparse
from pathlib import Path
import re
import subprocess


# Reviewed imports from MinGW-w64 GCC 12 (Win32 thread model, MSVCRT).
# Changing a toolchain or an API requires reviewing its legacy DLL exports.
COMMON = {
    "iphlpapi.dll": "GetIfTable",
    "powrprof.dll": "CallNtPowerInformation",
    "psapi.dll": "GetModuleFileNameExW GetPerformanceInfo GetProcessMemoryInfo",
    "kernel32.dll": """
        CloseHandle CreateEventW CreateSemaphoreW CreateToolhelp32Snapshot DeleteCriticalSection
        EnterCriticalSection FreeLibrary GetCurrentProcessId GetCurrentThreadId
        GetDiskFreeSpaceExW GetDriveTypeW GetLastError GetLogicalDrives GetModuleFileNameW GetModuleHandleA GetModuleHandleW
        GetNativeSystemInfo GetProcAddress GetProcessTimes GetStartupInfoW GetSystemInfo
        GetSystemTimeAsFileTime GetSystemTimes GetTickCount GetVersionExW GetWindowsDirectoryW
        GlobalMemoryStatusEx InitializeCriticalSection IsDBCSLeadByteEx LeaveCriticalSection
        LoadLibraryA LoadLibraryW MultiByteToWideChar OpenProcess Process32FirstW Process32NextW
        ReleaseSemaphore SetDllDirectoryW SetEvent SetLastError SetUnhandledExceptionFilter Sleep
        TerminateProcess TlsAlloc TlsFree TlsGetValue TlsSetValue VirtualProtect VirtualQuery
        WaitForSingleObject WideCharToMultiByte
    """,
    "msvcrt.dll": """
        __mb_cur_max __p__commode __p__fmode __p__wcmdln __set_app_type __setusermatherr
        __wgetmainargs __winitenv _amsg_exit _cexit _errno _initterm _iob _onexit _read _close
        fwprintf abort atoi calloc exit fprintf fputc fputs fputwc free fwrite localeconv
        malloc memchr memcmp memcpy memmove memset realloc setlocale signal strchr strcmp
        strerror strlen strncmp vfprintf wcslen
    """,
}

GUI = {
    "comctl32.dll": "InitCommonControlsEx",
    "gdi32.dll": """
        CreatePen DeleteObject GetStockObject LineTo MoveToEx SelectObject SetBkMode SetTextColor
    """,
    "kernel32.dll": "WaitForMultipleObjects lstrcpynW",
    "msvcrt.dll": "_beginthreadex",
    "user32.dll": """
        BeginPaint CharLowerBuffW CreateWindowExW DefWindowProcW DestroyWindow DispatchMessageW
        DrawTextW EnableWindow EndPaint FillRect GetClientRect GetMessageW GetSysColor
        GetSysColorBrush GetWindowLongW GetWindowTextW InvalidateRect IsDialogMessageW KillTimer
        LoadCursorW MessageBoxW MoveWindow OffsetRect PostMessageW PostQuitMessage RegisterClassW
        SendMessageW SetTimer SetWindowLongW SetWindowPos SetWindowTextW ShowWindow TranslateMessage
    """,
}

CONSOLE = {
    "kernel32.dll": """
        FormatMessageA GetConsoleMode GetStdHandle LoadLibraryExW LocalFree
        SetConsoleCtrlHandler WriteConsoleW WriteFile
    """,
    "msvcrt.dll": "iswctype strcoll strftime strxfrm towlower towupper wcscmp wcscoll wcsftime wcsxfrm",
    "ole32.dll": "CoCreateInstance CoInitializeEx CoInitializeSecurity CoSetProxyBlanket CoUninitialize",
    "oleaut32.dll": "SysAllocString SysFreeString SysStringLen VariantClear VariantInit",
}

AMD64 = {
    "kernel32.dll": "RaiseException RtlCaptureContext RtlLookupFunctionEntry RtlUnwindEx RtlVirtualUnwind __C_specific_handler",
    "msvcrt.dll": "___lc_codepage_func ___mb_cur_max_func __iob_func _commode _fmode _wcmdln",
}


def allowed_imports(console, amd64):
    result = {}
    groups = [COMMON, CONSOLE if console else GUI]
    if amd64:
        groups.append(AMD64)
        if not console:
            groups.append({"user32.dll": "GetWindowLongPtrW SetWindowLongPtrW"})
    for group in groups:
        for dll, symbols in group.items():
            result.setdefault(dll, set()).update(symbols.split())
    return result


def find_imports(report):
    dll = None
    found = {}
    for line in report.splitlines():
        if line.strip().startswith("DLL Name:"):
            dll = line.strip().split(": ", 1)[1].lower()
            found.setdefault(dll, set())
        elif not line.strip():
            dll = None
        elif dll and re.match(r"^\s*[0-9a-f]{1,16}\s", line):
            symbol = re.fullmatch(
                r"\s*[0-9a-f]{1,16}\s+(?:<none>\s+)?[0-9a-f]+\s+([A-Za-z_]\w*)\s*", line
            )
            if not symbol:
                raise ValueError(f"Unrecognized or ordinal import in {dll}: {line.strip()}")
            found[dll].add(symbol[1])
    return found


def audit(executable, objdump, console, amd64):
    report = subprocess.check_output([objdump, "-p", "--", str(executable)], text=True)
    minor, architecture, flags = ("2", "amd64", "00000160") if amd64 else ("1", "x86", "00000140")
    for field, expected in {
        "MajorOSystemVersion": "5", "MinorOSystemVersion": minor,
        "MajorSubsystemVersion": "5", "MinorSubsystemVersion": minor,
        "Subsystem": "00000003" if console else "00000002", "DllCharacteristics": flags,
    }.items():
        if not re.search(rf"^{field}\s+{expected}(?:\s|$)", report, re.MULTILINE):
            raise ValueError(f"Unexpected {field}. Expected {expected}.")
    expected_format = "pei-x86-64" if amd64 else "pei-i386"
    if f"file format {expected_format}" not in report:
        raise ValueError(f"Expected {expected_format}")
    if not re.search(r"^Entry d 0+ 0+ Delay Import Directory", report, re.MULTILINE):
        raise ValueError("Expected an empty delay-import table")

    found = find_imports(report)
    allowed = allowed_imports(console, amd64)
    if found.keys() != allowed.keys():
        raise ValueError(f"Unexpected DLL set: {sorted(found)}")
    for dll, symbols in found.items():
        extra = symbols - allowed[dll]
        if not symbols or extra:
            raise ValueError(f"Unexpected imports from {dll}: {sorted(extra)}")

    template = Path(__file__).with_name("application.manifest.in").read_bytes()
    manifest = template.replace(b"@AURA_WIN_ARCH@", architecture.encode("ascii"))
    if manifest not in executable.read_bytes():
        raise ValueError("Expected the architecture-specific manifest with asInvoker privileges")
    print(f"{expected_format}, NT 5.{minor}, DEP/ASLR flags, manifest and "
          f"{sum(map(len, found.values()))} imports verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--objdump", default="objdump")
    parser.add_argument("--console", action="store_true")
    parser.add_argument("--x64", action="store_true")
    args = parser.parse_args()
    try:
        audit(args.executable, args.objdump, args.console, args.x64)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"PE audit failed: {error}\n")
