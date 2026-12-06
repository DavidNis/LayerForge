"""Full-resolution flat-color snapping for gradient illustrations.

The earlier preprocessing worked on a 512 px raster (0.39 mm/px at 200 mm),
where a 1.4 mm stroke is ~3.5 px and every rounding step changes its width by
~25%.  This module keeps the source resolution and only snaps colors:

1. edge-preserving smoothing (bilateral) removes JPEG noise and shallow
   gradients without moving stroke edges;
2. every pixel takes the perceptually nearest palette color (CIEDE2000 on
   correctly scaled CIELAB, ``nearest_palette_index``);
3. a majority filter removes speckle and anti-aliasing halos;
4. fragments below a minimum area merge into their dominant neighbor.

No stroke is thickened or re-drawn, so stroke width follows the source.

Color values elsewhere in intake are OpenCV's 8-bit Lab (L* x 255/100, a* + 128,
b* + 128), and every intake threshold (palette merge, flatness residual,
near-duplicate, undrawn-boundary) is in those units.  Only the choice of the
nearest palette color uses CIEDE2000: Euclidean distance in 8-bit Lab weighs
lightness 2.55 times more than hue, so an anti-aliased blend of a light fill and
a dark outline could snap to an unrelated color of the same lightness (measured
on a user illustration, D-V3-072).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from scipy import ndimage


@dataclass(frozen=True)
class FlattenConfig:
    bilateral_diameter: int = 9
    bilateral_sigma_color: float = 24.0
    bilateral_sigma_space: float = 5.0
    majority_window: int = 5
    min_fragment_pixels: int = 40  # ~0.4 mm2 at 0.098 mm/px


def lab8_to_cielab(lab8: np.ndarray) -> np.ndarray:
    """OpenCV 8-bit Lab -> CIELAB (L* 0..100, a*/b* unshifted), float64."""

    lab8 = np.asarray(lab8, np.float64)
    return np.stack([lab8[..., 0] * (100.0 / 255.0), lab8[..., 1] - 128.0, lab8[..., 2] - 128.0], axis=-1)


def ciede2000(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray:
    """CIEDE2000 color difference (kL = kC = kH = 1) between broadcastable (..., 3) CIELAB arrays.

    Sharma, Wu and Dalal (2005), including the hue-mean and hue-difference cases they list."""

    L1, a1, b1 = np.moveaxis(np.asarray(lab1, np.float64), -1, 0)
    L2, a2, b2 = np.moveaxis(np.asarray(lab2, np.float64), -1, 0)
    c_mean = (np.hypot(a1, b1) + np.hypot(a2, b2)) / 2
    g = 0.5 * (1 - np.sqrt(c_mean**7 / (c_mean**7 + 25.0**7)))
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    c1p, c2p = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360
    chroma_zero = c1p * c2p == 0
    dh = h2p - h1p
    dh = np.where(dh > 180, dh - 360, np.where(dh < -180, dh + 360, dh))
    dh = np.where(chroma_zero, 0.0, dh)
    d_l, d_c = L2 - L1, c2p - c1p
    d_h = 2 * np.sqrt(c1p * c2p) * np.sin(np.radians(dh) / 2)
    l_mean, cp_mean = (L1 + L2) / 2, (c1p + c2p) / 2
    h_sum = h1p + h2p
    h_mean = np.where(chroma_zero, h_sum, np.where(np.abs(h1p - h2p) <= 180, h_sum / 2,
                                                   np.where(h_sum < 360, (h_sum + 360) / 2, (h_sum - 360) / 2)))
    t = (1 - 0.17 * np.cos(np.radians(h_mean - 30)) + 0.24 * np.cos(np.radians(2 * h_mean))
         + 0.32 * np.cos(np.radians(3 * h_mean + 6)) - 0.20 * np.cos(np.radians(4 * h_mean - 63)))
    d_theta = 30 * np.exp(-(((h_mean - 275) / 25) ** 2))
    r_c = 2 * np.sqrt(cp_mean**7 / (cp_mean**7 + 25.0**7))
    s_l = 1 + 0.015 * (l_mean - 50) ** 2 / np.sqrt(20 + (l_mean - 50) ** 2)
    s_c = 1 + 0.045 * cp_mean
    s_h = 1 + 0.015 * cp_mean * t
    r_t = -np.sin(np.radians(2 * d_theta)) * r_c
    return np.sqrt((d_l / s_l) ** 2 + (d_c / s_c) ** 2 + (d_h / s_h) ** 2 + r_t * (d_c / s_c) * (d_h / s_h))


def _ciede2000_argmin(lab8: np.ndarray, palette_lab8: np.ndarray, chunk: int = 1 << 16) -> np.ndarray:
    palette = lab8_to_cielab(palette_lab8)
    index = np.empty(len(lab8), np.int32)
    for start in range(0, len(lab8), chunk):
        index[start:start + chunk] = ciede2000(lab8_to_cielab(lab8[start:start + chunk])[:, None], palette[None]).argmin(1)
    return index


def nearest_palette_index(lab8: np.ndarray, palette_lab8: np.ndarray) -> np.ndarray:
    """Index of the CIEDE2000-nearest palette color for each 8-bit Lab row (ties: lowest index).

    Both arguments are OpenCV 8-bit Lab; they are converted to CIELAB before the difference is taken.
    The difference is computed once per distinct color and reused (an image has far fewer distinct
    colors than pixels); the result is identical to computing it per pixel."""

    lab8 = np.asarray(lab8).reshape(-1, 3)
    if not len(lab8):
        return np.empty(0, np.int32)
    colors, inverse = distinct_colors(lab8)
    return _ciede2000_argmin(colors, palette_lab8)[inverse]


def distinct_colors(rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Distinct color rows and, per input row, the index of its distinct color (``colors[inverse] == rows``)."""

    rows = np.asarray(rows).reshape(-1, 3)
    whole = np.rint(rows)
    if len(rows) and np.array_equal(whole, rows) and whole.min() >= 0 and whole.max() <= 255:
        q = whole.astype(np.int32)  # 8-bit values (always, from intake): one integer key per color
        key = (q[:, 0] << 16) | (q[:, 1] << 8) | q[:, 2]
        distinct, inverse = np.unique(key, return_inverse=True)
        colors = np.stack([(distinct >> 16) & 255, (distinct >> 8) & 255, distinct & 255], axis=1).astype(rows.dtype)
    else:
        colors, inverse = np.unique(rows, axis=0, return_inverse=True)
    return colors, inverse.ravel()


def snap_to_palette(rgb: np.ndarray, palette: np.ndarray, config: FlattenConfig = FlattenConfig()) -> np.ndarray:
    smooth = cv2.bilateralFilter(
        rgb, config.bilateral_diameter, config.bilateral_sigma_color, config.bilateral_sigma_space
    )
    lab = cv2.cvtColor(smooth, cv2.COLOR_RGB2LAB)
    palette_lab = cv2.cvtColor(palette[None].astype(np.uint8), cv2.COLOR_RGB2LAB)[0]
    labels = nearest_palette_index(lab.reshape(-1, 3), palette_lab).reshape(lab.shape[:2]).astype(np.uint8)
    labels = majority_filter(labels, len(palette), config.majority_window)
    return merge_small_fragments(labels, config.min_fragment_pixels)


def majority_filter(labels: np.ndarray, count: int, window: int) -> np.ndarray:
    votes = np.stack(
        [cv2.boxFilter((labels == i).astype(np.float32), -1, (window, window)) for i in range(count)]
    )
    return votes.argmax(0).astype(np.uint8)


def merge_small_fragments(labels: np.ndarray, min_pixels: int) -> np.ndarray:
    """Relabel each 4-connected fragment below ``min_pixels`` to its dominant neighbor."""

    labels = labels.copy()
    for color in np.unique(labels):
        components, count = ndimage.label(labels == color)
        if not count:
            continue
        areas = np.bincount(components.ravel())
        for index, region in enumerate(ndimage.find_objects(components), start=1):
            if areas[index] >= min_pixels:
                continue
            y0, y1 = max(region[0].start - 1, 0), region[0].stop + 1
            x0, x1 = max(region[1].start - 1, 0), region[1].stop + 1
            window = labels[y0:y1, x0:x1]
            mask = components[y0:y1, x0:x1] == index
            ring = ndimage.binary_dilation(mask) & ~mask
            neighbors = window[ring]
            if neighbors.size:
                window[mask] = np.bincount(neighbors).argmax()
    return labels


def extract_palette(
    rgb: np.ndarray,
    max_colors: int = 12,
    merge_delta: float = 14.0,
    min_share: float = 0.001,
    config: FlattenConfig = FlattenConfig(),
) -> np.ndarray:
    """Automatic palette: k-means in CIELAB on smoothed, non-edge pixels.

    Edge pixels (anti-aliasing) are excluded so blends between two colors do
    not become palette entries.  Clusters closer than ``merge_delta`` (OpenCV
    8-bit Lab units) are merged; clusters under ``min_share`` of the sampled
    pixels are dropped.
    """

    smooth = cv2.bilateralFilter(
        rgb, config.bilateral_diameter, config.bilateral_sigma_color, config.bilateral_sigma_space
    )
    lab = cv2.cvtColor(smooth, cv2.COLOR_RGB2LAB).astype(np.float32)
    gray = cv2.cvtColor(smooth, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gradient = np.hypot(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    interior = cv2.erode((gradient < 40).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    samples = lab[interior][:: max(1, interior.sum() // 200_000)]
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 50, 0.5)
    _, assignment, centers = cv2.kmeans(samples, max_colors, None, criteria, 4, cv2.KMEANS_PP_CENTERS)
    shares = np.bincount(assignment.ravel(), minlength=max_colors) / len(samples)
    clusters = [(centers[i], shares[i]) for i in np.argsort(-shares) if shares[i] >= min_share]
    merged: list[tuple[np.ndarray, float]] = []
    for center, share in clusters:
        for index, (kept, kept_share) in enumerate(merged):
            if np.linalg.norm(center - kept) < merge_delta:
                total = kept_share + share
                merged[index] = ((kept * kept_share + center * share) / total, total)
                break
        else:
            merged.append((center, share))
    lab_centers = np.clip(np.array([c for c, _ in merged]), 0, 255).astype(np.uint8)
    return cv2.cvtColor(lab_centers[None], cv2.COLOR_LAB2RGB)[0]
