
import os
import sys
import csv
import json
import time
import platform
import subprocess
from pathlib import Path
from threading import Event
from datetime import datetime

import psutil
from lhm_sensors import display_text, read_lhm_sensors
from native_telemetry import NativeGpu
from system_commands import run_cmd, windows_special_folder
from PySide6.QtCore import QTimer, Qt, QRectF, QThread, Signal, QAbstractTableModel, QModelIndex, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QLabel, QFrame, QGridLayout, QProgressBar, QListWidget,
    QListWidgetItem, QStackedWidget, QPushButton, QTableWidget,
    QTableWidgetItem, QTableView, QHeaderView, QCheckBox, QMessageBox,
    QComboBox, QAbstractItemView, QScrollArea, QGraphicsOpacityEffect, QLineEdit
)

APP_NAME = "AURA Monitor"
ACCENT = "#ff3048"
BG = "#101010"
PANEL = "#181818"
MUTED = "#a6a6a6"
WHITE = "#f2f2f2"


# -------------------- Системные функции --------------------

def powershell(script, timeout=8):
    if not sys.platform.startswith("win"):
        return ""
    return run_cmd([
        "powershell", "-NoProfile", "-NonInteractive",
        "-Command",
        "$env:PSModulePath = [IO.Path]::Combine($PSHOME, 'Modules'); "
        "[Console]::OutputEncoding = [Text.UTF8Encoding]::new(); " + script
    ], timeout)


def os_info():
    if sys.platform.startswith("win"):
        # ASCII-only response avoids the Windows PowerShell 5.1 OEM/UTF-8 mismatch.
        raw = powershell(
            "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
            "$o=Get-CimInstance Win32_OperatingSystem; "
            "[pscustomobject]@{Caption=$o.Caption;Architecture=$o.OSArchitecture} "
            "| ConvertTo-Json -Compress"
        )
        try:
            obj = json.loads(raw)
            caption = obj.get("Caption", "Windows")
            architecture = obj.get("Architecture", "64-bit")
            return f"{caption} ({architecture})"
        except (ValueError, AttributeError, TypeError):
            version = sys.getwindowsversion()
            return f"Windows {version.major}.{version.minor} (64-bit)"
    if sys.platform.startswith("linux"):
        try:
            with open("/etc/os-release", encoding="utf-8") as file:
                for line in file:
                    if line.startswith("PRETTY_NAME="):
                        return line.split("=", 1)[1].strip().strip('"')
        except OSError:
            pass
    if sys.platform == "darwin":
        return "macOS " + (platform.mac_ver()[0] or "неизвестная версия")
    return f"{platform.system()} {platform.release()}"


def nvapi_board_serial():
    """Read-only NVAPI InfoROM board number. Returns (serial, diagnostic)."""
    if sys.platform != "win32":
        return "", "Только Windows"
    try:
        import ctypes as ct
        dll = ct.CDLL("nvapi64.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
        query = dll.nvapi_QueryInterface
        query.argtypes = [ct.c_uint32]
        query.restype = ct.c_void_p
        def fn(ident, *args):
            address = query(ident)
            if not address:
                raise RuntimeError("Функция NVAPI недоступна")
            return ct.CFUNCTYPE(ct.c_int32, *args)(address)
        class BoardInfo(ct.Structure):
            _fields_ = [("version", ct.c_uint32), ("board_num", ct.c_uint8 * 16)]
        init = fn(0x0150E828)
        unload = fn(0xD22BDD7E)
        enum = fn(0xE5AC921F, ct.POINTER(ct.c_void_p), ct.POINTER(ct.c_uint32))
        get_board = fn(0x22D54523, ct.c_void_p, ct.POINTER(BoardInfo))
        code = init()
        if code != 0:
            return "", f"NVAPI: ошибка инициализации {code}"
        try:
            handles = (ct.c_void_p * 64)()
            count = ct.c_uint32()
            code = enum(handles, ct.byref(count))
            if code != 0 or count.value == 0:
                return "", f"NVAPI: GPU не обнаружен (код {code})"
            info = BoardInfo()
            info.version = ct.sizeof(BoardInfo) | (1 << 16)
            code = get_board(handles[0], ct.byref(info))
            if code != 0:
                return "", f"NVAPI: данные не предоставлены (код {code})"
            raw = bytes(info.board_num)
            if not any(raw) or all(b == 255 for b in raw):
                return "", "NVAPI: пустое значение"
            return raw.hex().upper(), "InfoROM BoardNum (hex), может отличаться от S/N на наклейке"
        finally:
            unload()
    except (OSError, RuntimeError, AttributeError, ValueError) as exc:
        return "", f"NVAPI: {exc}"


def hardware_info():
    data = {
        "Процессор": platform.machine(),
        "Видеокарта": "Не определена",
        "Серийный номер видеокарты": "Не предоставлен драйвером",
        "NVAPI (InfoROM)": "Не проверено",
        "GPU UUID": "Недоступно",
        "Версия VBIOS": "Недоступно",
        "PCI Device ID": "Недоступно",
        "Серийный номер материнской платы": "Недоступно",
        "Материнская плата": "Недоступно",
        "Версия BIOS": "Недоступно",
        "Серийный номер ПК": "Не задан производителем",
        "Операционная система": os_info(),
        "Версия ОС": platform.version(),
        "Архитектура": platform.machine(),
        "Имя компьютера": platform.node(),
        "Логические потоки": str(psutil.cpu_count(logical=True) or "—"),
        "Физические ядра": str(psutil.cpu_count(logical=False) or "—"),
        "Оперативная память":
            f"{psutil.virtual_memory().total / 1024**3:.1f} ГБ"
    }

    if sys.platform.startswith("win"):
        script = r"""
        $cpu = (Get-CimInstance Win32_Processor |
            Select-Object -First 1 -ExpandProperty Name)
        $gpu = (Get-CimInstance Win32_VideoController |
            ForEach-Object {$_.Name}) -join '; '
        $board = Get-CimInstance Win32_BaseBoard |
            Select-Object -First 1
        $bios = Get-CimInstance Win32_BIOS |
            Select-Object -First 1
        $cs = Get-CimInstance Win32_ComputerSystemProduct |
            Select-Object -First 1

        [pscustomobject]@{
            CPU = $cpu
            GPU = $gpu
            Board = $board.Product
            BIOS = $bios.SMBIOSBIOSVersion
            Serial = $cs.IdentifyingNumber
            BoardSerial = $board.SerialNumber
        } | ConvertTo-Json -Compress
        """

        raw = powershell(script)

        try:
            obj = json.loads(raw) if raw else {}
            fields = [
                ("Процессор", "CPU"),
                ("Видеокарта", "GPU"),
                ("Материнская плата", "Board"),
                ("Версия BIOS", "BIOS"),
                ("Серийный номер ПК", "Serial"),
                ("Серийный номер материнской платы", "BoardSerial")
            ]

            placeholders = {"none", "to be filled by o.e.m.", "default string",
                            "system serial number", "unknown", "not applicable"}
            for label, key in fields:
                value = str(obj.get(key) or "").strip()
                if value and value.lower() not in placeholders:
                    data[label] = value

        except (json.JSONDecodeError, AttributeError, TypeError):
            pass

    elif sys.platform.startswith("linux"):
        files = {
            "Материнская плата": "/sys/class/dmi/id/board_name",
            "Версия BIOS": "/sys/class/dmi/id/bios_version",
            "Серийный номер ПК": "/sys/class/dmi/id/product_serial",
        }
        for label, path in files.items():
            try:
                value = Path(path).read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if value and value != "None":
                data[label] = value
        try:
            with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as cpuinfo:
                for line in cpuinfo:
                    key, _, value = line.partition(":")
                    if key.strip() == "model name" and value.strip():
                        data["Процессор"] = value.strip()
                        break
        except OSError:
            pass
        gpu_kinds = ("vga", "3d controller", "display controller")
        devices = [line for line in run_cmd(["lspci"]).splitlines()
                   if any(kind in line.casefold() for kind in gpu_kinds)]
        if devices:
            data["Видеокарта"] = "\n".join(devices)

    elif sys.platform == "darwin":
        raw = run_cmd([
            "system_profiler", "SPHardwareDataType",
            "SPDisplaysDataType", "-json"
        ], timeout=12)

        try:
            obj = json.loads(raw)
            hw = obj.get("SPHardwareDataType", [{}])[0]
            displays = obj.get("SPDisplaysDataType", [{}])

            data["Процессор"] = hw.get(
                "chip_type", hw.get("cpu_type", data["Процессор"])
            )
            data["Серийный номер ПК"] = hw.get(
                "serial_number", "Недоступно"
            )
            data["Видеокарта"] = displays[0].get(
                "sppci_model", "Не определена"
            )
        except (json.JSONDecodeError, IndexError, AttributeError, TypeError):
            pass

    # Дополнительные сведения NVIDIA, если установлен nvidia-smi.
    raw = run_cmd([
        "nvidia-smi",
        "--query-gpu=name,serial,uuid,vbios_version,pci.device_id",
        "--format=csv,noheader,nounits"
    ])

    if raw:
        fields = [x.strip() for x in next(csv.reader(raw.splitlines()))]
        if fields and fields[0]:
            data["Видеокарта"] = fields[0]
        if len(fields) > 1 and fields[1] not in ("", "N/A", "[N/A]", "[Not Supported]", "Not Supported"):
            data["Серийный номер видеокарты"] = fields[1]
        for index, label in ((2, "GPU UUID"), (3, "Версия VBIOS"), (4, "PCI Device ID")):
            if len(fields) > index and fields[index] not in ("", "N/A", "[N/A]", "[Not Supported]"):
                data[label] = fields[index]

    if sys.platform == "win32":
        serial, diagnostic = nvapi_board_serial()
        data["NVAPI (InfoROM)"] = diagnostic
        if serial:
            data["Номер платы GPU (InfoROM)"] = serial

    return data


def query_gpu_metrics():
    raw = run_cmd([
        "nvidia-smi",
        "--query-gpu=name,temperature.gpu,utilization.gpu,"
        "clocks.gr,clocks.mem,memory.used,memory.total,power.draw",
        "--format=csv,noheader,nounits"
    ])

    metrics = dict(GPU_UNAVAILABLE)
    if not raw:
        return metrics

    try:
        fields = [value.strip() for value in next(csv.reader(raw.splitlines()))]
    except csv.Error:
        return metrics
    if len(fields) != 8:
        return metrics

    fields = ["—" if field.casefold().strip("[]") in ("", "n/a", "not supported")
              else field for field in fields]
    for key, value in zip(("name", "temp", "load", "clock", "memclock"), fields):
        if value != "—":
            metrics[key] = value
    if "—" not in fields[5:7]:
        metrics["vram"] = f"{fields[5]} / {fields[6]} МиБ"
    if fields[7] != "—":
        metrics["power"] = f"{fields[7]} Вт"
    metrics["source"] = "NVIDIA nvidia-smi"
    return metrics


GPU_UNAVAILABLE = {
    "name": "Данные видеокарты недоступны", "temp": "—", "load": "—",
    "clock": "—", "memclock": "—", "vram": "—", "power": "—",
    "fan": "—", "source": "",
}

_GPU_CACHE = dict(GPU_UNAVAILABLE)

def gpu_metrics():
    return dict(_GPU_CACHE)


class SpecsWorker(QThread):
    specs_ready = Signal(dict)

    def run(self):
        try:
            self.specs_ready.emit(hardware_info())
        except (OSError, ValueError, RuntimeError):
            return


class HardwareWorker(QThread):
    gpu_ready = Signal(dict)
    processes_ready = Signal(list)
    sensors_ready = Signal(list, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = Event()

    def run(self):
        native_gpu = NativeGpu()
        last_processes = float("-inf")
        last_sensors = float("-inf")
        while not self._stop.is_set():
            native = native_gpu.read()
            self.gpu_ready.emit(
                {**GPU_UNAVAILABLE, **native} if native else query_gpu_metrics()
            )
            if self._stop.is_set():
                break
            if time.monotonic() - last_processes >= 4:
                try:
                    snapshot = []
                    for proc in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info", "num_threads", "create_time", "exe", "cpu_times"]):
                        try:
                            info = proc.info
                            memory = info.get("memory_info")
                            snapshot.append({
                                "cpu": float(info.get("cpu_percent") or 0),
                                "name": display_text(info.get("name") or "") or "?",
                                "mem": memory.rss / 1024**2 if memory else 0,
                                "pid": int(info.get("pid") or 0),
                                "threads": info.get("num_threads"),
                                "created": info.get("create_time"),
                                "exe": display_text(info.get("exe") or ""),
                                "cpu_seconds": sum((getattr(info.get("cpu_times"), field, 0) or 0) for field in ("user", "system")),
                            })
                        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                            continue
                    snapshot.sort(key=lambda item: item["cpu"], reverse=True)
                    self.processes_ready.emit(snapshot)
                except Exception:
                    pass
                last_processes = time.monotonic()
            if not self._stop.is_set() and time.monotonic() - last_sensors >= 3:
                try:
                    self.sensors_ready.emit(read_lhm_sensors(), "LibreHardwareMonitor")
                except (OSError, ValueError):
                    temperatures, fans = sensor_values()
                    rows = temperatures + fans
                    self.sensors_ready.emit(rows, "Системные датчики" if rows else "")
                last_sensors = time.monotonic()
            self._stop.wait(1)

    def stop(self):
        self._stop.set()


def sensor_values():
    temperatures = []
    fans = []

    try:
        getter = getattr(psutil, "sensors_temperatures", None)
        if getter:
            for group, values in (getter() or {}).items():
                for sensor in values:
                    if sensor.current is not None:
                        temperatures.append((
                            f"{group} / {sensor.label}" if sensor.label else group,
                            f"{sensor.current:.1f} °C"
                        ))
    except (OSError, RuntimeError, AttributeError):
        pass

    try:
        getter = getattr(psutil, "sensors_fans", None)
        if getter:
            for group, values in (getter() or {}).items():
                for sensor in values:
                    if sensor.current is not None:
                        fans.append((
                            f"{group} / {sensor.label}" if sensor.label else group,
                            f"{sensor.current} RPM"
                        ))
    except (OSError, RuntimeError, AttributeError):
        pass

    return temperatures, fans



def cpu_temperature(rows):
    for keys in (
        ("cpu package", "package id", "tctl", "tdie"),
        ("cpu core", "cpu temperature", "coretemp", "k10temp"),
    ):
        for name, value in rows:
            if any(key in name.casefold() for key in keys):
                return name, value
    return None


def disk_rows():
    rows = []

    try:
        partitions = psutil.disk_partitions(all=False)
    except Exception:
        partitions = []

    seen = set()

    for part in partitions:
        mount = part.mountpoint
        if mount in seen:
            continue
        seen.add(mount)

        try:
            usage = psutil.disk_usage(mount)
            rows.append((
                mount, usage.percent, usage.used,
                usage.total, part.fstype or "—"
            ))
        except (PermissionError, OSError):
            continue

    if not rows:
        try:
            mount = os.path.abspath(os.sep)
            usage = psutil.disk_usage(mount)
            rows.append((
                mount, usage.percent, usage.used,
                usage.total, "—"
            ))
        except OSError:
            pass

    return rows


STARTUP_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def legacy_startup_file():
    if sys.platform == "win32":
        directory = windows_special_folder(7)  # CSIDL_STARTUP
        if directory is not None:
            return directory / "AURA Monitor.bat"
    return None


def startup_enabled():
    if sys.platform != "win32":
        return False

    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_KEY) as key:
            winreg.QueryValueEx(key, APP_NAME)
        return True
    except OSError:
        legacy = legacy_startup_file()
        return bool(legacy and legacy.is_file())


def set_startup(enabled):
    if sys.platform != "win32":
        raise RuntimeError("Автозапуск доступен только в Windows.")

    import winreg

    # Ask Windows to launch the executable directly instead of generating a batch script.
    executable = str(Path(sys.executable).absolute())
    arguments = [executable]
    if not getattr(sys, "frozen", False):
        arguments.extend(("-E", str(Path(__file__).resolve())))
    command = subprocess.list2cmdline(arguments)
    # Force quotes around the executable even if its path has no spaces.
    if not command.startswith('"'):
        command = f'"{executable}"' + command[len(executable):]
    if enabled and len(command) > 260:
        raise ValueError("Слишком длинный путь для автозапуска Windows.")

    legacy = legacy_startup_file()
    if legacy is not None:
        legacy.unlink(missing_ok=True)
    if enabled:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, STARTUP_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, APP_NAME)
        except FileNotFoundError:
            pass


# -------------------- Карточки интерфейса --------------------

class MetricCard(QFrame):
    def __init__(self, title):
        super().__init__()
        self.setObjectName("panel")
        self.setMinimumHeight(135)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 12, 15, 12)
        layout.setSpacing(7)

        header = QHBoxLayout()
        marker = QLabel("///")
        marker.setStyleSheet(f"color:{ACCENT};font-weight:900;")

        self.title = QLabel(title)
        self.title.setStyleSheet("font-size:14px;font-weight:700;")

        header.addWidget(marker)
        header.addWidget(self.title)
        header.addStretch()
        layout.addLayout(header)

        self.value = QLabel("—")
        self.value.setTextFormat(Qt.TextFormat.PlainText)
        self.value.setStyleSheet("font-size:25px;font-weight:600;")
        self.value.setWordWrap(True)
        layout.addWidget(self.value)

        self.sub = QLabel("")
        self.sub.setTextFormat(Qt.TextFormat.PlainText)
        self.sub.setStyleSheet(f"color:{MUTED};font-size:11px;")
        self.sub.setWordWrap(True)
        layout.addWidget(self.sub)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(5)
        layout.addWidget(self.bar)

    def update_metric(self, value, sub="", percent=None):
        self.value.setText(str(value))
        self.sub.setText(str(sub))

        try:
            number = int(float(percent)) if percent is not None else 0
        except (ValueError, TypeError):
            number = 0

        target = max(0, min(100, number))
        if not hasattr(self, "_bar_animation"):
            self._bar_animation = QPropertyAnimation(self.bar, b"value", self)
            self._bar_animation.setDuration(650)
            self._bar_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._bar_animation.stop()
        self._bar_animation.setStartValue(self.bar.value())
        self._bar_animation.setEndValue(target)
        self._bar_animation.start()


# -------------------- Общие элементы таблиц --------------------

def setup_table(table):
    table.verticalHeader().setVisible(False)
    table.setShowGrid(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(
        QAbstractItemView.SelectionBehavior.SelectRows
    )
    table.horizontalHeader().setHighlightSections(False)


def section_label(text):
    label = QLabel(text)
    label.setStyleSheet(
        f"color:{ACCENT};font-size:11px;font-weight:800;letter-spacing:1px;"
    )
    return label


# -------------------- Главная страница --------------------

class DashboardPage(QWidget):
    def __init__(self, get_specs):
        super().__init__()
        self.get_specs = get_specs

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 17, 20, 17)
        outer.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("Информационная панель")
        title.setStyleSheet("font-size:27px;font-weight:800;")

        self.clock = QLabel()
        self.clock.setStyleSheet(f"color:{MUTED};")

        top.addWidget(title)
        top.addStretch()
        top.addWidget(self.clock)
        outer.addLayout(top)

        banner = QLabel("МОНИТОРИНГ СИСТЕМЫ  /  ДАННЫЕ В РЕАЛЬНОМ ВРЕМЕНИ")
        banner.setStyleSheet(
            f"color:{ACCENT};font-size:10px;font-weight:800;letter-spacing:2px;"
        )
        outer.addWidget(banner)

        grid = QGridLayout()
        grid.setSpacing(10)

        self.cpu = MetricCard("ПРОЦЕССОР")
        self.gpu = MetricCard("ВИДЕОКАРТА")
        self.ram = MetricCard("ОПЕРАТИВНАЯ ПАМЯТЬ")
        self.disk = MetricCard("СИСТЕМНЫЙ ДИСК")
        self.temp = MetricCard("ТЕМПЕРАТУРЫ")
        self.net = MetricCard("СЕТЬ")

        for index, card in enumerate((
            self.cpu, self.gpu, self.ram,
            self.disk, self.temp, self.net
        )):
            grid.addWidget(card, index // 3, index % 3)

        outer.addLayout(grid)

        lower = QHBoxLayout()
        lower.setSpacing(10)

        info_panel = QFrame()
        info_panel.setObjectName("panel")
        info_layout = QVBoxLayout(info_panel)
        info_layout.setContentsMargins(13, 12, 13, 12)
        info_layout.addWidget(section_label("ХАРАКТЕРИСТИКИ ПК"))

        self.specs = QTableWidget(0, 2)
        self.specs.setHorizontalHeaderLabels(["ПАРАМЕТР", "ЗНАЧЕНИЕ"])
        setup_table(self.specs)
        self.specs.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeToContents
        )
        self.specs.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Stretch
        )
        info_layout.addWidget(self.specs)

        process_panel = QFrame()
        process_panel.setObjectName("panel")
        process_layout = QVBoxLayout(process_panel)
        process_layout.setContentsMargins(13, 12, 13, 12)
        process_layout.addWidget(
            section_label("АКТИВНЫЕ ПРОЦЕССЫ / ИГРЫ")
        )

        self.processes = QListWidget()
        process_layout.addWidget(self.processes)

        lower.addWidget(info_panel, 3)
        lower.addWidget(process_panel, 2)
        outer.addLayout(lower, 1)

        self.refresh_specs()

    def refresh_specs(self):
        rows = list(self.get_specs().items())
        self.specs.setRowCount(len(rows))

        for row, (key, value) in enumerate(rows):
            self.specs.setItem(row, 0, QTableWidgetItem(str(key)))
            self.specs.setItem(row, 1, QTableWidgetItem(str(value)))

        # Avoid full table geometry recalculation on every update.

    def refresh(self):
        self.clock.setText(
            datetime.now().strftime("%d.%m.%Y  |  %H:%M:%S")
        )

        cpu_load = psutil.cpu_percent(interval=None)
        freq = psutil.cpu_freq()
        freq_text = (
            f"{freq.current / 1000:.2f} ГГц"
            if freq and freq.current else "частота недоступна"
        )

        self.cpu.update_metric(
            f"{cpu_load:.0f} %",
            f"{freq_text}  •  {psutil.cpu_count(logical=True) or '—'} потоков",
            cpu_load
        )

        gpu = gpu_metrics()
        gpu_load = None

        try:
            if gpu["load"] != "—":
                gpu_load = float(gpu["load"])
        except (ValueError, TypeError):
            pass

        self.gpu.update_metric(
            f"{gpu['load']} %" if gpu["load"] != "—" else "—",
            f"{gpu['name']}  •  частота {gpu['clock']} МГц",
            gpu_load
        )

        memory = psutil.virtual_memory()
        self.ram.update_metric(
            f"{memory.percent:.0f} %",
            f"{memory.used / 1024**3:.1f} / "
            f"{memory.total / 1024**3:.1f} ГБ занято",
            memory.percent
        )

        try:
            root = os.path.abspath(os.sep)
            disk = psutil.disk_usage(root)
            self.disk.update_metric(
                f"{disk.percent:.0f} %",
                f"{disk.used / 1024**3:.1f} / "
                f"{disk.total / 1024**3:.1f} ГБ",
                disk.percent
            )
        except OSError:
            self.disk.update_metric("—", "Данные недоступны")

        temperatures = getattr(self, "temperature_snapshot", [])
        temp_parts = []

        if gpu["temp"] != "—":
            temp_parts.append("GPU: " + gpu["temp"] + " °C")

        temp_parts.extend(
            f"{name}: {value}" for name, value in temperatures[:2]
        )

        main_temp = (
            temperatures[0][1] if temperatures
            else gpu["temp"] + " °C" if gpu["temp"] != "—" else "—"
        )

        self.temp.update_metric(
            main_temp,
            "  •  ".join(temp_parts)
            if temp_parts else "Датчики зависят от ОС и оборудования"
        )

        net = psutil.net_io_counters()
        if net:
            self.net.update_metric(
                f"↑ {net.bytes_sent / 1024**3:.2f} / "
                f"↓ {net.bytes_recv / 1024**3:.2f} ГБ",
                "передано / получено с момента запуска"
            )
        else:
            self.net.update_metric("—", "Данные сети недоступны")

        # Snapshot is collected by the worker; never enumerate processes on the UI thread.
        processes = getattr(self, "process_snapshot", [])
        if getattr(self, "_shown_process_snapshot", None) is processes:
            return
        self._shown_process_snapshot = processes
        self.processes.clear()
        keywords = ("game", "steam", "epic", "battle", "cyberpunk", "metro", "elden", "valorant", "discord")
        for item in processes[:14]:
            cpu_value, name, mem = item["cpu"], item["name"], item["mem"]
            item = QListWidgetItem(f"{name[:28]}  |  CPU {cpu_value:.0f}%  |  RAM {mem:.0f} МБ")
            if any(word in name.lower() for word in keywords):
                item.setForeground(Qt.GlobalColor.cyan)
            self.processes.addItem(item)


# -------------------- Страница устройств --------------------

class DevicesPage(QWidget):
    def __init__(self, get_specs):
        super().__init__()
        self.get_specs = get_specs

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)

        title = QLabel("Устройства и характеристики")
        title.setStyleSheet("font-size:27px;font-weight:800;")
        layout.addWidget(title)

        note = QLabel(
            "Серийные номера и датчики доступны не на всех устройствах."
        )
        note.setStyleSheet(f"color:{MUTED};")
        layout.addWidget(note)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["ПАРАМЕТР", "ЗНАЧЕНИЕ"])
        setup_table(self.table)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Stretch
        )
        layout.addWidget(self.table, 1)

        button = QPushButton("Сканировать идентификаторы и обновить")
        button.setMinimumHeight(40)
        button.clicked.connect(self.request_refresh)
        layout.addWidget(button)

        self.refresh()

    def request_refresh(self):
        self.refresh()
        if hasattr(self, "on_scan_requested"):
            self.on_scan_requested()

    def refresh(self):
        rows = list(self.get_specs().items())
        self.table.setRowCount(len(rows))

        for row, (key, value) in enumerate(rows):
            self.table.setItem(row, 0, QTableWidgetItem(str(key)))
            self.table.setItem(row, 1, QTableWidgetItem(str(value)))

        self.table.resizeRowsToContents()


# -------------------- Страница мониторинга --------------------

class MonitoringPage(QWidget):
    """Detailed process viewer; snapshots arrive from the background hardware worker."""
    def __init__(self):
        super().__init__()
        self.process_snapshot = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        title = QLabel("Процессы — диспетчер AURA")
        title.setStyleSheet("font-size:27px;font-weight:800;")
        layout.addWidget(title)
        self.summary = QLabel("Загрузка списка процессов…")
        self.summary.setStyleSheet(f"color:{MUTED};")
        layout.addWidget(self.summary)
        tools = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск по имени, PID или пути…")
        self.search.textChanged.connect(self.refresh)
        tools.addWidget(self.search, 1)
        self.sort = QComboBox()
        self.sort.addItems(["CPU ↓", "Память ↓", "Имя А–Я", "PID ↑", "Потоки ↓"])
        self.sort.currentIndexChanged.connect(self.refresh)
        tools.addWidget(self.sort)
        layout.addLayout(tools)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["ПРОЦЕСС", "PID", "CPU %", "RAM, МБ", "ПОТОКИ", "ЗАПУЩЕН"])
        setup_table(self.table)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, 6):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 85)
        self.table.setColumnWidth(2, 85)
        self.table.setColumnWidth(3, 100)
        self.table.setColumnWidth(4, 85)
        self.table.setColumnWidth(5, 130)
        self.table.itemSelectionChanged.connect(self.show_selected)
        layout.addWidget(self.table, 1)
        self.details = QLabel("Выбери процесс, чтобы увидеть полный путь к EXE.")
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.setStyleSheet(f"color:{MUTED};")
        layout.addWidget(self.details)
        actions = QHBoxLayout()
        self.end_button = QPushButton("Завершить выбранный процесс…")
        self.end_button.setEnabled(False)
        self.end_button.clicked.connect(self.end_selected)
        actions.addWidget(self.end_button)
        actions.addStretch(1)
        layout.addLayout(actions)

    def selected_identity(self):
        rows = self.table.selectionModel().selectedRows(1)
        if not rows:
            return None
        cell = self.table.item(rows[0].row(), 1)
        return int(cell.text()), cell.data(Qt.ItemDataRole.UserRole)

    def selected_entry(self):
        identity = self.selected_identity()
        return next((entry for entry in self.process_snapshot
                     if (entry["pid"], entry["created"]) == identity), None)

    def show_selected(self):
        entry = self.selected_entry()
        self.end_button.setEnabled(bool(
            entry and entry["created"] is not None and
            entry["pid"] > 0 and entry["pid"] != os.getpid()
        ))
        if entry is None:
            self.details.setText("Выбери процесс, чтобы увидеть полный путь к EXE.")
            return
        self.details.setText(
            f"{entry['name']} · PID {entry['pid']} · Путь: {entry['exe'] or 'Недоступен'}"
        )

    def refresh(self, *_):
        selected = self.selected_identity()
        query = self.search.text().strip().casefold()
        rows = [p for p in self.process_snapshot if query in p["name"].casefold()
                or query in str(p["pid"]) or query in p["exe"].casefold()]
        mode = self.sort.currentIndex()
        if mode == 0:
            rows.sort(key=lambda p: p["cpu"], reverse=True)
        elif mode == 1:
            rows.sort(key=lambda p: p["mem"], reverse=True)
        elif mode == 2:
            rows.sort(key=lambda p: p["name"].casefold())
        elif mode == 3:
            rows.sort(key=lambda p: p["pid"])
        else:
            rows.sort(key=lambda p: p["threads"] or 0, reverse=True)
        self.summary.setText(f"Всего процессов: {len(self.process_snapshot)} · Найдено: {len(rows)} · Обновление каждые ~4 секунды")
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(rows))
        restore_row = -1
        for i, p in enumerate(rows):
            started = datetime.fromtimestamp(p["created"]).strftime("%d.%m %H:%M") if p["created"] else "—"
            values = (p["name"], str(p["pid"]), f"{p['cpu']:.1f}",
                      f"{p['mem']:.1f}", str(p["threads"] or "—"), started)
            for j, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if j == 1:
                    cell.setData(Qt.ItemDataRole.UserRole, p["created"])
                self.table.setItem(i, j, cell)
            if (p["pid"], p["created"]) == selected:
                restore_row = i
        if restore_row >= 0:
            self.table.selectRow(restore_row)
        else:
            self.table.clearSelection()
        self.table.blockSignals(False)
        self.table.setUpdatesEnabled(True)
        self.show_selected()

    def end_selected(self):
        entry = self.selected_entry()
        if entry is None:
            QMessageBox.information(self, "AURA Monitor", "Сначала выбери процесс.")
            return
        pid, created = entry["pid"], entry["created"]
        if pid <= 0 or pid == os.getpid() or created is None:
            QMessageBox.warning(self, "AURA Monitor", "Завершение этого процесса недоступно.")
            return

        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle("Подтверждение завершения")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(f"Завершить процесс «{entry['name']}» (PID {pid})?")
        dialog.setInformativeText("Несохранённые данные в приложении могут быть потеряны.")
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if dialog.exec() != QMessageBox.StandardButton.Yes:
            return

        try:
            proc = psutil.Process(pid)
            if proc.create_time() != created:
                raise psutil.NoSuchProcess(pid)
            proc.terminate()
            QMessageBox.information(self, "AURA Monitor", "Запрос на завершение отправлен.")
        except (psutil.AccessDenied, PermissionError):
            QMessageBox.warning(self, "Доступ запрещён", "ОС не разрешает завершить этот процесс.")
        except psutil.NoSuchProcess:
            QMessageBox.information(self, "Процесс недоступен", "Процесс уже завершился или его PID был переиспользован.")
        except (psutil.Error, OSError):
            QMessageBox.warning(self, "Ошибка", "Не удалось завершить процесс.")



class AppHistoryModel(QAbstractTableModel):
    """Lightweight virtualized model: Qt only creates cells that are visible."""
    HEADERS = ("ИМЯ", "PID", "ВРЕМЯ ЦП", "СЕТЬ", "УВЕДОМЛЕНИЯ")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        p = self.rows[index.row()]
        col = index.column()
        if col == 0:
            return p.get("name", "?")
        if col == 1:
            return str(p.get("pid", ""))
        if col == 2:
            secs = max(0, int(p.get("cpu_seconds", 0)))
            hours, rem = divmod(secs, 3600)
            mins, secs = divmod(rem, 60)
            return f"{hours}:{mins:02d}:{secs:02d}"
        return "—"

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class AppHistoryPage(QWidget):
    """Current process CPU time, virtualized for responsive scrolling."""
    def __init__(self):
        super().__init__()
        self.process_snapshot = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        title = QLabel("Журнал приложений")
        title.setStyleSheet("font-size:27px;font-weight:800;")
        layout.addWidget(title)
        self.note = QLabel("Процессорное время текущих процессов · статистика с момента их запуска")
        self.note.setStyleSheet(f"color:{MUTED};")
        layout.addWidget(self.note)
        toolbar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск по имени приложения или PID…")
        toolbar.addWidget(self.search, 1)
        self.sort = QComboBox()
        self.sort.addItems(["Имя А–Я", "Время ЦП ↓", "PID ↑"])
        toolbar.addWidget(self.sort)
        layout.addLayout(toolbar)
        self.table = QTableView()
        self.table.setObjectName("appHistoryTable")
        self.model = AppHistoryModel(self.table)
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Fixed)
        for col, width in enumerate((0, 85, 105, 80, 130)):
            if col:
                self.table.setColumnWidth(col, width)
        self.table.verticalHeader().setDefaultSectionSize(27)
        layout.addWidget(self.table, 1)
        self.footer = QLabel("Сеть и уведомления по отдельным приложениям недоступны через psutil. «—» означает отсутствие данных, а не нулевое потребление.")
        self.footer.setWordWrap(True)
        self.footer.setStyleSheet(f"color:{MUTED};")
        layout.addWidget(self.footer)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(180)
        self._filter_timer.timeout.connect(self.refresh)
        self.search.textChanged.connect(lambda *_: self._filter_timer.start())
        self.sort.currentIndexChanged.connect(self.refresh)

    def refresh(self, *_):
        query = self.search.text().strip().casefold()
        rows = [p for p in self.process_snapshot if query in p.get("name", "").casefold() or query in str(p.get("pid", ""))]
        mode = self.sort.currentIndex()
        if mode == 0:
            rows.sort(key=lambda p: p.get("name", "").casefold())
        elif mode == 1:
            rows.sort(key=lambda p: p.get("cpu_seconds", 0), reverse=True)
        else:
            rows.sort(key=lambda p: p.get("pid", 0))
        self.note.setText(f"Текущие процессы: {len(self.process_snapshot)} · Найдено: {len(rows)} · обновление каждые ~4 секунды")
        self.model.set_rows(rows)


# -------------------- Графики в реальном времени --------------------
class HistoryGraph(QWidget):
    """Smoothly interpolate display values between real sensor samples."""
    def __init__(self, title, color="#ff3048"):
        super().__init__()
        self.title = title
        self.color = QColor(color)
        self.samples = []
        self._display = None
        self._start = 0.0
        self._target = 0.0
        self._step = 0
        self._steps = 15
        self.setMinimumHeight(150)
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(40)
        self._anim_timer.timeout.connect(self._animate)

    def add(self, value):
        value = max(0., min(100., float(value)))
        if self._display is None:
            self._display = value
        self._start = self._display
        self._target = value
        self._step = 0
        if not self.samples:
            self.samples.append(value)
        self._anim_timer.start()

    def _animate(self):
        self._step += 1
        t = min(1.0, self._step / self._steps)
        t = t*t*(3-2*t)
        self._display = self._start + (self._target-self._start)*t
        self.samples.append(self._display)
        self.samples = self.samples[-120:]
        self.update()
        if self._step >= self._steps:
            self._anim_timer.stop()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#181818"))
        painter.setPen(QColor("#f2f2f2"))
        painter.drawText(14, 24, self.title)
        if self.samples:
            painter.setPen(self.color)
            painter.drawText(self.width()-90, 24, f"{self.samples[-1]:.1f}%")
        left, top, right, bottom = 14, 38, self.width()-14, self.height()-14
        painter.setPen(QPen(QColor("#303030"), 1))
        for i in range(5):
            y = top+(bottom-top)*i/4
            painter.drawLine(int(left), int(y), int(right), int(y))
        if len(self.samples)>1:
            painter.setPen(QPen(self.color, 2))
            n=len(self.samples)
            for i in range(1,n):
                x1=left+(right-left)*(i-1)/119
                x2=left+(right-left)*i/119
                y1=bottom-(bottom-top)*self.samples[i-1]/100
                y2=bottom-(bottom-top)*self.samples[i]/100
                painter.drawLine(int(x1),int(y1),int(x2),int(y2))
        painter.end()

class GraphsPage(QWidget):
    def __init__(self):
        super().__init__()
        scroll=QScrollArea(self)
        scroll.setWidgetResizable(True)
        outer=QVBoxLayout(self)
        outer.setContentsMargins(0,0,0,0)
        outer.addWidget(scroll)
        content=QWidget()
        scroll.setWidget(content)
        layout=QVBoxLayout(content)
        layout.setContentsMargins(22,18,22,18)
        layout.setSpacing(12)
        title=QLabel("Графики и ядра процессора")
        title.setStyleSheet("font-size:26px;font-weight:800")
        layout.addWidget(title)
        self.cpu=HistoryGraph("Загрузка CPU")
        self.gpu=HistoryGraph("Загрузка GPU", "#c77dff")
        self.ram=HistoryGraph("Использование RAM", "#47cba8")
        for graph in (self.cpu,self.gpu,self.ram):
            layout.addWidget(graph)
        self.memory=QLabel("Оперативная память: ожидание данных")
        layout.addWidget(self.memory)
        self.cores=QLabel("Логические процессоры")
        self.cores.setStyleSheet("font-size:17px;font-weight:700")
        layout.addWidget(self.cores)
        self.core_grid=QGridLayout()
        layout.addLayout(self.core_grid)
        self.bars=[]
        for i in range(psutil.cpu_count(logical=True) or 1):
            cell=QWidget()
            cell_layout=QVBoxLayout(cell)
            cell_layout.setContentsMargins(3,3,3,3)
            label=QLabel(f"Поток {i+1}")
            bar=QProgressBar()
            bar.setRange(0,100)
            bar.setFormat("%v%")
            cell_layout.addWidget(label)
            cell_layout.addWidget(bar)
            self.core_grid.addWidget(cell,i//4,i%4)
            self.bars.append(bar)
        self.note=QLabel("Ожидание данных GPU")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        layout.addStretch()
        psutil.cpu_percent(percpu=True)

    def refresh(self):
        per_core=psutil.cpu_percent(percpu=True)
        self.cpu.add(sum(per_core)/len(per_core) if per_core else 0)
        for bar,value in zip(self.bars,per_core):
            target=round(value)
            if not hasattr(bar, "_smooth_anim"):
                bar._smooth_anim=QPropertyAnimation(bar, b"value", bar)
                bar._smooth_anim.setDuration(650)
                bar._smooth_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            bar._smooth_anim.stop()
            bar._smooth_anim.setStartValue(bar.value())
            bar._smooth_anim.setEndValue(target)
            bar._smooth_anim.start()
        mem=psutil.virtual_memory()
        self.ram.add(mem.percent)
        self.memory.setText(f"ОЗУ: {mem.used/1024**3:.2f} / {mem.total/1024**3:.2f} ГиБ  |  доступно {mem.available/1024**3:.2f} ГиБ")
        # GPU data are collected by HardwareWorker, never poll nvidia-smi on the GUI thread.
        gpu=_GPU_CACHE
        try:
            self.gpu.add(float(gpu['load']))
        except (ValueError,TypeError):
            self.note.setText("Загрузка GPU недоступна")
        else:
            self.note.setText(f"Источник данных GPU: {gpu['source']}")

class CoolingPage(QWidget):
    """Read-only sensors, with NVIDIA temperature fallback."""
    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)
        title = QLabel("Охлаждение и датчики")
        title.setStyleSheet("font-size:26px;font-weight:800")
        outer.addWidget(title)
        self.status = QLabel("Ожидание данных датчиков…")
        self.status.setWordWrap(True)
        self.status.setStyleSheet(f"color:{MUTED}")
        outer.addWidget(self.status)

        summary = QHBoxLayout()
        self.cpu_temp = MetricCard("ТЕМПЕРАТУРА CPU")
        self.gpu_temp = MetricCard("ТЕМПЕРАТУРА GPU")
        self.fan_summary = MetricCard("ВЕНТИЛЯТОРЫ")
        for widget in (self.cpu_temp, self.gpu_temp, self.fan_summary):
            summary.addWidget(widget, 1)
        outer.addLayout(summary)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Датчик", "Показание"])
        setup_table(self.table)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        outer.addWidget(self.table, 1)
        note = QLabel(
            "Расширенные датчики Windows доступны через LibreHardwareMonitor "
            "(Remote Web Server, порт 8085)."
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{MUTED}")
        outer.addWidget(note)
        self._rows = []
        self._source = ""
        self._gpu = {}

    def update_gpu(self, metrics):
        self._gpu = metrics
        self._render()

    def show_sensors(self, rows, source):
        self._rows = rows
        self._source = source
        self._render()

    def _render(self):
        rows = list(self._rows)
        temps = [(name, value) for name, value in rows if value.endswith("°C")]
        fans = [(name, value) for name, value in rows if value.endswith("RPM")]
        cpu = cpu_temperature(temps)
        gpu = next(((name, value) for name, value in temps if
                    any(key in name.lower() for key in ("gpu core", "gpu temperature", "gpu hotspot"))), None)
        if cpu:
            self.cpu_temp.update_metric(cpu[1], self._source)
        else:
            self.cpu_temp.update_metric("—", "Нет доступного датчика CPU")

        gpu_source = self._gpu.get("source", "")
        raw_temp = self._gpu.get("temp", "—")
        if gpu:
            self.gpu_temp.update_metric(gpu[1], self._source)
        elif raw_temp != "—":
            self.gpu_temp.update_metric(f"{raw_temp} °C", gpu_source)
        else:
            self.gpu_temp.update_metric("—", "Датчик GPU недоступен")

        fan = self._gpu.get("fan", "—")
        if fans:
            self.fan_summary.update_metric(fans[0][1], fans[0][0])
        elif fan != "—":
            self.fan_summary.update_metric(fan, gpu_source)
        else:
            self.fan_summary.update_metric("—", "Обороты не предоставлены")

        for key, label, unit in (
            ("temp", "Температура", " °C"), ("load", "Загрузка", " %"),
            ("clock", "Частота GPU", " МГц"), ("memclock", "Частота памяти", " МГц"),
            ("vram", "Видеопамять", ""), ("power", "Мощность", ""),
            ("fan", "Скорость вентилятора", ""),
        ):
            value = self._gpu.get(key, "—")
            if value != "—":
                rows.append((f"{gpu_source} / {label}", value + unit))
        self.status.setText(f"Получено показаний: {len(rows)}" if rows else "Датчики недоступны.")
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(rows))
        for i, (name, value) in enumerate(rows):
            self.table.setItem(i, 0, QTableWidgetItem(name))
            self.table.setItem(i, 1, QTableWidgetItem(value))
        self.table.setUpdatesEnabled(True)


# -------------------- Настройки --------------------

class SettingsPage(QWidget):
    def __init__(self, set_interval):
        super().__init__()
        self.set_interval = set_interval

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)

        title = QLabel("Настройки")
        title.setStyleSheet("font-size:27px;font-weight:800;")
        layout.addWidget(title)

        panel = QFrame()
        panel.setObjectName("panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(18, 18, 18, 18)
        panel_layout.setSpacing(14)

        label = QLabel("Частота обновления")
        label.setStyleSheet("font-size:16px;font-weight:700;")
        panel_layout.addWidget(label)

        self.interval = QComboBox()
        self.interval.addItem("1 секунда", 1000)
        self.interval.addItem("1,5 секунды", 1500)
        self.interval.addItem("3 секунды", 3000)
        self.interval.addItem("5 секунд", 5000)
        self.interval.setCurrentIndex(1)
        self.interval.currentIndexChanged.connect(self.interval_changed)
        panel_layout.addWidget(self.interval)

        self.autostart = QCheckBox(
            "Запускать AURA Monitor при входе в Windows"
        )
        self.autostart.setEnabled(sys.platform.startswith("win"))
        self.autostart.setChecked(startup_enabled())
        self.autostart.toggled.connect(self.autostart_changed)
        panel_layout.addWidget(self.autostart)

        note = QLabel(
            "Приложение собирает данные локально и не отправляет их "
            "в интернет. Автозапуск регистрируется для текущего пользователя Windows."
        )
        legacy = legacy_startup_file()
        if legacy is not None and legacy.is_file():
            note.setText(note.text() + " Чтобы обновить старую запись, выключите и снова включите автозапуск.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{MUTED};")
        panel_layout.addWidget(note)

        layout.addWidget(panel)
        layout.addStretch()

    def interval_changed(self, _index):
        self.set_interval(int(self.interval.currentData()))

    def autostart_changed(self, enabled):
        try:
            set_startup(enabled)
        except (OSError, RuntimeError, ValueError):
            QMessageBox.warning(
                self, "Ошибка автозапуска", "Не удалось изменить запись автозапуска Windows."
            )
            self.autostart.blockSignals(True)
            self.autostart.setChecked(startup_enabled())
            self.autostart.blockSignals(False)


# -------------------- Главное окно --------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("AURA Monitor — мониторинг ПК")
        self.resize(1420, 900)
        self.setMinimumSize(1000, 680)

        self._specs_cache = {"Состояние": "Определение оборудования…"}
        self._specs_time = 0

        root = QWidget()
        main = QHBoxLayout(root)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(235)

        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(16, 22, 16, 16)
        side_layout.setSpacing(8)

        logo = QLabel("◈  AURA MONITOR")
        logo.setStyleSheet(
            f"font-size:18px;font-weight:900;color:{WHITE};"
            "padding:8px 0 24px;"
        )
        side_layout.addWidget(logo)

        self.stack = QStackedWidget()
        self.dashboard = DashboardPage(self.get_specs)
        self.devices = DevicesPage(self.get_specs)
        self.monitoring = MonitoringPage()
        self.app_history = AppHistoryPage()
        self.graphs = GraphsPage()
        self.settings = SettingsPage(self.change_interval)
        self.cooling = CoolingPage()

        self.pages = [
            ("⌂   Информационная панель", self.dashboard),
            ("▣   Устройства", self.devices),
            ("◈   Мониторинг", self.monitoring),
            ("◷   Журнал приложений", self.app_history),
            ("▥   Графики и ядра", self.graphs),
            ("❄   Охлаждение", self.cooling),
            ("⚙   Настройки", self.settings)
        ]

        self.buttons = []

        for index, (name, page) in enumerate(self.pages):
            self.stack.addWidget(page)

            button = QPushButton(name)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(42)
            button.clicked.connect(
                lambda checked=False, i=index: self.switch_page(i)
            )

            side_layout.addWidget(button)
            self.buttons.append(button)

        side_layout.addStretch()

        footer = QLabel(
            "ЛОКАЛЬНЫЙ МОНИТОРИНГ\nБез отправки телеметрии"
        )
        footer.setStyleSheet(f"color:{MUTED};font-size:11px;padding:8px;")
        side_layout.addWidget(footer)

        main.addWidget(sidebar)
        main.addWidget(self.stack, 1)
        self.setCentralWidget(root)

        self.setStyleSheet(f"""
            QWidget {{
                background:{BG};
                color:{WHITE};
                font-family:'Segoe UI','Noto Sans',sans-serif;
                font-size:13px;
            }}
            QFrame#sidebar {{
                background:#171717;
                border-right:1px solid #292929;
            }}
            QFrame#panel {{
                background:{PANEL};
                border:1px solid #2c2c2c;
                border-radius:9px;
            }}
            QPushButton {{
                background:transparent;
                color:#b7b7b7;
                border:0;
                border-radius:5px;
                text-align:left;
                padding-left:10px;
            }}
            QPushButton:hover {{
                background:#292929;
                color:white;
            }}
            QPushButton:checked {{
                background:#302024;
                color:white;
                border-left:3px solid {ACCENT};
            }}
            QProgressBar {{
                background:#303030;
                border:0;
                border-radius:2px;
            }}
            QProgressBar::chunk {{
                background:{ACCENT};
                border-radius:2px;
            }}
            QTableWidget,QListWidget,QComboBox {{
                background:#141414;
                border:1px solid #292929;
                border-radius:5px;
                outline:0;
            }}
            QTableView#appHistoryTable {{
                background:#141414;
                alternate-background-color:{PANEL};
                selection-background-color:#612d39;
                selection-color:{WHITE};
            }}
            QHeaderView::section {{
                background:#202020;
                color:#aaa;
                border:0;
                padding:7px;
                font-size:10px;
            }}
            QTableWidget::item {{
                padding:4px;
                border-bottom:1px solid #242424;
            }}
            QListWidget::item {{
                padding:7px 4px;
                border-bottom:1px solid #242424;
            }}
            QScrollBar:vertical {{
                background:#161616;
                width:9px;
            }}
            QScrollBar::handle:vertical {{
                background:#444;
                border-radius:4px;
                min-height:20px;
            }}
            QCheckBox {{
                spacing:10px;
            }}
        """)

        self.worker = HardwareWorker(self)
        self.specs_worker = SpecsWorker(self)
        self.specs_worker.specs_ready.connect(self.on_specs_ready)
        self.specs_timer = QTimer(self)
        self.specs_timer.timeout.connect(self.request_specs)
        self.specs_timer.start(300_000)
        self.worker.gpu_ready.connect(self.on_gpu_ready)
        self.worker.processes_ready.connect(self.on_processes_ready)
        self.worker.sensors_ready.connect(self.on_sensors_ready)
        self.devices.on_scan_requested = self.request_specs
        self.worker.start()
        self.request_specs()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_all)
        self.timer.start(1500)

        self.switch_page(0)
        self.refresh_all()

    def get_specs(self):
        return self._specs_cache

    def request_specs(self):
        if not self.specs_worker.isRunning():
            self.specs_worker.start()

    def on_specs_ready(self, specs):
        self._specs_cache = specs
        if self.stack.currentWidget() is self.devices:
            self.devices.refresh()
        self.dashboard.refresh_specs()

    def on_gpu_ready(self, metrics):
        _GPU_CACHE.clear()
        _GPU_CACHE.update(metrics)
        self.cooling.update_gpu(metrics)

    def on_processes_ready(self, rows):
        self.dashboard.process_snapshot = rows
        self.monitoring.process_snapshot = rows
        self.app_history.process_snapshot = rows
        if self.stack.currentWidget() is self.monitoring:
            self.monitoring.refresh()
        elif self.stack.currentWidget() is self.app_history:
            self.app_history.refresh()

    def on_sensors_ready(self, rows, source):
        temperatures = [(name, value) for name, value in rows if value.endswith("°C")]
        cpu = cpu_temperature(temperatures)
        if cpu:
            temperatures.remove(cpu)
            temperatures.insert(0, cpu)
        self.dashboard.temperature_snapshot = temperatures
        self.cooling.show_sensors(rows, source)

    def closeEvent(self, event):
        self.timer.stop()
        self.specs_timer.stop()
        self.worker.stop()
        if self.worker.isRunning() or self.specs_worker.isRunning():
            event.ignore()
            QTimer.singleShot(100, self.close)
            return
        super().closeEvent(event)

    def change_interval(self, milliseconds):
        self.timer.setInterval(max(1000, int(milliseconds)))

    def switch_page(self, index):
        if self.stack.currentIndex() == index and getattr(self, "_page_initialized", False):
            return
        self._page_initialized = True
        self.stack.setCurrentIndex(index)
        page = self.stack.currentWidget()
        if getattr(self, "_fade_animation", None):
            self._fade_animation.stop()
        # Fade the incoming page without blocking Qt's event loop.
        old_page = getattr(self, "_fade_page", None)
        if old_page is not None and old_page is not page:
            old_page.setGraphicsEffect(None)
        self._fade_page = page
        effect = QGraphicsOpacityEffect(page)
        page.setGraphicsEffect(effect)
        effect.setOpacity(0.15)
        self._fade_animation = QPropertyAnimation(effect, b"opacity", self)
        self._fade_animation.setDuration(230)
        self._fade_animation.setStartValue(0.15)
        self._fade_animation.setEndValue(1.0)
        self._fade_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_animation.start()

        for i, button in enumerate(self.buttons):
            button.setChecked(i == index)

        if page is self.devices:
            self.devices.refresh()
        elif page is self.monitoring:
            QTimer.singleShot(0, self.monitoring.refresh)
        elif page is self.app_history:
            QTimer.singleShot(0, self.app_history.refresh)
        elif self.stack.currentWidget() is self.graphs:
            QTimer.singleShot(0, self.graphs.refresh)

    def refresh_all(self):
        try:
            self.dashboard.refresh()
        except Exception as exc:
            self.statusBar().showMessage(
                f"Ошибка обновления панели: {exc}", 5000
            )

        if self.stack.currentWidget() is self.graphs:
            try:
                self.graphs.refresh()
            except Exception as exc:
                self.statusBar().showMessage(f"Ошибка графиков: {exc}", 5000)




def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")

    window = MainWindow()
    window.show()

    return app.exec()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"Ошибка запуска: {type(exc).__name__}: {exc}", file=sys.stderr)
        try:
            app = QApplication.instance() or QApplication(sys.argv)
            QMessageBox.critical(
                None,
                "AURA Monitor — ошибка запуска",
                "Не удалось запустить приложение."
            )
        except Exception:
            pass
        raise
