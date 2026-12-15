#!/usr/bin/env python3
"""Sync EANs from photos to inventory.

Thin wrapper around ``inventory-md sync-eans`` — the logic now lives in the
``inventory_md.sync_eans`` module so it is shipped, importable and unit-tested.
This wrapper is kept so existing paths keep working.

Usage:
    ./sync_eans_to_inventory.py                    # Dry-run (show what would be added)
    ./sync_eans_to_inventory.py --apply            # Actually update inventory.md
    ./sync_eans_to_inventory.py --container F-01   # Only process specific container

Run ``inventory-md sync-eans --help`` for full documentation.
"""

import sys

from inventory_md.cli import main

if __name__ == "__main__":
    sys.exit(main(["sync-eans", *sys.argv[1:]]))
