from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
SOURCE = ASSETS / "Wolf Telemetry HUD Emblem.png"


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    with Image.open(SOURCE) as source:
        image = source.convert("RGBA")
    image.resize((512, 512), Image.Resampling.LANCZOS).save(ASSETS / "wolf_telemetry.png")
    image.resize((256, 256), Image.Resampling.LANCZOS).save(
        ASSETS / "wolf_telemetry.ico",
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )


if __name__ == "__main__":
    main()