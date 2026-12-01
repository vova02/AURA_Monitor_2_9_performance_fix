"""Reject unexpected PE imports or headers before testing on XP and Windows 7."""

import argparse
from pathlib import Path
import re
import subprocess


# Reviewed imports from the 32-bit MSVCRT build with GCC 12 (Win32 thread model).
# Add a symbol only after checking its availability on the XP SP3 baseline.
IMPORTS = {
    "comctl32.dll": "InitCommonControlsEx",
    "gdi32.dll": """
        CreatePen DeleteObject GetStockObject LineTo MoveToEx SelectObject SetBkMode SetTextColor
    """,
    "kernel32.dll": """
        CloseHandle CreateSemaphoreW CreateToolhelp32Snapshot DeleteCriticalSection
        EnterCriticalSection FreeLibrary GetCurrentProcessId GetCurrentThreadId
        GetDiskFreeSpaceExW GetDriveTypeW GetLastError GetModuleHandleA GetModuleHandleW
        GetNativeSystemInfo GetProcAddress GetProcessTimes GetStartupInfoW GetSystemTimeAsFileTime
        GetSystemTimes GetVersionExW GetWindowsDirectoryW GlobalMemoryStatusEx
        InitializeCriticalSection IsDBCSLeadByteEx LeaveCriticalSection LoadLibraryA LoadLibraryW
        MultiByteToWideChar OpenProcess Process32FirstW Process32NextW ReleaseSemaphore
        SetDllDirectoryW SetLastError SetUnhandledExceptionFilter Sleep TerminateProcess
        TlsAlloc TlsFree TlsGetValue TlsSetValue VirtualProtect VirtualQuery WaitForSingleObject
        WideCharToMultiByte lstrcpynW
    """,
    "msvcrt.dll": """
        __mb_cur_max __p__commode __p__fmode __p__wcmdln __set_app_type __setusermatherr
        __wgetmainargs __winitenv _amsg_exit _cexit _errno _initterm _iob _onexit _read _close
        fwprintf abort atoi calloc exit fprintf fputc fputs fputwc free fwrite localeconv
        malloc memchr memcmp memcpy memmove memset realloc setlocale signal strchr strcmp
        strerror strlen strncmp vfprintf wcslen
    """,
    "psapi.dll": "GetProcessMemoryInfo",
    "user32.dll": """
        BeginPaint CharLowerBuffW CreateWindowExW DefWindowProcW DispatchMessageW DrawTextW
        EnableWindow EndPaint FillRect GetClientRect GetMessageW GetSysColor GetSysColorBrush
        GetWindowLongW GetWindowTextW InvalidateRect IsDialogMessageW KillTimer LoadCursorW
        MessageBoxW MoveWindow OffsetRect PostQuitMessage RegisterClassW SendMessageW SetTimer
        SetWindowLongW SetWindowPos SetWindowTextW ShowWindow TranslateMessage
    """,
}


def find_imports(report):
    dll = None
    found = {}
    for line in report.splitlines():
        if line.strip().startswith("DLL Name:"):
            dll = line.strip().split(": ", 1)[1].lower()
            found.setdefault(dll, set())
        elif not line.strip():
            dll = None
        elif dll and re.match(r"^\s*[0-9a-f]{1,8}\s", line):
            symbol = re.fullmatch(
                r"\s*[0-9a-f]{1,8}\s+(?:<none>\s+)?[0-9a-f]+\s+([A-Za-z_]\w*)\s*", line
            )
            if not symbol:
                raise ValueError(f"Unrecognized or ordinal import in {dll}: {line.strip()}")
            found[dll].add(symbol[1])
    return found


def audit(executable, objdump):
    report = subprocess.check_output([objdump, "-p", "--", str(executable)], text=True)
    for field, expected in {
        "MajorOSystemVersion": "5", "MinorOSystemVersion": "1",
        "MajorSubsystemVersion": "5", "MinorSubsystemVersion": "1",
        "Subsystem": "00000002", "DllCharacteristics": "00000140",
    }.items():
        if not re.search(rf"^{field}\s+{expected}(?:\s|$)", report, re.MULTILINE):
            raise ValueError(f"Unexpected {field}. Expected {expected}.")
    if "file format pei-i386" not in report:
        raise ValueError("Expected a 32-bit x86 PE file")
    if not re.search(r"^Entry d 00000000 00000000 Delay Import Directory", report, re.MULTILINE):
        raise ValueError("Expected an empty delay-import table")

    found = find_imports(report)
    if found.keys() != IMPORTS.keys():
        raise ValueError(f"Unexpected DLL set: {sorted(found)}")
    for dll, symbols in found.items():
        extra = symbols - set(IMPORTS[dll].split())
        if not symbols or extra:
            raise ValueError(f"Unexpected imports from {dll}: {sorted(extra)}")

    manifest = Path(__file__).with_name("application.manifest").read_bytes()
    if manifest not in executable.read_bytes():
        raise ValueError("Expected the application manifest with asInvoker privileges")
    print(f"PE32, NT 5.1, DEP/ASLR flags, manifest and {sum(map(len, found.values()))} imports verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--objdump", default="objdump")
    args = parser.parse_args()
    try:
        audit(args.executable, args.objdump)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"PE audit failed: {error}\n")
