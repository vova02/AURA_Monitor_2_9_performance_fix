"""Load the optional AURA C++ telemetry library from the application directory."""

import ctypes
from pathlib import Path
import sys


class NativeGpu:
    def __init__(self):
        self.sample = None
        filename = {"win32": "aura_native.dll", "linux": "libaura_native.so"}.get(sys.platform)
        if not filename:
            return

        app_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        try:
            # Search only the library directory and System32 for DLL dependencies.
            options = {"winmode": 0x900} if sys.platform == "win32" else {}
            library = ctypes.CDLL(str(app_dir / filename), **options)
            sample = library.aura_gpu_sample_v1
        except (OSError, AttributeError):
            return
        sample.argtypes = (
            ctypes.POINTER(ctypes.c_char), ctypes.c_uint,
            ctypes.POINTER(ctypes.c_uint64),
        )
        sample.restype = ctypes.c_uint
        self.sample = sample

    def read(self):
        if self.sample is None:
            return {}

        name = ctypes.create_string_buffer(96)
        values = (ctypes.c_uint64 * 8)()
        mask = self.sample(name, len(name), values)
        if not mask:
            return {}

        metrics = {"source": "NVIDIA NVML (C++)"}
        if name.value:
            metrics["name"] = name.value.decode("utf-8", errors="replace")
        for index, key in enumerate(("temp", "load", "clock", "memclock")):
            if mask & (1 << index):
                metrics[key] = str(values[index])
        if mask & 0x30 == 0x30:
            metrics["vram"] = f"{values[4] // 2**20} / {values[5] // 2**20} МиБ"
        if mask & 0x40:
            metrics["power"] = f"{values[6] / 1000:g} Вт"
        if mask & 0x80:
            metrics["fan"] = f"{values[7]} %"
        return metrics
