"""QR-код для скачивания APK MedReport по локальной сети.

Определяет IPv4-адрес компьютера, формирует ссылку
http://<адрес>:8000/app.apk и сохраняет QR-картинку в data/qr/.

Запуск (перед этим запустите run_mobile.bat):

    python tools/make_apk_qr.py           # адрес сервера из config.json
    python tools/make_apk_qr.py 8080      # или укажите порт вручную
"""
from __future__ import annotations

import socket
import sys
from pathlib import Path

import qrcode

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "qr"


def local_ipv4() -> str:
    """IPv4-адрес, который видят другие устройства в локальной сети."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # рассылки нет — маршрутизатор по умолчанию
        ip = s.getsockname()[0]
    finally:
        s.close()
    if not ip:
        raise RuntimeError("IPv4 не определён: проверьте подключение к Wi-Fi")
    return ip


def main() -> None:
    args = sys.argv[1:]
    port = args[0] if args else "8000"
    url = f"http://{local_ipv4()}:{port}/app.apk"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / "MedReport-APK-QR.png"

    img = qrcode.make(url, box_size=10, border=2)
    img.save(str(out))

    print("Ссылка:", url)
    print("QR-код:", out)
    print("Перед сканированием запустите run_mobile.bat на этом компьютере.")


if __name__ == "__main__":
    main()
