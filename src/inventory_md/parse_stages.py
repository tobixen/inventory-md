"""The stages of ``inventory-md parse``.

``parse`` does far more than parse: it writes ``inventory.json``, photo
listings and the photo registry, builds ``vocabulary.json`` with help from
tingbok, looks up EANs, pushes EAN observations back to tingbok and writes the
shopping list.  :func:`inventory_md.cli.parse_command` runs these stages in
order; each is a function here so it can be tested on its own.

Network access is confined to the stages that take a ``session``.  Pass a
:class:`inventory_md.vocabulary.OfflineSession` (see :func:`open_tingbok_session`)
and they answer from the client-side cache and the in-process tingbok only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from . import parser, shopping_list, vocabulary

if TYPE_CHECKING:
    import niquests

    from .vocabulary import Concept

    Session = niquests.Session | vocabulary.OfflineSession


def parse_price_tag(price_str: str | None, shop: str | None = None) -> dict | None:
    """Parse an inventory ``price:`` tag value into a PriceObservation dict.

    Handles format ``CURRENCY:VALUE/UNIT`` (e.g. ``EUR:0.78/piece``).
    Returns ``None`` if the string cannot be parsed.
    """
    if not price_str:
        return None
    try:
        currency, rest = price_str.split(":", 1)
        if "/" in rest:
            value_str, unit = rest.rsplit("/", 1)
        else:
            value_str, unit = rest, "pcs"
        return {
            "currency": currency.upper(),
            "price": float(value_str),
            "unit": unit,
            "shop": shop or None,
        }
    except (ValueError, AttributeError):
        return None


# =============================================================================
# Local stages: markdown in, files out
# =============================================================================


def add_container_ids(md_file: Path, skip_sections: list[str]) -> None:
    """Give every container header an ``ID:`` prefix, renaming duplicates."""
    print("🔍 Checking for duplicate container IDs...")
    changes, duplicates = parser.add_container_id_prefixes(md_file, skip_sections=skip_sections)

    if duplicates:
        print("⚠️  Found duplicate container IDs:")
        for orig_id, new_ids in duplicates.items():
            print(f"   {orig_id} → {', '.join(new_ids)}")

    if changes > 0:
        print(f"✏️  Added ID: prefix to {changes} container headers")
    else:
        print("✅ All container headers already have ID: prefix")


def parse_and_validate(md_file: Path) -> dict[str, Any]:
    """Parse *md_file*, print counts and validation issues, return the data."""
    print(f"\n🔄 Parsing {md_file}...")
    data = parser.parse_inventory(md_file)

    print(f"✅ Found {len(data['containers'])} containers")

    total_images = sum(len(container["images"]) for container in data["containers"])
    total_items = sum(len(container["items"]) for container in data["containers"])
    items_with_id = sum(1 for container in data["containers"] for item in container["items"] if item.get("id"))
    items_with_parent = sum(1 for container in data["containers"] for item in container["items"] if item.get("parent"))

    print(f"✅ Found {total_images} images and {total_items} items")
    print(f"   - {items_with_id} items with explicit IDs")
    print(f"   - {items_with_parent} items with parent references")

    print("\n🔍 Validating inventory...")
    issues = parser.validate_inventory(data)

    if issues:
        print(f"\n⚠️  Found {len(issues)} issue(s):")
        for issue in issues[:20]:  # Limit to first 20
            print(f"   {issue}")
        if len(issues) > 20:
            print(f"   ... and {len(issues) - 20} more")
    else:
        print("✅ No validation issues found!")

    return data


def write_inventory_json(data: dict[str, Any], output: Path, lang: str | None) -> None:
    """Write ``inventory.json``, recording *lang* unless it is the default."""
    if lang and lang != "en":
        data["lang"] = lang
    parser.save_json(data, output)
    print(f"\n✅ Success! {output} has been updated.")


def write_photo_outputs(directory: Path) -> None:
    """Write the photo directory listings and, if there is one, ``photo-registry.json``."""
    print("\n📸 Generating photo directory listings...")
    _containers_processed, files_created = parser.generate_photo_listings(directory)
    if files_created > 0:
        print(f"✅ Created {files_created} photo listing(s) in photo-listings/")
    else:
        print("   No photos found (photo-listings/ not updated)")

    photo_registry_md = directory / "photo-registry.md"
    if photo_registry_md.exists():
        from . import photo_registry

        print("\n📷 Parsing photo registry...")
        registry_data = photo_registry.parse_photo_registry(photo_registry_md)
        registry_output = directory / "photo-registry.json"
        registry_output.write_text(json.dumps(registry_data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"✅ Found {len(registry_data['photos'])} photos mapped to {len(registry_data['items'])} items")
        print(f"   Saved to {registry_output}")


def write_shopping_list(
    wanted_items: Path, inventory_json: Path, directory: Path, include_dated: bool, lang: str | None
) -> None:
    """Write ``shopping-list.md`` from *wanted_items* and the inventory just written."""
    wanted_path = Path(wanted_items).resolve()
    if not wanted_path.exists():
        print(f"\n⚠️  wanted-items file not found: {wanted_path}")
        return
    output_shopping = directory / "shopping-list.md"
    result = shopping_list.generate_shopping_list(
        wanted_path, inventory_json, include_dated=include_dated, lang=lang or "en"
    )
    output_shopping.write_text(result, encoding="utf-8")
    dated_note = " (including dated files)" if include_dated else ""
    print(f"\n🛒 Generated {output_shopping}{dated_note}")


# =============================================================================
# Category vocabulary
# =============================================================================


def open_tingbok_session(tingbok_url: str | None, offline: bool) -> Session | None:
    """The session every tingbok call of one parse shares.

    ``None`` without a tingbok; an :class:`~inventory_md.vocabulary.OfflineSession`
    when *offline*; otherwise one multiplexed ``niquests.Session``.  The caller
    closes it.
    """
    if not tingbok_url:
        return None
    if offline:
        return vocabulary.OfflineSession()
    import niquests

    return niquests.Session(multiplexed=True)


def collect_category_labels(data: dict[str, Any], wanted_items: Path | None) -> list[str]:
    """Every category label the inventory and the wanted-items file use, sorted.

    Wanted-items labels are included so the resolve endpoint can express
    relationships between inventory items and desired categories (e.g.
    "olive-oil" broader "cooking-oil" when both are in the request).
    """
    labels = {
        cat
        for container in data.get("containers", [])
        for item in container.get("items", [])
        for cat in item.get("metadata", {}).get("categories", [])
    }
    if wanted_items:
        wanted_path = Path(wanted_items).resolve()
        if wanted_path.exists():
            sections = shopping_list.parse_wanted_items(wanted_path.read_text(encoding="utf-8"))
            labels.update(item.tag for section in sections for item in section.items)
    return sorted(labels)


def load_category_vocabulary(
    labels: list[str], tingbok_url: str | None, lang: str, session: Session | None
) -> dict[str, Concept]:
    """Tingbok's concepts for *labels*, or as much of them as can be had.

    Prefers the tailored batch-resolve endpoint (one round-trip, ancestors
    included) and falls back to the full vocabulary download.  Never raises
    for an unreachable tingbok: an inventory is routinely parsed without one,
    and the result is then empty.
    """
    if not tingbok_url:
        return {}
    if labels:
        try:
            global_vocab = vocabulary.resolve_vocabulary_from_tingbok(labels, tingbok_url, lang=lang, session=session)
        except vocabulary.TingbokUnavailableError:
            pass
        else:
            tingbok_concepts = sum(1 for c in global_vocab.values() if c.source == "tingbok")
            print(f"   Resolved {len(labels)} label(s) → {len(global_vocab)} concepts from tingbok")
            if tingbok_concepts < len(global_vocab):
                print(f"   ({len(global_vocab) - tingbok_concepts} local stubs for unrecognised labels)")
            return global_vocab
    global_vocab = vocabulary.load_global_vocabulary(tingbok_url=tingbok_url, skip_cwd=True, session=session)
    if not has_tingbok_concepts(global_vocab):
        print("   tingbok unavailable; using the local vocabulary only")
    elif global_vocab:
        fallback = " (fallback)" if labels else ""
        print(f"   Loaded {len(global_vocab)} concepts from global vocabulary{fallback}")
    return global_vocab


def has_tingbok_concepts(vocab: dict[str, Concept]) -> bool:
    """Whether any concept in *vocab* came from tingbok (served or in-process)."""
    return any(c.source == "tingbok" for c in vocab.values())


def load_local_vocabulary(directory: Path) -> dict[str, Concept]:
    """The inventory's own ``local-vocabulary.yaml`` (or ``.json``), if any."""
    for name in ("local-vocabulary.yaml", "local-vocabulary.json"):
        path = directory / name
        if path.exists():
            local_vocab = vocabulary.load_local_vocabulary(path)
            print(f"   Loaded {len(local_vocab)} concepts from {name}")
            return local_vocab
    return {}


def enrich_ean_categories(
    vocab: dict[str, Concept],
    global_vocab: dict[str, Concept],
    ean_category_labels: list[str],
    tingbok_url: str,
    session: Session | None,
    cache_dir: Path | None,
    verbose: bool = False,
) -> dict[str, list[str]] | None:
    """Add EAN-derived categories missing from *vocab*, in place, via tingbok's lookup.

    Inventory categories were already resolved in one batch; only labels that
    came from EAN lookups need this.  Returns the category mappings, if any.
    """
    to_enrich = [label for label in ean_category_labels if label not in vocab or vocab[label].source == "inventory"]
    if not to_enrich:
        return None
    resolved, category_mappings = vocabulary.enrich_categories_via_lookup(
        to_enrich, tingbok_url, session=session, cache_dir=cache_dir, verbose=verbose
    )
    if resolved:
        vocab.update(resolved)
        for cid, c in global_vocab.items():
            existing = vocab.get(cid)
            if existing is not None and existing.source == "inventory":
                vocab[cid] = c
        print(f"   Enriched {len(resolved)} EAN-derived categories via tingbok lookup")
    return category_mappings


def write_vocabulary(
    vocab: dict[str, Concept],
    category_mappings: dict[str, list[str]] | None,
    category_counts: dict[str, int],
    directory: Path,
) -> None:
    """Write ``vocabulary.json`` for the category browser."""
    if not vocab:
        print("   No categories found in inventory")
        return
    vocab_output = directory / "vocabulary.json"
    vocabulary.save_vocabulary_json(vocab, vocab_output, category_mappings)
    mode_info = " (hierarchy mode)" if category_mappings else ""
    print(f"✅ Generated {vocab_output} with {len(vocab)} categories{mode_info}")
    if category_mappings:
        sample = list(category_mappings.items())[:3]
        for label, paths in sample:
            print(f"   {label} → {paths[0] if paths else '?'}")
        if len(category_mappings) > 3:
            print(f"   ... and {len(category_mappings) - 3} more mappings")
    elif category_counts:
        top_categories = sorted(category_counts.items(), key=lambda x: -x[1])[:5]
        print(f"   Top categories: {', '.join(f'{c}({n})' for c, n in top_categories)}")


# =============================================================================
# EANs
# =============================================================================


class EanObservation(NamedTuple):
    """What the inventory has observed about one EAN, as tingbok takes it."""

    categories: list[str]
    name: str | None
    quantity: str | None
    prices: list[dict]


def collect_eans(data: dict[str, Any]) -> dict[str, dict]:
    """The inventory's items with an EAN, keyed by EAN (the last item wins)."""
    return {
        item["metadata"]["ean"]: item
        for container in data["containers"]
        for item in container["items"]
        if item.get("metadata", {}).get("ean")
    }


def ean_observation(item: dict) -> EanObservation:
    """The observation *item* makes about its product.

    An estimated price or amount is a guess, not an observation, and is left out.
    """
    meta = item.get("metadata", {})
    quantity: str | None = None
    if not (meta.get("mass_inferred") or meta.get("volume_inferred")):
        quantity = meta.get("mass") or meta.get("volume") or None
    price = None if meta.get("price_inferred") else parse_price_tag(meta.get("price"))
    return EanObservation(
        categories=meta.get("categories") or [],
        name=item.get("name") or None,
        quantity=quantity,
        prices=[price] if price else [],
    )


def lookup_eans(
    eans: dict[str, dict],
    tingbok_url: str,
    session: Session | None,
    cache_dir: Path | None,
    verbose: bool = False,
) -> tuple[dict[str, dict | None], list[str]]:
    """Look each EAN up via tingbok.

    Offline (an :class:`~inventory_md.vocabulary.OfflineSession`) the answers
    come from the client-side cache only, whatever their age.

    Returns the product found for each EAN (``None`` for a miss) and the most
    specific category of every product that has one, for hierarchy resolution.
    """
    products: dict[str, dict | None] = {}
    category_labels: list[str] = []
    miss = "not in the cache" if isinstance(session, vocabulary.OfflineSession) else "not found in tingbok"
    for ean in eans:
        product = vocabulary.lookup_ean_via_tingbok(ean, tingbok_url, session=session, cache_dir=cache_dir)
        products[ean] = product
        if not product:
            if verbose:
                print(f"   EAN:{ean} → {miss}")
            continue
        name = product.get("name") or "(unknown name)"
        brand = product.get("brand") or ""
        cats = product.get("categories") or []
        desc = f"{brand} {name}".strip() if brand else name
        if cats:
            category_labels.append(cats[-1])
            if verbose:
                print(f"   EAN:{ean} → {desc} (category: {cats[-1]})")
        elif verbose:
            print(f"   EAN:{ean} → {desc} (no category)")
    return products, category_labels


def push_ean_observations(
    eans: dict[str, dict],
    products: dict[str, dict | None],
    tingbok_url: str,
    session: Session | None,
    cache_dir: Path | None,
) -> tuple[int, int, int]:
    """PUT each EAN's observation to tingbok unless *products* already reflects it.

    Returns the number pushed, failed and skipped as already up to date.
    """
    reported = failed = skipped = 0
    for ean, item in eans.items():
        obs = ean_observation(item)
        if not vocabulary.ean_observation_needed(products.get(ean), obs.categories, obs.name, obs.quantity, obs.prices):
            skipped += 1
            continue
        ok = vocabulary.report_ean_to_tingbok(
            ean,
            obs.categories,
            obs.name,
            tingbok_url,
            session=session,
            quantity=obs.quantity,
            prices=obs.prices,
            cache_dir=cache_dir,
        )
        if ok is False:
            failed += 1
        elif ok:
            reported += 1
    return reported, failed, skipped
