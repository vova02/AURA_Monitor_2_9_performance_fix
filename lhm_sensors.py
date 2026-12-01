"""Read the optional LibreHardwareMonitor endpoint on this computer."""

import json
import re
import unicodedata

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest

SENSOR_URL = "http://127.0.0.1:8085/data.json"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_SENSORS = 1024
MAX_DEPTH = 32
SENSOR_VALUE = re.compile(
    r"[+-]?[0-9]+(?:[.,][0-9]+)?\s*(?:°C|RPM|%|m?W|m?V|m?A|[kMG]?Hz|[KMGT]?i?B(?:/s)?)"
)


def display_text(text):
    """Strip controls, directional overrides and invalid Unicode from external labels."""
    return "".join(char for char in text if unicodedata.category(char) not in {"Cc", "Cf", "Cs"})


def parse_sensors(body):
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("Sensor response is too large")
    try:
        tree = json.loads(body)
    except RecursionError as exc:
        raise ValueError("Sensor response is too deeply nested") from exc
    if not isinstance(tree, (dict, list)):
        raise ValueError("Invalid sensor response")

    rows = []
    remaining_nodes = 8192

    def walk(node, path, depth):
        nonlocal remaining_nodes
        remaining_nodes -= 1
        if depth > MAX_DEPTH or remaining_nodes < 0:
            raise ValueError("Sensor tree exceeds its limits")
        if isinstance(node, list):
            for child in node:
                walk(child, path, depth + 1)
        elif isinstance(node, dict):
            label = node.get("Text")
            if isinstance(label, str):
                label = display_text(label[:160]).strip()
                if label:
                    path = (*path, label)
            value = node.get("Value")
            if path and isinstance(value, str) and len(value) <= 64:
                value = value.strip()
                if SENSOR_VALUE.fullmatch(value):
                    if len(rows) >= MAX_SENSORS:
                        raise ValueError("Too many sensors")
                    rows.append((" / ".join(path), value))
            if node.get("Children") is not None:
                walk(node["Children"], path, depth + 1)

    walk(tree, (), 0)
    return rows


def read_lhm_sensors():
    manager = QNetworkAccessManager()
    manager.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
    request = QNetworkRequest(QUrl(SENSOR_URL))
    request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    request.setRawHeader(b"Accept-Encoding", b"identity")
    reply = manager.get(request)
    reply.setReadBufferSize(64 * 1024)

    body = bytearray()
    rejected = False

    def read_available():
        nonlocal rejected
        remaining = MAX_RESPONSE_BYTES - len(body)
        if reply.bytesAvailable() > remaining:
            rejected = True
            reply.abort()
        else:
            body.extend(bytes(reply.readAll()))

    def check_headers():
        nonlocal rejected
        length = reply.header(QNetworkRequest.KnownHeaders.ContentLengthHeader)
        encodings = [bytes(value).strip().lower() for name, value in reply.rawHeaderPairs()
                     if bytes(name).lower() == b"content-encoding"]
        if (length is not None and length > MAX_RESPONSE_BYTES) or any(
            encoding != b"identity" for encoding in encodings
        ):
            rejected = True
            reply.abort()

    loop = QEventLoop()
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(reply.abort)
    reply.metaDataChanged.connect(check_headers)
    reply.readyRead.connect(read_available)
    reply.finished.connect(loop.quit)
    if not reply.isFinished():
        deadline.start(1500)
        loop.exec()
    deadline.stop()

    status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    if status != 200 or reply.error() != QNetworkReply.NetworkError.NoError:
        raise OSError("Sensor endpoint unavailable")
    check_headers()
    read_available()
    if rejected:
        raise OSError("Sensor response exceeded its limits")
    return parse_sensors(body)
