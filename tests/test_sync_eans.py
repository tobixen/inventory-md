"""Tests for ``inventory-md sync-eans`` (module ``inventory_md.sync_eans``).

Barcode decoding and the tingbok lookup are mocked throughout: no photo is
decoded and nothing goes over the network, so these run without pyzbar too.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from inventory_md import cli, photo_barcodes, sync_eans, vocabulary

REAL_LOOKUP = vocabulary.lookup_ean_via_tingbok

SCRIPT = Path(__file__).parent.parent / "scripts" / "sync_eans_to_inventory.py"

KNOWN_EAN = "5941132002140"  # tingbok knows it (in the fake below)
UNKNOWN_EAN = "8680041405983"  # tingbok does not
STOCKED_EAN = "4046882008310"  # already in F-01
OTHER_EAN = "7038010055720"  # photographed in F-02

INVENTORY_MD = """\
# Inventory

## ID:F-01 Freezer

* tag:food EAN:4046882008310 Liros Seastar
* tag:food Peas

### ID:F-01-lost Lost in the freezer

* tag:food Old fish

## ID:F-02 Pantry

* tag:food Rice
"""

INVENTORY_JSON = {
    "containers": [
        {"id": "F-01", "items": [{"metadata": {"ean": STOCKED_EAN}, "raw_text": "Liros Seastar"}]},
        {"id": "F-01-lost", "items": []},
        {"id": "F-02", "items": []},
    ]
}

PHOTOS = {
    "F-01": [KNOWN_EAN, UNKNOWN_EAN, STOCKED_EAN],
    "F-02": [OTHER_EAN],
}


@pytest.fixture
def lookups(monkeypatch):
    """Fake tingbok: records the EANs asked for, knows only KNOWN_EAN and OTHER_EAN."""
    asked: list[str] = []
    products = {
        KNOWN_EAN: {"name": "Vanilla sugar", "brand": "Dr. Oetker", "quantity": "8 g"},
        OTHER_EAN: {"name": "Rice"},
    }

    def fake_lookup(ean, tingbok_url, session=None, cache_dir=None, **kwargs):
        assert tingbok_url == "https://tingbok.invalid"
        asked.append(ean)
        return products.get(ean)

    monkeypatch.setattr(vocabulary, "lookup_ean_via_tingbok", fake_lookup)
    return asked


@pytest.fixture
def inventory(tmp_path, monkeypatch, lookups):
    """An inventory directory with photos of F-01 and F-02, as the current directory."""
    (tmp_path / "inventory.md").write_text(INVENTORY_MD, encoding="utf-8")
    (tmp_path / "inventory.json").write_text(json.dumps(INVENTORY_JSON), encoding="utf-8")
    for container_id in PHOTOS:
        (tmp_path / "photos" / container_id).mkdir(parents=True)
        (tmp_path / "photos" / container_id / "shelf.jpg").write_bytes(b"not decoded")

    def fake_extract(image_path, corroborate=True):
        return [{"type": "EAN13", "data": ean, "polygon": None} for ean in PHOTOS[Path(image_path).parent.name]]

    monkeypatch.setattr(photo_barcodes, "HAS_BARCODE_DEPS", True)
    monkeypatch.setattr(photo_barcodes, "extract_barcodes", fake_extract)
    monkeypatch.setattr(sync_eans, "LOOKUP_DELAY", 0)
    monkeypatch.setenv("INVENTORY_MD_TINGBOK__URL", "https://tingbok.invalid")
    monkeypatch.chdir(tmp_path)
    return tmp_path


class TestSyncEansCommand:
    def test_dry_run_is_the_default(self, inventory, capsys):
        assert cli.main(["sync-eans"]) == 0

        out = capsys.readouterr().out
        assert "[F-01] * tag:food EAN:5941132002140 Dr. Oetker Vanilla sugar (8 g)" in out
        assert "[F-01] * tag:TODO EAN:8680041405983 -- unknown product, identify from photo" in out
        assert "[F-02] * tag:food EAN:7038010055720 Rice" in out
        assert "Dry-run" in out
        assert (inventory / "inventory.md").read_text(encoding="utf-8") == INVENTORY_MD

    def test_stocked_ean_is_not_added(self, inventory, capsys, lookups):
        cli.main(["sync-eans"])

        out = capsys.readouterr().out
        assert f"EAN:{STOCKED_EAN} - already in inventory" in out
        assert STOCKED_EAN not in lookups

    def test_apply_inserts_into_the_container_itself(self, inventory):
        assert cli.main(["sync-eans", "--apply"]) == 0

        lines = (inventory / "inventory.md").read_text(encoding="utf-8").split("\n")
        peas = lines.index("* tag:food Peas")
        # After F-01's own last item, not in its sub-container F-01-lost
        assert lines[peas + 1] == "* tag:food EAN:5941132002140 Dr. Oetker Vanilla sugar (8 g)"
        assert lines[peas + 2] == "* tag:TODO EAN:8680041405983 -- unknown product, identify from photo"
        rice = lines.index("* tag:food Rice")
        assert lines[rice + 1] == "* tag:food EAN:7038010055720 Rice"
        assert lines.index("* tag:food Old fish") > peas + 2

    def test_apply_in_a_flat_list_goes_at_the_end(self, inventory):
        assert cli.main(["sync-eans", "--container", "F-02", "--apply"]) == 0

        lines = (inventory / "inventory.md").read_text(encoding="utf-8").split("\n")
        assert lines[lines.index("* tag:food Rice") + 1] == "* tag:food EAN:7038010055720 Rice"
        assert lines[-2:] == ["* tag:food EAN:7038010055720 Rice", ""]

    def test_apply_before_nested_list_sub_containers(self, inventory):
        md = INVENTORY_MD.replace(
            "* tag:food Rice\n",
            "* tag:food Rice\n* ID:F-02-a Basket\n  * tag:food ID:flour Flour\n",
        )
        (inventory / "inventory.md").write_text(md, encoding="utf-8")

        assert cli.main(["sync-eans", "--container", "F-02", "--apply"]) == 0

        lines = (inventory / "inventory.md").read_text(encoding="utf-8").split("\n")
        added = lines.index("* tag:food EAN:7038010055720 Rice")
        assert lines[added - 1] == "* tag:food Rice"
        assert lines[added + 1] == "* ID:F-02-a Basket"

    def test_failed_lookup_is_reported_and_the_ean_skipped(self, inventory, monkeypatch, capsys):
        """An outage must not turn known products into tag:TODO lines; a later run picks them up."""

        def fetch(ean, tingbok_url, session=None):
            if ean == KNOWN_EAN:
                raise vocabulary.TingbokUnavailableError("connection refused")
            return None

        monkeypatch.setattr(vocabulary, "lookup_ean_via_tingbok", REAL_LOOKUP)
        monkeypatch.setattr(vocabulary, "fetch_ean_from_tingbok", fetch)
        monkeypatch.setattr(vocabulary, "default_tingbok_cache_dir", lambda: inventory / "cache")

        assert cli.main(["sync-eans", "--container", "F-01", "--apply"]) == 0

        err = capsys.readouterr().err
        assert f"tingbok lookup failed for {KNOWN_EAN}" in err
        assert "skipped" in err
        text = (inventory / "inventory.md").read_text(encoding="utf-8")
        assert KNOWN_EAN not in text
        assert f"EAN:{UNKNOWN_EAN} -- unknown product" in text, "tingbok answered for this one: it does not know it"

    def test_configured_inventory_file_of_another_name(self, inventory, tmp_path_factory, monkeypatch):
        (inventory / "inventory.md").rename(inventory / "boat.md")
        monkeypatch.setenv("INVENTORY_MD_INVENTORY_FILE", str(inventory / "boat.md"))
        monkeypatch.chdir(tmp_path_factory.mktemp("elsewhere"))

        assert cli.main(["sync-eans", "--apply"]) == 0
        assert KNOWN_EAN in (inventory / "boat.md").read_text(encoding="utf-8")
        assert not (inventory / "inventory.md").exists()

    def test_ambiguous_container_is_its_own_error_on_stderr(self, inventory, monkeypatch, capsys):
        monkeypatch.setitem(PHOTOS, "F", [KNOWN_EAN])
        (inventory / "photos" / "F").mkdir()
        (inventory / "photos" / "F" / "x.jpg").write_bytes(b"")

        assert cli.main(["sync-eans", "--container", "F", "--apply"]) == 0
        captured = capsys.readouterr()
        assert "ambiguous" in captured.err.lower()
        assert "not found" not in captured.out + captured.err

    def test_container_limits_the_scan(self, inventory, capsys, lookups):
        assert cli.main(["sync-eans", "--container", "F-02", "--apply"]) == 0

        assert lookups == [OTHER_EAN]
        text = (inventory / "inventory.md").read_text(encoding="utf-8")
        assert KNOWN_EAN not in text
        assert f"EAN:{OTHER_EAN}" in text

    def test_no_lookup_skips_tingbok(self, inventory, capsys, lookups):
        assert cli.main(["sync-eans", "--no-lookup"]) == 0

        assert lookups == []
        assert "[F-01] * tag:TODO EAN:5941132002140" in capsys.readouterr().out

    def test_tingbok_disabled_in_config_skips_lookup(self, inventory, monkeypatch, lookups):
        monkeypatch.setenv("INVENTORY_MD_TINGBOK__URL", "false")

        assert cli.main(["sync-eans"]) == 0
        assert lookups == []

    def test_directory_option(self, inventory, tmp_path_factory, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path_factory.mktemp("elsewhere"))

        assert cli.main(["sync-eans", "-d", str(inventory), "--apply"]) == 0
        assert KNOWN_EAN in (inventory / "inventory.md").read_text(encoding="utf-8")

    def test_nothing_new(self, inventory, capsys):
        data = json.loads((inventory / "inventory.json").read_text())
        data["containers"][0]["items"] += [
            {"metadata": {"ean": KNOWN_EAN}},
            {"raw_text": f"EAN:{UNKNOWN_EAN} -- unknown"},
        ]
        data["containers"][2]["items"] = [{"metadata": {"ean": OTHER_EAN}}]
        (inventory / "inventory.json").write_text(json.dumps(data))

        assert cli.main(["sync-eans"]) == 0
        assert "No new EANs found." in capsys.readouterr().out

    def test_missing_photos_dir_is_an_error(self, inventory, capsys):
        (inventory / "photos" / "F-01" / "shelf.jpg").unlink()
        (inventory / "photos" / "F-02" / "shelf.jpg").unlink()
        (inventory / "photos" / "F-01").rmdir()
        (inventory / "photos" / "F-02").rmdir()
        (inventory / "photos").rmdir()

        assert cli.main(["sync-eans"]) == 1
        assert "photos" in capsys.readouterr().err

    def test_missing_inventory_json_is_an_error(self, inventory, capsys):
        (inventory / "inventory.json").unlink()

        assert cli.main(["sync-eans"]) == 1
        assert "inventory-md parse" in capsys.readouterr().err

    def test_without_barcode_deps(self, inventory, monkeypatch, capsys):
        monkeypatch.setattr(photo_barcodes, "HAS_BARCODE_DEPS", False)

        assert cli.main(["sync-eans"]) == 1
        assert "pyzbar" in capsys.readouterr().err

    def test_unknown_container_heading_is_a_warning(self, inventory, capsys):
        (inventory / "inventory.md").write_text(INVENTORY_MD.replace("## ID:F-02 Pantry", "## Pantry"))

        assert cli.main(["sync-eans", "--apply"]) == 0
        assert "Container F-02 not found" in capsys.readouterr().err
        assert KNOWN_EAN in (inventory / "inventory.md").read_text(encoding="utf-8")


class TestScriptShim:
    def test_script_runs_the_subcommand(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True)

        assert result.returncode == 0, result.stderr
        assert "sync-eans" in result.stdout
        assert "--apply" in result.stdout


class TestExtractBarcodesFromDirectory:
    """extract_barcodes_from_directory must delegate to photo_barcodes.extract_barcodes."""

    def test_uses_the_package_extractor(self, tmp_path, monkeypatch):
        fake_barcode = {"type": "EAN13", "data": "5700000000000", "polygon": None}
        (tmp_path / "a.jpg").write_bytes(b"fake")
        (tmp_path / "b.png").write_bytes(b"fake")
        calls = []
        monkeypatch.setattr(photo_barcodes, "extract_barcodes", lambda p: calls.append(p) or [dict(fake_barcode)])

        result = sync_eans.extract_barcodes_from_directory(tmp_path)

        assert len(calls) == 2
        assert len(result) == 1, "the same code in two photos is one barcode"
        assert result[0]["data"] == "5700000000000"
        assert result[0]["source_file"].endswith((".jpg", ".png"))


class TestGetExistingEans:
    def test_finds_ean_from_metadata(self):
        data = {"containers": [{"id": "BOX1", "items": [{"metadata": {"ean": "1234567890123"}}]}]}
        assert "1234567890123" in sync_eans.get_existing_eans(data, "BOX1")

    def test_finds_ean_from_raw_text(self):
        data = {"containers": [{"id": "BOX1", "items": [{"raw_text": "EAN:9876543210987 some item", "metadata": {}}]}]}
        assert "9876543210987" in sync_eans.get_existing_eans(data, "BOX1")

    def test_other_containers_do_not_count(self):
        data = {"containers": [{"id": "BOX2", "items": [{"metadata": {"ean": "1234567890123"}}]}]}
        assert sync_eans.get_existing_eans(data, "BOX1") == set()


class TestFormatInventoryLine:
    def test_known_product(self):
        product = {"brand": "Dr. Oetker", "name": "Vanilla sugar", "quantity": "8 g"}
        assert (
            sync_eans.format_inventory_line(KNOWN_EAN, product)
            == "* tag:food EAN:5941132002140 Dr. Oetker Vanilla sugar (8 g)"
        )

    def test_unknown_product(self):
        assert sync_eans.format_inventory_line(UNKNOWN_EAN, None) == (
            "* tag:TODO EAN:8680041405983 -- unknown product, identify from photo"
        )


class TestPacedSession:
    def test_sleeps_only_between_network_requests(self, tmp_path, monkeypatch):
        import niquests

        class NotFound:
            status_code = 404

        requested = []
        monkeypatch.setattr(niquests, "get", lambda url, **kw: requested.append(url) or NotFound())
        sleeps = []
        monkeypatch.setattr(sync_eans.time, "sleep", sleeps.append)
        vocabulary._cache_write(tmp_path / f"{KNOWN_EAN}.json", data={"name": "Vanilla sugar"})
        session = sync_eans.PacedSession()

        for ean in (KNOWN_EAN, UNKNOWN_EAN, OTHER_EAN, KNOWN_EAN):
            REAL_LOOKUP(ean, "https://tingbok.invalid", session=session, cache_dir=tmp_path)

        assert len(requested) == 2, "the cached EAN never reaches the network"
        assert sleeps == [sync_eans.LOOKUP_DELAY], "one pause, between the two real requests"
