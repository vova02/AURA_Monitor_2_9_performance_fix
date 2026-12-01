"""Run AURA's hardware queries using known system executable locations."""

import os
from pathlib import Path
import subprocess
import sys
from functools import lru_cache


@lru_cache(maxsize=1)
def windows_system_directory():
    import ctypes

    kernel = ctypes.WinDLL("kernel32", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    get_directory = kernel.GetSystemDirectoryW
    get_directory.argtypes = (ctypes.POINTER(ctypes.c_wchar), ctypes.c_uint)
    get_directory.restype = ctypes.c_uint
    buffer = ctypes.create_unicode_buffer(32768)
    length = get_directory(buffer, len(buffer))
    if not 0 < length < len(buffer):
        raise ctypes.WinError()
    return Path(buffer.value)


@lru_cache(maxsize=2)
def windows_special_folder(folder_id):
    import ctypes

    shell = ctypes.WinDLL("shell32", winmode=0x800)
    get_folder = shell.SHGetFolderPathW
    get_folder.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                           ctypes.c_uint, ctypes.POINTER(ctypes.c_wchar))
    get_folder.restype = ctypes.c_long
    buffer = ctypes.create_unicode_buffer(260)
    if get_folder(None, folder_id, None, 0, buffer) != 0:
        return None
    return Path(buffer.value)


def query_executable(name):
    if sys.platform == "win32":
        system = windows_system_directory()
        if name == "powershell":
            candidates = [system / "WindowsPowerShell" / "v1.0" / "powershell.exe"]
        elif name == "nvidia-smi":
            candidates = [system / "nvidia-smi.exe"]
            program_files = windows_special_folder(0x26)  # CSIDL_PROGRAM_FILES
            if program_files is not None:
                candidates.append(program_files / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe")
        else:
            return None
    elif name == "nvidia-smi":
        candidates = [Path("/usr/bin/nvidia-smi"), Path("/usr/lib/wsl/lib/nvidia-smi"),
                      Path("/usr/local/nvidia/bin/nvidia-smi")]
    elif name == "lspci":
        candidates = [Path("/usr/bin/lspci"), Path("/usr/sbin/lspci")]
    elif name == "system_profiler":
        candidates = [Path("/usr/sbin/system_profiler")]
    else:
        return None
    return next((path for path in candidates if path.is_file()), None)


def run_cmd(args, timeout=5):
    try:
        executable = query_executable(args[0])
        if executable is None:
            return ""
        env = os.environ.copy()
        for key in ("LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT",
                    "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH"):
            env.pop(key, None)
        cwd = "/"
        if sys.platform == "win32":
            system = windows_system_directory()
            cwd = str(system)
            env["PATH"] = os.pathsep.join((str(system), str(system.parent)))
            env["PSModulePath"] = str(system / "WindowsPowerShell" / "v1.0" / "Modules")
        else:
            env["PATH"] = "/usr/bin:/usr/sbin:/bin:/sbin"
        result = subprocess.run(
            [str(executable), *args[1:]], cwd=cwd, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
