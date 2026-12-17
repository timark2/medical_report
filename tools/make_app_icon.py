"""Генерация иконки приложения MedReport (спрайт: зелёный квадрат с белым плюсом)."""
from PIL import Image, ImageDraw
from pathlib import Path

SIZES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
OUT = Path(r"F:\medical_report\android\app\src\main\res")

BASE = 512
BG = (13, 106, 96, 255)          # цвет интерфейса MedReport
FG = (255, 255, 255, 255)

def rounded(size: int) -> Image.Image:
    img = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([16, 16, BASE - 16, BASE - 16], radius=110, fill=BG)
    # Медицинский плюс: толстые перекладины.
    cx, cy = BASE / 2, BASE / 2
    arm = 56          # половина ширины перекладины
    reach = 130       # длина от центра до края
    d.rectangle([cx - arm, cy - reach, cx + arm, cy + reach], fill=FG)
    d.rectangle([cx - reach, cy - arm, cx + reach, cy + arm], fill=FG)
    return img.resize((size, size), Image.LANCZOS)

for density, size in SIZES.items():
    folder = OUT / f"mipmap-{density}"
    folder.mkdir(parents=True, exist_ok=True)
    rounded(size).save(folder / "ic_launcher.png")
    print("saved", folder / "ic_launcher.png")
