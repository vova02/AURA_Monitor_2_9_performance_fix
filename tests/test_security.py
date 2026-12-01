import http.server
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox
import aura_monitor
import lhm_sensors
import system_commands


VALID_RESPONSE = json.dumps({
    "Text": "CPU Package",
    "Value": "52,5 °C",
    "Children": [{"Text": "Fan", "Value": "1150 RPM"}],
}).encode()


class SecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_sensor_tree_validates_data_and_preserves_known_units(self):
        self.assertEqual(lhm_sensors.parse_sensors(VALID_RESPONSE), [
            ("CPU Package", "52,5 °C"), ("CPU Package / Fan", "1150 RPM"),
        ])
        self.assertEqual(lhm_sensors.parse_sensors(b'{"Text":"Fan","Value":"unknown RPM"}'), [])
        with patch.object(lhm_sensors, "MAX_DEPTH", 1), self.assertRaises(ValueError):
            lhm_sensors.parse_sensors(VALID_RESPONSE)
        with patch.object(lhm_sensors, "MAX_RESPONSE_BYTES", 30), self.assertRaises(ValueError):
            lhm_sensors.parse_sensors(VALID_RESPONSE)

    def test_sensor_client_stays_local_and_rejects_redirects(self):
        paths = []

        class Sensors(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                paths.append(self.path)
                if self.path == "/moved":
                    self.send_response(302)
                    self.send_header("Location", "/data.json")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(VALID_RESPONSE)))
                    self.end_headers()
                    self.wfile.write(VALID_RESPONSE)

        with http.server.HTTPServer(("127.0.0.1", 0), Sensors) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                with patch.object(lhm_sensors, "SENSOR_URL", base + "/data.json"):
                    self.assertTrue(lhm_sensors.read_lhm_sensors())
                    # The declared body size is checked before accepting readings.
                    with patch.object(lhm_sensors, "MAX_RESPONSE_BYTES", 30), self.assertRaises(OSError):
                        lhm_sensors.read_lhm_sensors()
                with patch.object(lhm_sensors, "SENSOR_URL", base + "/moved"), self.assertRaises(OSError):
                    lhm_sensors.read_lhm_sensors()
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(paths, ["/data.json", "/data.json", "/moved"])

    def test_sensor_client_has_whole_request_deadline(self):
        release_response = threading.Event()

        class SlowSensors(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(VALID_RESPONSE)))
                self.end_headers()
                release_response.wait(5)

        with http.server.HTTPServer(("127.0.0.1", 0), SlowSensors) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/data.json"
                start = time.monotonic()
                with patch.object(lhm_sensors, "SENSOR_URL", url), self.assertRaises(OSError):
                    lhm_sensors.read_lhm_sensors()
                self.assertLess(time.monotonic() - start, 4)
            finally:
                release_response.set()
                server.shutdown()
                thread.join()

    def test_process_selection_does_not_follow_reused_pid(self):
        page = aura_monitor.MonitoringPage()
        row = dict(pid=1234, created=100.25, name="Test process", exe="", cpu=0, mem=0, threads=1)
        page.process_snapshot = [row]
        page.refresh()
        self.assertIsNone(page.selected_identity())
        page.table.selectRow(0)
        self.assertEqual(page.selected_identity(), (1234, 100.25))
        page.process_snapshot = [dict(row, created=100.5)]
        page.refresh()
        self.assertIsNone(page.selected_identity())
        self.assertFalse(page.end_button.isEnabled())

    def test_termination_rechecks_creation_time_after_confirmation(self):
        page = aura_monitor.MonitoringPage()
        page.process_snapshot = [
            dict(pid=1234, created=100.25, name="Test process", exe="", cpu=0, mem=0, threads=1),
        ]
        page.refresh()
        page.table.selectRow(0)
        with patch.object(aura_monitor, "QMessageBox", wraps=QMessageBox) as dialog, \
                patch.object(aura_monitor.psutil, "Process") as process:
            dialog.StandardButton = QMessageBox.StandardButton
            dialog.return_value = MagicMock()
            dialog.return_value.exec.return_value = QMessageBox.StandardButton.Yes
            dialog.information = MagicMock()
            process.return_value.create_time.return_value = 100.5
            page.end_selected()
        process.assert_called_once_with(1234)
        process.return_value.terminate.assert_not_called()
        dialog.information.assert_called_once()

    def test_startup_migrates_legacy_batch_to_direct_command(self):
        registry = MagicMock()
        with TemporaryDirectory() as directory:
            legacy = Path(directory) / "AURA Monitor.bat"
            legacy.touch()
            with patch.object(aura_monitor, "legacy_startup_file", return_value=legacy), \
                    patch.object(sys, "platform", "win32"), \
                    patch.dict(sys.modules, {"winreg": registry}):
                aura_monitor.set_startup(True)
            self.assertFalse(legacy.exists())
        _, name, _, kind, command = registry.SetValueEx.call_args.args
        self.assertEqual(name, aura_monitor.APP_NAME)
        self.assertEqual(kind, registry.REG_SZ)
        self.assertTrue(command.startswith(f'"{sys.executable}" -E '))
        self.assertIn("aura_monitor.py", command)

    def test_unknown_command_is_never_launched(self):
        with patch.object(system_commands.subprocess, "run") as run:
            self.assertEqual(system_commands.run_cmd(["unknown-command"]), "")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
