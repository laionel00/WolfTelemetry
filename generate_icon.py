from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"


def make_icon() -> Image.Image:
    image = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((44, 44, 980, 980), radius=208, fill="#0b1523", outline="#294258", width=24)
    draw.polygon(
        [
            (185, 296), (274, 296), (318, 584), (429, 408), (512, 544),
            (595, 408), (706, 584), (750, 296), (839, 296), (747, 730),
            (678, 730), (595, 585), (512, 744), (429, 585), (346, 730), (277, 730),
        ],
        fill="#43dfaa",
    )
    draw.line([(310, 822), (714, 822)], fill="#ffb14e", width=28)
    draw.line(
        [(350, 822), (415, 758), (470, 795), (530, 700), (584, 758), (645, 680), (696, 728)],
        fill="#ffb14e",
        width=22,
        joint="curve",
    )
    return image


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    image = make_icon()
    image.resize((512, 512), Image.Resampling.LANCZOS).save(ASSETS / "wolf_telemetry.png")
    image.resize((256, 256), Image.Resampling.LANCZOS).save(
        ASSETS / "wolf_telemetry.ico",
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )


if __name__ == "__main__":
    main()