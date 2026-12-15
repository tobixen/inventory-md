"""``inventory-md sync-eans``: add the EANs seen in container photos to inventory.md.

Each directory under ``photos/`` is taken to be the container of the same ID.
Its photos are scanned for barcodes, and every valid EAN/UPC (or ISBN) that the
container does not hold yet according to ``inventory.json`` is looked up in
tingbok and proposed as a new item line.  A dry run by default; with
``apply=True`` the lines are written into the container's section of
``inventory.md``.

Graduated from ``scripts/sync_eans_to_inventory.py``, which is now a thin
wrapper around this command.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from . import additem, photo_barcodes, vocabulary
from .barcodes import is_ean
from .parser import AmbiguousContainerError

IMAGE_PATTERNS = ("*.jpg", "*.jpeg", "*.png", "*.JPG", "*.JPEG", "*.PNG")

# Seconds to wait between two tingbok requests, to go easy on the service.
LOOKUP_DELAY = 0.3


def extract_barcodes_from_directory(photo_dir: Path) -> list[dict]:
    """All distinct barcodes in the photos of *photo_dir*, each with the ``source_file`` it was first seen in."""
    barcodes = []
    seen = set()

    for pattern in IMAGE_PATTERNS:
        for image_path in sorted(photo_dir.glob(pattern)):
            for barcode in photo_barcodes.extract_barcodes(image_path):
                if barcode["data"] not in seen:
                    seen.add(barcode["data"])
                    barcode["source_file"] = str(image_path)
                    barcodes.append(barcode)

    return barcodes


def get_existing_eans(inventory_data: dict, container_id: str) -> set[str]:
    """The EANs the container *container_id* already holds, according to ``inventory.json`` data."""
    eans = set()

    for container in inventory_data.get("containers", []):
        if container.get("id") == container_id:
            for item in container.get("items", []):
                ean = item.get("metadata", {}).get("ean")
                if ean:
                    eans.add(str(ean))

                # Also check raw_text for an EAN: token
                match = re.search(r"EAN:(\d+)", item.get("raw_text", ""))
                if match:
                    eans.add(match.group(1))

    return eans


def format_inventory_line(ean: str, product: dict | None) -> str:
    """The inventory.md line for a newly seen EAN, from tingbok's *product* record if there is one."""
    if product and product.get("name"):
        parts = []
        if product.get("brand"):
            parts.append(product["brand"])
        parts.append(product["name"])
        if product.get("quantity"):
            parts.append(f"({product['quantity']})")
        return f"* tag:food EAN:{ean} {' '.join(parts)}"
    return f"* tag:TODO EAN:{ean} -- unknown product, identify from photo"


class PacedSession:
    """A stand-in HTTP session that pauses :data:`LOOKUP_DELAY` between requests.

    Only requests that reach the network are paced; an answer from the
    client-side cache never gets this far.
    """

    def __init__(self) -> None:
        self._requested = False

    def get(self, url: str, **kwargs):
        import niquests

        if self._requested:
            time.sleep(LOOKUP_DELAY)
        self._requested = True
        return niquests.get(url, **kwargs)


def _lookup(ean: str, tingbok_url: str, session: PacedSession) -> dict | None:
    """Tingbok's record for *ean*, or ``None`` if tingbok does not know it.

    Raises if tingbok gives no answer (unreachable, or niquests missing).
    """
    return vocabulary.lookup_ean_via_tingbok(
        ean,
        tingbok_url,
        session=session,
        cache_dir=vocabulary.default_tingbok_cache_dir(),
        raise_unavailable=True,
    )


def find_additions(
    photos_dir: Path,
    inventory_data: dict,
    *,
    container: str | None = None,
    tingbok_url: str | None = None,
) -> list[tuple[str, str, str]]:
    """``(container_id, line, source_file)`` for each EAN in the photos that its container lacks.

    Only the photo directory named *container* is scanned if given.  Products are
    looked up in tingbok at *tingbok_url*; with ``None``, every new EAN gets a
    ``tag:TODO`` line.  An EAN whose lookup fails is reported on stderr and
    left out, so that an outage does not write known products as ``tag:TODO``;
    a later run picks it up.
    """
    additions = []
    skipped = []
    session = PacedSession()

    for photo_dir in sorted(photos_dir.iterdir()):
        if not photo_dir.is_dir():
            continue
        container_id = photo_dir.name
        if container and container_id != container:
            continue

        print(f"Processing {container_id}...")
        existing_eans = get_existing_eans(inventory_data, container_id)

        for barcode in extract_barcodes_from_directory(photo_dir):
            if not is_ean(barcode["type"], barcode["data"]):
                continue
            ean = barcode["data"]
            if ean in existing_eans:
                print(f"  EAN:{ean} - already in inventory")
                continue

            product = None
            if tingbok_url:
                try:
                    product = _lookup(ean, tingbok_url, session)
                except Exception as e:  # unreachable, DNS, missing niquests
                    print(f"Warning: tingbok lookup failed for {ean}: {e}", file=sys.stderr)
                    print(f"  EAN:{ean} - lookup failed, skipped")
                    skipped.append(ean)
                    continue
            additions.append((container_id, format_inventory_line(ean, product), barcode.get("source_file", "")))

            status = product["name"] if product and product.get("name") else "unknown"
            print(f"  EAN:{ean} - NEW ({status})")

    if skipped:
        print(
            f"Warning: {len(skipped)} EAN(s) skipped because the tingbok lookup failed; run again later to add them",
            file=sys.stderr,
        )
    return additions


def apply_additions(md_path: Path, additions: list[tuple[str, str, str]]) -> None:
    """Write the *additions* into their containers' sections of *md_path*, after each container's own items."""
    lines = md_path.read_text(encoding="utf-8").split("\n")

    by_container: dict[str, list[str]] = {}
    for container_id, line, _source in additions:
        by_container.setdefault(container_id, []).append(line)

    for container_id, new_lines in by_container.items():
        try:
            lines = additem.insert_lines(lines, container_id, new_lines)
        except AmbiguousContainerError as e:
            print(
                f"Warning: container {container_id} is ambiguous in {md_path.name}, nothing added: {e}", file=sys.stderr
            )
            continue
        except ValueError:
            print(f"Warning: Container {container_id} not found in {md_path.name}, nothing added", file=sys.stderr)
            continue
        print(f"  Added {len(new_lines)} item(s) to {container_id}")

    md_path.write_text("\n".join(lines), encoding="utf-8")


def sync_eans_command(
    md_path: Path,
    *,
    apply: bool = False,
    container: str | None = None,
    tingbok_url: str | None = None,
) -> int:
    """Run ``inventory-md sync-eans`` on the inventory *md_path*; returns the exit status.

    The photos and ``inventory.json`` are the ones next to *md_path*.

    *tingbok_url* ``None`` skips the product lookup (``--no-lookup``, or tingbok
    disabled in the configuration).
    """
    photos_dir = md_path.parent / "photos"
    json_path = md_path.parent / "inventory.json"

    if not photo_barcodes.HAS_BARCODE_DEPS:
        print(
            'Error: reading barcodes needs pyzbar and the zbar library: pip install "inventory-md[barcode]"',
            file=sys.stderr,
        )
        return 1
    for path in (photos_dir, md_path):
        if not path.exists():
            print(f"Error: {path} not found", file=sys.stderr)
            return 1
    if not json_path.exists():
        print(f"Error: {json_path} not found. Run: inventory-md parse {md_path}", file=sys.stderr)
        return 1

    inventory_data = json.loads(json_path.read_text(encoding="utf-8"))
    additions = find_additions(photos_dir, inventory_data, container=container, tingbok_url=tingbok_url)

    print()
    print("=" * 60)

    if not additions:
        print("No new EANs found.")
        return 0

    print(f"Found {len(additions)} new EAN(s) to add:")
    print()
    for container_id, line, source in additions:
        print(f"  [{container_id}] {line}")
        if source:
            print(f"           # From: {Path(source).name}")

    if not apply:
        print()
        print(f"Dry-run mode. Use --apply to update {md_path.name}")
        return 0

    print()
    print(f"Updating {md_path}...")
    apply_additions(md_path, additions)
    print()
    print(f"Done. Run 'inventory-md parse {md_path}' to update JSON.")
    return 0
