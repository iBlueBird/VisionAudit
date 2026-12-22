"""CPU-only image quality analysis on an already decoded Pillow image."""

import math
import struct
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager

import cv2
import numpy as np
from PIL import Image

from visionaudit.quality_models import (
    QualityConfig,
    QualityImageResult,
    QualityIssue,
    QualityIssueCode,
    QualityMeasurements,
)


class _NonFinitePixels(ValueError):
    """Floating-point image contains NaN or infinity."""


def _display_geometry(image: Image.Image) -> tuple[int, int, int | None]:
    # Some decoders (e.g. modern Pillow TIFF) already apply the orientation and
    # clear its tag when loading. Read the tag after decoding to avoid double swap.
    try:
        orientation = image.getexif().get(274)
    except (OSError, ValueError, SyntaxError, TypeError, IndexError, struct.error):
        orientation = None
    if type(orientation) is not int or orientation not in range(1, 9):
        orientation = None
    width, height = image.size
    if orientation in (5, 6, 7, 8):
        width, height = height, width
    return width, height, orientation


@contextmanager
def _grayscale(image: Image.Image) -> Iterator[Image.Image]:
    """Convert to 8-bit grayscale; composite transparency over neutral gray (128)."""
    if image.mode == "F" and not np.isfinite(np.asarray(image)).all():
        raise _NonFinitePixels("Non-finite source intensities")

    has_alpha = any(band.upper() == "A" for band in image.getbands())
    if not has_alpha and "transparency" not in image.info and image.mode == "L":
        # Borrow the existing plane; never close the caller's decoded image.
        yield image
        return

    if has_alpha or "transparency" in image.info:
        # Dispose of conversion intermediates BEFORE allocating the Laplacian.
        with ExitStack() as stack:
            source = image
            if image.mode == "RGBa":
                # Pillow's direct RGBa -> LA conversion discards premultiplied alpha.
                source = stack.enter_context(closing(image.convert("RGBA")))
            la = (
                source
                if source.mode == "LA"
                else stack.enter_context(closing(source.convert("LA")))
            )
            lightness = stack.enter_context(closing(la.getchannel("L")))
            alpha = stack.enter_context(closing(la.getchannel("A")))
            background = stack.enter_context(closing(Image.new("L", image.size, 128)))
            gray = Image.composite(lightness, background, alpha)
    else:
        gray = image.convert("L")

    with closing(gray):
        yield gray


def _bounded_metric(value: float, maximum: float) -> float:
    """Reject invalid backend values; clamp only floating point roundoff."""
    tolerance = 1e-9
    if not math.isfinite(value) or not -tolerance <= value <= maximum + tolerance:
        raise ValueError("Invalid grayscale measurement")
    return min(maximum, max(0.0, value))


def measure_quality(image: Image.Image) -> QualityMeasurements:
    """Measure intensity mean/stddev and OpenCV variance of Laplacian."""
    # The symmetric Laplacian and global intensity statistics are invariant to
    # EXIF's right-angle rotations/reflections; only axes need to change.
    with _grayscale(image) as gray:
        pixels = np.asarray(gray, dtype=np.uint8)
        width, height, orientation = _display_geometry(image)
        mean, deviation = cv2.meanStdDev(pixels)
        brightness = _bounded_metric(float(mean[0, 0]), 255.0)
        contrast = _bounded_metric(float(deviation[0, 0]), 127.5)
        # Integer derivatives of 8-bit grayscale fit exactly in a 32-bit float.
        laplacian = cv2.Laplacian(pixels, cv2.CV_32F, ksize=1)
        _, laplacian_deviation = cv2.meanStdDev(laplacian)
        blur_stddev = _bounded_metric(float(laplacian_deviation[0, 0]), 1020.0)
        return QualityMeasurements(
            width=width,
            height=height,
            exif_orientation=orientation,
            blur_variance=blur_stddev**2,
            brightness_mean=brightness,
            contrast_stddev=contrast,
        )


def assess_quality(
    measurements: QualityMeasurements, config: QualityConfig
) -> tuple[QualityIssue, ...]:
    """Return only warnings whose thresholds are crossed, not an overall score."""
    issues: list[QualityIssue] = []

    def below(code: QualityIssueCode, value: float, threshold: float | None) -> None:
        if threshold is not None and value < threshold:
            issues.append(
                QualityIssue(code=code, measured=value, threshold=threshold, comparison="below")
            )

    def above(code: QualityIssueCode, value: float, threshold: float | None) -> None:
        if threshold is not None and value > threshold:
            issues.append(
                QualityIssue(code=code, measured=value, threshold=threshold, comparison="above")
            )

    below(QualityIssueCode.POTENTIAL_BLUR, measurements.blur_variance, config.blur_threshold)
    below(QualityIssueCode.DARK_IMAGE, measurements.brightness_mean, config.dark_threshold)
    above(QualityIssueCode.BRIGHT_IMAGE, measurements.brightness_mean, config.bright_threshold)
    below(QualityIssueCode.LOW_CONTRAST, measurements.contrast_stddev, config.contrast_threshold)
    below(QualityIssueCode.WIDTH_BELOW_MIN, measurements.width, config.min_width)
    below(QualityIssueCode.HEIGHT_BELOW_MIN, measurements.height, config.min_height)
    below(
        QualityIssueCode.ASPECT_RATIO_BELOW_MIN, measurements.aspect_ratio, config.min_aspect_ratio
    )
    above(
        QualityIssueCode.ASPECT_RATIO_ABOVE_MAX, measurements.aspect_ratio, config.max_aspect_ratio
    )
    return tuple(issues)


def analyze_quality(
    image: Image.Image, relative_path: str, config: QualityConfig
) -> QualityImageResult:
    """Analyze one image while preserving its independent readability result."""
    try:
        measurements = measure_quality(image)
        issues = assess_quality(measurements, config)
    except _NonFinitePixels:
        return QualityImageResult(
            relative_path=relative_path, status="failed", error="nonfinite_pixels"
        )
    except MemoryError:
        return QualityImageResult(
            relative_path=relative_path, status="failed", error="resource_limit"
        )
    except Exception:
        # Isolate ordinary per-image quality failures, including unusual Pillow/
        # OpenCV codec errors. The explicit failure is counted in the quality
        # report; it must not invalidate an independently successful decode.
        # Process interrupts (BaseException) are deliberately not caught.
        return QualityImageResult(
            relative_path=relative_path, status="failed", error="analysis_failed"
        )
    return QualityImageResult(
        relative_path=relative_path, status="analyzed", measurements=measurements, issues=issues
    )
