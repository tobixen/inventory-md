"""Read barcodes from photos.

The image side of barcode handling: decoding a photo, several ways, into the
codes it shows.  The number arithmetic is in :mod:`inventory_md.barcodes`.  It
lives in the package (it used to be in ``scripts/extract_barcodes.py``, which
still re-exports it) so ``inventory-md sync-eans`` can use it.

Needs pyzbar (the ``barcode`` extra, plus the system zbar library); without it
the module still imports, :data:`HAS_BARCODE_DEPS` is False and
:func:`extract_barcodes` raises :class:`RuntimeError`.
"""

from __future__ import annotations

import sys
from pathlib import Path

try:
    from PIL import Image
    from pyzbar.pyzbar import decode

    HAS_BARCODE_DEPS = True
except ImportError:
    # Never sys.exit at import time: that would kill every importer, pytest
    # collection included.  extract_barcodes() raises a clear error instead.
    Image = None
    decode = None
    HAS_BARCODE_DEPS = False


# Decoding the same photo more than once, differently, is how we tell a real
# read from a misdecode.  zbar's own uncertainty threshold is not reachable
# through pyzbar (it only sets ZBAR_CFG_ENABLE), so we corroborate at this
# level instead: rescaling re-quantises the bar widths and autocontrast changes
# the binarisation threshold, so a read that survived a bar-width error at one
# scale is unlikely to reproduce at another.  A code seen in only one variant
# is weak evidence.
DECODE_VARIANTS = ("original", "scale-0.6", "autocontrast")


_VARIANT_SCALE = 0.6


def _decode_variants(image: Image.Image) -> list[tuple[Image.Image, float]]:
    """Return ``(image, scale)`` pairs for the renderings :func:`extract_barcodes` scans.

    ``scale`` maps a coordinate in the variant back to the original image, so
    every read can be located in one shared coordinate system.
    """
    from PIL import ImageOps

    base = ImageOps.exif_transpose(image)
    w, h = base.size
    small = base.resize((max(1, int(w * _VARIANT_SCALE)), max(1, int(h * _VARIANT_SCALE))), Image.LANCZOS)
    return [
        (base, 1.0),
        (small, _VARIANT_SCALE),
        (ImageOps.autocontrast(base.convert("L")), 1.0),
    ]


def extract_barcodes(image_path: Path, corroborate: bool = True) -> list[dict]:
    """
    Extract all barcodes and QR codes from an image.

    Returns list of dicts with: type, data, polygon, bbox, corroboration, variants.

    ``bbox`` is ``(left, top, right, bottom)`` in the original image's
    coordinates — where in the photo the code was read — and ``corroboration``
    is how many of the ``variants`` decode passes produced this exact code.
    ``resolve_candidates`` in ``scripts/extract_barcodes.py`` uses both to pick between conflicting reads.
    With ``corroborate=False`` the image is scanned once (faster, but every code
    then looks equally trustworthy).
    """
    if not HAS_BARCODE_DEPS:
        raise RuntimeError("Barcode scanning requires pyzbar and pillow (pip install pyzbar pillow)")
    try:
        image = Image.open(image_path)
        image.load()
    except Exception as e:
        print(f"Error reading {image_path}: {e}", file=sys.stderr)
        return []

    from PIL import ImageOps

    variants = _decode_variants(image) if corroborate else [(ImageOps.exif_transpose(image), 1.0)]

    # Corroboration counts *variants that agreed*, not decoded occurrences: two
    # copies of the same product in one frame are one variant agreeing twice,
    # and counting them twice would make "3 of 3 decode passes" a lie and break
    # the margin rule that rests on it.
    seen_in: dict[tuple[str, str], set[int]] = {}
    found: dict[tuple[str, str], dict] = {}
    for index, (variant, scale) in enumerate(variants):
        for barcode in decode(variant):
            key = (barcode.type, barcode.data.decode("utf-8"))
            seen_in.setdefault(key, set()).add(index)
            if key in found:
                continue
            # Polygons are reported verbatim only for the original image; a
            # rescaled read still contributes its location, mapped back.
            polygon = None
            bbox = None
            if barcode.polygon:
                xs = [p.x / scale for p in barcode.polygon]
                ys = [p.y / scale for p in barcode.polygon]
                bbox = (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys)))
                if index == 0:
                    polygon = [(p.x, p.y) for p in barcode.polygon]
            found[key] = {
                "type": key[0],  # EAN13, EAN8, UPCA, QRCODE, CODE128, etc.
                "data": key[1],
                "polygon": polygon,
                "bbox": bbox,
            }

    results = []
    for key, entry in found.items():
        entry["corroboration"] = len(seen_in[key])
        entry["variants"] = len(variants)
        results.append(entry)

    return results
