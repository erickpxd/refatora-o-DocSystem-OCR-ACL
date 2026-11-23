"""Optional image preprocessing before Tesseract, Pillow only.

Every step is **off by default**: with the default :class:`QualityConfig` the engine
hands Tesseract exactly the pixels it was given, as before, so turning a flag off
is the rollback. See ADR 0005 for what each step costs and when it pays.

Two images come out of :func:`prepare`:

* ``ocr``: what Tesseract reads. Every enabled step has been applied (a binarized
  or denoised copy reads better but looks worse).
* ``display``: what goes into the searchable PDF. Only the *geometric* steps
  (resolution, deskew) are applied, so colours survive and the invisible text layer
  still lines up with the picture: Tesseract builds that layer by reading the very
  image it is given.

Steps, in order: ``dpi`` (resample to a target resolution, when the file declares
its own), ``deskew`` (projection-profile search of the rotation that makes the text
lines horizontal, within +-10 degrees), ``grayscale``, ``denoise`` (3x3 median),
``binarize`` (Otsu threshold; implies grayscale).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

from PIL import Image
from PIL import ImageFilter

# A flat memory bound for upscaling: a 600 dpi A3 page is ~35 MP.
DEFAULT_RENDER_DPI = 200  # what pdf2image used before this was configurable
MAX_SCALED_PIXELS = 60_000_000
# Deskew works on a reduced copy; the angle is applied to the full image.
_SKEW_WORK_SIDE = 900
_SKEW_RANGE_DEGREES = 10.0
_SKEW_COARSE_STEP = 1.0
_SKEW_FINE_STEP = 0.1
# Below this the correction is noise, and rotating resamples every pixel.
MIN_SKEW_DEGREES = 0.2
_DPI_TOLERANCE = 1.0
# 72 is what many tools write for 'unknown'; below this a declared value is junk.
MIN_PLAUSIBLE_DPI = 70

SUPPORTED_PSM = frozenset({1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13})


@dataclass(frozen=True, slots=True)
class QualityConfig:
    """Everything that can change how a page is read. The defaults are the old behaviour."""

    render_dpi: int = DEFAULT_RENDER_DPI  # PDF pages are rendered at this resolution before OCR
    target_dpi: int = 0  # 0 = leave images at their own resolution
    grayscale: bool = False
    denoise: bool = False
    binarize: bool = False
    deskew: bool = False
    preserve_layout: bool = False  # keep line and paragraph breaks in the text
    psm: int | None = None  # Tesseract page segmentation mode; None = its default (3)

    @property
    def preprocessing(self) -> bool:
        return bool(
            self.target_dpi or self.grayscale or self.denoise or self.binarize or self.deskew
        )

    @property
    def tesseract_config(self) -> str:
        return f"--psm {self.psm}" if self.psm is not None else ""


@dataclass(frozen=True, slots=True)
class Prepared:
    display: Image.Image
    ocr: Image.Image
    steps: tuple[str, ...] = ()
    skew_degrees: float | None = None


def normalize_mode(image: Image.Image) -> Image.Image:
    """``L`` or ``RGB``: the two modes every step below handles (resolution kept)."""
    if image.mode in {"L", "RGB"}:
        return image
    converted = _convert(image)
    if "dpi" in image.info:
        converted.info["dpi"] = image.info["dpi"]
    return converted


def _convert(image: Image.Image) -> Image.Image:
    if image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info:
        rgba = image.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        return flat
    if image.mode in {"I;16", "I;16L", "I;16B", "I"}:
        return image.point(lambda v: v / 256).convert("L")
    return image.convert("L" if image.mode == "1" else "RGB")


def _white(image: Image.Image) -> int | tuple[int, int, int]:
    return 255 if image.mode == "L" else (255, 255, 255)


def _declared_dpi(image: Image.Image) -> float | None:
    dpi = image.info.get("dpi")
    try:
        x = float(dpi[0])  # type: ignore[index]
    except (TypeError, ValueError, IndexError):
        return None
    return x if x > 1 else None


def scale_to_dpi(image: Image.Image, target_dpi: int) -> Image.Image:
    """Resample so the declared resolution becomes ``target_dpi``; unchanged if undeclared."""
    declared = _declared_dpi(image)
    if declared is None or abs(declared - target_dpi) <= _DPI_TOLERANCE:
        return image
    factor = target_dpi / declared
    width, height = round(image.width * factor), round(image.height * factor)
    if width < 1 or height < 1 or width * height > MAX_SCALED_PIXELS:
        return image
    scaled = normalize_mode(image).resize((width, height), Image.Resampling.LANCZOS)
    scaled.info["dpi"] = (target_dpi, target_dpi)
    return scaled


def otsu_threshold(gray: Image.Image) -> int:
    """The threshold that best separates ink from paper (maximum between-class variance)."""
    histogram = gray.histogram()[:256]
    total = sum(histogram)
    weighted = sum(level * count for level, count in enumerate(histogram))
    below_count = below_sum = 0
    best_level, best_variance = 127, -1.0
    for level, count in enumerate(histogram):
        below_count += count
        if below_count == 0:
            continue
        above_count = total - below_count
        if above_count == 0:
            break
        below_sum += level * count
        mean_below = below_sum / below_count
        mean_above = (weighted - below_sum) / above_count
        variance = below_count * above_count * (mean_below - mean_above) ** 2
        if variance > best_variance:
            best_variance, best_level = variance, level
    return best_level


def binarize(gray: Image.Image) -> Image.Image:
    threshold = otsu_threshold(gray)
    return gray.point(lambda v: 255 if v > threshold else 0)


def _row_variance(image: Image.Image, angle: float) -> float:
    rotated = image.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=255)
    rows = rotated.resize((1, rotated.height), Image.Resampling.BOX)
    return float(statistics.pvariance(rows.tobytes()))


def estimate_skew(image: Image.Image) -> float:
    """Degrees to rotate (counter-clockwise, as ``Image.rotate``) to level the text lines.

    Rows of text make the horizontal ink profile peaky, so the correct rotation is the
    one with the largest variance of the row sums. Blank pages and pages without a
    clear winner give 0.
    """
    work = normalize_mode(image).convert("L")
    longest = max(work.size)
    if longest > _SKEW_WORK_SIDE:
        ratio = _SKEW_WORK_SIDE / longest
        work = work.resize(
            (max(1, round(work.width * ratio)), max(1, round(work.height * ratio))),
            Image.Resampling.BOX,
        )
    work = binarize(work)

    def search(centre: float, span: float, step: float) -> tuple[float, float]:
        best_angle, best_score = centre, _row_variance(work, centre)
        count = round(span / step)
        for offset in range(1, count + 1):
            for angle in (centre + offset * step, centre - offset * step):
                score = _row_variance(work, angle)
                if score > best_score:
                    best_angle, best_score = angle, score
        return best_angle, best_score

    baseline = _row_variance(work, 0.0)
    if baseline == 0:
        return 0.0
    coarse, _ = search(0.0, _SKEW_RANGE_DEGREES, _SKEW_COARSE_STEP)
    fine, score = search(coarse, _SKEW_COARSE_STEP, _SKEW_FINE_STEP)
    if abs(fine) < MIN_SKEW_DEGREES or score <= baseline * 1.01:
        return 0.0
    return round(fine, 2)


def rotate(image: Image.Image, degrees: float) -> Image.Image:
    image = normalize_mode(image)
    rotated = image.rotate(
        degrees, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=_white(image)
    )
    if "dpi" in image.info:
        rotated.info["dpi"] = image.info["dpi"]
    return rotated


def declared_dpi(image: Image.Image) -> int | None:
    """The resolution the file declares, rounded; None when absent or implausible."""
    value = _declared_dpi(image)
    return round(value) if value is not None and value >= MIN_PLAUSIBLE_DPI else None


def prepare(image: Image.Image, config: QualityConfig) -> Prepared:
    """Applies the enabled steps; with none enabled returns ``image`` itself, untouched."""
    if not config.preprocessing:
        return Prepared(display=image, ocr=image)

    steps: list[str] = []
    display = image
    skew: float | None = None

    if config.target_dpi:
        scaled = scale_to_dpi(display, config.target_dpi)
        if scaled is not display:
            steps.append("dpi")
            display = scaled
    if config.deskew:
        angle = estimate_skew(display)
        skew = angle
        if angle:
            steps.append("deskew")
            display = rotate(display, angle)

    ocr = display
    if config.grayscale or config.binarize or config.denoise:
        ocr = normalize_mode(ocr).convert("L")
        steps.append("grayscale")
    if config.denoise:
        ocr = ocr.filter(ImageFilter.MedianFilter(3))
        steps.append("denoise")
    if config.binarize:
        ocr = binarize(ocr)
        steps.append("binarize")
    return Prepared(display=display, ocr=ocr, steps=tuple(steps), skew_degrees=skew)
