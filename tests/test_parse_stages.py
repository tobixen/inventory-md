"""Tests for the stages of ``inventory-md parse`` and for its ``--offline`` mode."""

from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from inventory_md import cli, parse_stages, parser, tingbok_embedded, vocabulary

TINGBOK = "https://tingbok.invalid"


@pytest.fixture
def no_network(monkeypatch):
    """Record (and refuse) every attempt to resolve a host or open a connection."""
    attempts: list[tuple[str, tuple, dict]] = []

    def refuser(name: str):
        def refuse(*args, **kwargs):
            attempts.append((name, args, kwargs))
            raise OSError("network access in a test that promised none")

        return refuse

    monkeypatch.setattr(socket, "getaddrinfo", refuser("getaddrinfo"))
    monkeypatch.setattr(socket, "create_connection", refuser("create_connection"))
    monkeypatch.setattr(socket.socket, "connect", refuser("connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", refuser("connect_ex"))
    return attempts


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """A private $HOME, so the client-side tingbok cache is the test's own."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


def _write_expired(path: Path, **fields) -> None:
    """A cache entry from 2000, far older than any TTL."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"cached_at": "2000-01-01T00:00:00+00:00", **fields}), encoding="utf-8")


def _data(*items: dict) -> dict:
    return {"containers": [{"id": "Box1", "images": [], "items": list(items)}]}


def _item(name: str, **metadata) -> dict:
    return {"id": None, "name": name, "metadata": metadata}


class TestCollectCategoryLabels:
    def test_inventory_and_wanted_labels_deduplicated(self, tmp_path) -> None:
        wanted = tmp_path / "wanted-items.md"
        wanted.write_text("## Oils\n\n* category:cooking-oil - Cooking oil target:qty:1\n")
        data = _data(
            _item("Olive oil", categories=["olive-oil"]),
            _item("More olive oil", categories=["olive-oil", "cooking-oil"]),
        )

        assert parse_stages.collect_category_labels(data, wanted) == ["cooking-oil", "olive-oil"]

    def test_missing_wanted_file_is_ignored(self, tmp_path) -> None:
        data = _data(_item("Cumin", categories=["food/spices/cumin"]))

        assert parse_stages.collect_category_labels(data, tmp_path / "nope.md") == ["food/spices/cumin"]
        assert parse_stages.collect_category_labels(data, None) == ["food/spices/cumin"]


class TestEanObservation:
    def test_collect_eans_keys_items_by_ean(self) -> None:
        caviar = _item("Kalles Kaviar", ean="7310865004703")
        data = _data(caviar, _item("No barcode"))

        assert parse_stages.collect_eans(data) == {"7310865004703": caviar}

    def test_estimates_are_not_observations(self) -> None:
        item = _item(
            "Kalles Kaviar",
            ean="7310865004703",
            categories=["spreads"],
            mass="300g",
            mass_inferred=True,
        )

        obs = parse_stages.ean_observation(item)

        assert obs.categories == ["spreads"]
        assert obs.name == "Kalles Kaviar"
        assert obs.quantity is None

    @pytest.mark.parametrize(
        ("amount", "quantity"),
        [
            ({"mass_g": 200.0}, "200g"),
            ({"mass_g": 1500.0}, "1.5kg"),
            ({"mass_g": 12345.678}, "12345.678g"),
            ({"mass_g": 1234567.0}, "1234.567kg"),
            ({"mass_g": 10.0}, "10g"),
            ({"mass_g": 1000 / 3}, None),
            ({"volume_l": 0.5}, "500ml"),
            ({"volume_l": 1.5}, "1.5l"),
            ({"mass": "2lb"}, None),
            ({"mass_g": 100.0, "mass_averaged": True}, None),
            ({"volume_l": 0.5, "volume_averaged": True}, None),
            ({"mass": "600g/3"}, None),
        ],
    )
    def test_quantity_is_one_packs_size_or_nothing(self, amount, quantity) -> None:
        """tingbok's quantity is one pack's size: the parsed per-unit amount when exact, never a raw total/count."""
        item = _item("Egg noodles", ean="4335619053588", **amount)

        assert parse_stages.ean_observation(item).quantity == quantity


class TestOfflineSession:
    @pytest.mark.parametrize("method", ["get", "post", "put"])
    def test_every_request_is_refused_without_touching_the_network(self, method, no_network) -> None:
        session = vocabulary.OfflineSession()

        with pytest.raises(vocabulary.NetworkDisabledError):
            getattr(session, method)(f"{TINGBOK}/api/ean/123", timeout=5.0)

        session.close()
        assert no_network == []

    def test_open_session(self) -> None:
        assert parse_stages.open_tingbok_session(None, offline=False) is None
        assert isinstance(parse_stages.open_tingbok_session(TINGBOK, offline=True), vocabulary.OfflineSession)
        online = parse_stages.open_tingbok_session(TINGBOK, offline=False)
        try:
            assert online is not None
            assert not isinstance(online, vocabulary.OfflineSession)
        finally:
            online.close()


class TestLoadCategoryVocabulary:
    def test_unreachable_tingbok_without_embedded_package_is_not_fatal(self, no_network, home) -> None:
        """Neither the resolve nor the full-vocabulary fallback answering must not abort the parse."""
        vocab = parse_stages.load_category_vocabulary(
            ["food/spices/cumin"], TINGBOK, lang="en", session=vocabulary.OfflineSession()
        )

        assert vocab == {}
        assert no_network == []

    def test_no_tingbok_no_vocabulary(self, no_network) -> None:
        assert parse_stages.load_category_vocabulary(["x"], None, lang="en", session=None) == {}


class TestLookupEans:
    def test_offline_lookup_answers_from_cache_only(self, tmp_path, no_network) -> None:
        cache = tmp_path / "cache"
        product = {"ean": "7310865004703", "name": "Kalles Kaviar", "categories": ["spreads", "caviar-spreads"]}
        vocabulary._cache_write(cache / "7310865004703.json", data=product)
        eans = {
            "7310865004703": _item("Kalles Kaviar", ean="7310865004703"),
            "7021110120016": _item("Uncached", ean="7021110120016"),
        }

        products, category_labels = parse_stages.lookup_eans(
            eans, TINGBOK, session=vocabulary.OfflineSession(), cache_dir=cache
        )

        assert products == {"7310865004703": product, "7021110120016": None}
        assert category_labels == ["caviar-spreads"]
        assert no_network == []
        # An offline miss must not be cached as "tingbok does not know this EAN"
        assert not (cache / "7021110120016.json").exists()

    def test_offline_lookup_ignores_cache_age(self, tmp_path, no_network) -> None:
        """Offline, an expired entry is still the best answer there is."""
        cache = tmp_path / "cache"
        product = {"ean": "7310865004703", "name": "Kalles Kaviar", "categories": ["spreads"]}
        _write_expired(cache / "7310865004703.json", data=product)
        eans = {"7310865004703": _item("Kalles Kaviar", ean="7310865004703")}

        products, _labels = parse_stages.lookup_eans(
            eans, TINGBOK, session=vocabulary.OfflineSession(), cache_dir=cache
        )

        assert products == {"7310865004703": product}
        assert no_network == []

    def test_offline_miss_is_not_called_unknown_to_tingbok(self, tmp_path, no_network, capsys) -> None:
        eans = {"7021110120016": _item("Uncached", ean="7021110120016")}

        parse_stages.lookup_eans(
            eans, TINGBOK, session=vocabulary.OfflineSession(), cache_dir=tmp_path / "cache", verbose=True
        )

        out = capsys.readouterr().out
        assert "not found in tingbok" not in out
        assert "EAN:7021110120016 → not in the cache" in out


class TestEnrichOffline:
    def test_offline_enrichment_ignores_cache_age(self, tmp_path, no_network) -> None:
        cache = tmp_path / "cache"
        concept = {"id": "food/spreads", "prefLabel": "Spreads", "broader": ["food"]}
        _write_expired(cache / "lookup_spreads.json", data=concept)

        resolved, _mappings = vocabulary.enrich_categories_via_lookup(
            ["spreads"], TINGBOK, session=vocabulary.OfflineSession(), cache_dir=cache
        )

        assert "food/spreads" in resolved
        assert no_network == []


class TestPushEanObservations:
    def test_counts(self) -> None:
        eans = {
            "1": _item("A", ean="1", categories=["a"]),
            "2": _item("B", ean="2", categories=["b"]),
            "3": _item("C", ean="3", categories=["c"]),
        }
        products = {"1": None, "2": None, "3": {"name": "C", "categories": ["c"]}}

        with (
            patch.object(vocabulary, "report_ean_to_tingbok", side_effect=[True, False]) as report,
            patch.object(vocabulary, "fetch_ean_from_tingbok", side_effect=lambda ean, *a, **k: products[ean]),
        ):
            counts = parse_stages.push_ean_observations(eans, products, TINGBOK, session=None, cache_dir=None)

        assert counts == (1, 1, 1)
        assert [c.args[0] for c in report.call_args_list] == ["1", "2"]

    def _pushed(self, item: dict, product: dict | None, now: dict | Exception | None = None) -> list:
        """The PUTs made for *item* when the parse saw *product*, and tingbok answers *now* (default: the same)."""
        answer = {"side_effect": now} if isinstance(now, Exception) else {"return_value": now or product}
        with (
            patch.object(vocabulary, "report_ean_to_tingbok", return_value=True) as report,
            patch.object(vocabulary, "fetch_ean_from_tingbok", **answer),
        ):
            parse_stages.push_ean_observations({"1": item}, {"1": product}, TINGBOK, session=None, cache_dir=None)
        return report.call_args_list

    def test_inventory_price_tag_is_not_pushed(self) -> None:
        """A price: tag has no date and may carry a pack count as its unit (price:EUR:2.45/6)."""
        item = _item("Toilet paper", ean="1", categories=["toilet-paper"], price="EUR:2.45/6")

        calls = self._pushed(item, None)

        assert len(calls) == 1
        assert not calls[0].kwargs.get("prices")

    def test_a_known_name_is_never_overwritten(self) -> None:
        """The inventory line's text carries notes (moved from food2, bought by mistake) that are no product name."""
        item = _item("Egg noodles (moved from food2 2026-11-17)", ean="1", categories=["noodles"])

        calls = self._pushed(item, {"name": "Egg noodles", "categories": []})

        assert len(calls) == 1
        assert calls[0].args[2] is None

    def test_a_missing_name_is_filled(self) -> None:
        item = _item("Egg noodles", ean="1", categories=["noodles"])

        calls = self._pushed(item, {"name": None, "categories": ["noodles"]})

        assert len(calls) == 1
        assert calls[0].args[2] == "Egg noodles"

    def test_unknown_product_gets_the_name(self) -> None:
        calls = self._pushed(_item("Egg noodles", ean="1"), None)

        assert calls[0].args[2] == "Egg noodles"

    def test_a_failed_lookup_is_no_unknown_product(self) -> None:
        """The lookup gives None for a timeout too; the name must not go out on the strength of that."""
        item = _item("Egg noodles (moved from food2)", ean="1", categories=["noodles"])

        assert self._pushed(item, None, now=vocabulary.TingbokUnavailableError("timeout")) == []

    def test_a_stale_cached_miss_is_looked_up_again(self) -> None:
        item = _item("Egg noodles (moved from food2)", ean="1", categories=["noodles"])

        calls = self._pushed(item, None, now={"name": "Egg noodles 200g", "categories": []})

        assert len(calls) == 1
        assert calls[0].args[2] is None

    def test_a_known_quantity_is_never_overwritten(self) -> None:
        """What is left of an opened pack (50g of 120g) is not the pack's size."""
        item = _item("Bouillon cubes", ean="1", categories=["bouillon"], mass_g=50.0)

        assert self._pushed(item, {"name": "Bouillon", "quantity": "120g", "categories": ["bouillon"]}) == []

    def test_a_total_count_quantity_is_replaced(self) -> None:
        """An average (600g/3) is no pack size and does not belong in tingbok."""
        item = _item("Egg noodles", ean="1", categories=["noodles"], mass_g=200.0)

        calls = self._pushed(item, {"name": "Egg noodles", "quantity": "600g/3", "categories": ["noodles"]})

        assert len(calls) == 1
        assert calls[0].kwargs["quantity"] == "200g"

    def test_nothing_is_pushed_without_categories_once_the_name_is_dropped(self) -> None:
        """tingbok refuses a PUT with neither name nor categories, so the new quantity waits for a category."""
        item = _item("Egg noodles (Lidl)", ean="1", mass_g=250.0)

        assert self._pushed(item, {"name": "Egg noodles", "quantity": None, "categories": []}) == []


class TestParseOffline:
    INVENTORY = (
        "## ID:Box1 Test\n\n"
        "* category:food/spices/cumin Cumin\n"
        "* EAN:7310865004703 category:spreads price:EUR:2.49/pcs Kalles Kaviar\n"
    )

    def _inventory(self, tmp_path) -> Path:
        directory = tmp_path / "inv"
        directory.mkdir()
        md = directory / "inventory.md"
        md.write_text(self.INVENTORY)
        return md

    def test_offline_parse_touches_no_network(self, tmp_path, monkeypatch, home, no_network, capsys) -> None:
        md = self._inventory(tmp_path)
        wanted = md.parent / "wanted-items.md"
        wanted.write_text("## Oils\n\n* category:cooking-oil - Cooking oil target:qty:1\n")
        monkeypatch.chdir(md.parent)

        with patch.object(vocabulary, "report_ean_to_tingbok") as report:
            result = cli.parse_command(md, wanted_items=wanted, tingbok_url=TINGBOK, offline=True)

        assert result == 0
        assert no_network == []
        report.assert_not_called()
        assert (md.parent / "inventory.json").exists()
        assert (md.parent / "vocabulary.json").exists()
        assert (md.parent / "shopping-list.md").exists()
        out = capsys.readouterr().out
        assert "--offline" in out

    def test_offline_parse_uses_cached_ean(self, tmp_path, monkeypatch, home, no_network, capsys) -> None:
        md = self._inventory(tmp_path)
        monkeypatch.chdir(md.parent)
        product = {"ean": "7310865004703", "name": "Kalles Kaviar", "brand": "Abba", "categories": ["spreads"]}
        vocabulary._cache_write(vocabulary.default_tingbok_cache_dir() / "7310865004703.json", data=product)

        result = cli.parse_command(md, tingbok_url=TINGBOK, offline=True, verbose=True)

        assert result == 0
        assert no_network == []
        out = capsys.readouterr().out
        assert "EAN:7310865004703 → Abba Kalles Kaviar" in out

    def test_unreachable_tingbok_does_not_fail_the_parse(self, tmp_path, monkeypatch, home, no_network) -> None:
        """Online, but nothing answers and no tingbok package is installed: still a parse."""
        md = self._inventory(tmp_path)
        monkeypatch.chdir(md.parent)

        result = cli.parse_command(md, tingbok_url=TINGBOK, no_push=True)

        assert result == 0
        assert (md.parent / "vocabulary.json").exists()
        # Online really means online: the guard saw the name lookup and refused it
        # (the HTTP library may pass the host by position or by keyword)
        looked_up = [
            kwargs.get("host", args[0] if args else None) for name, args, kwargs in no_network if name == "getaddrinfo"
        ]
        assert "tingbok.invalid" in looked_up

    def test_offline_without_tingbok_vocabulary_keeps_vocabulary_json(
        self, tmp_path, monkeypatch, home, no_network, capsys
    ) -> None:
        """No package and no cached categories: the last online vocabulary.json is worth more than stubs."""
        md = self._inventory(tmp_path)
        monkeypatch.chdir(md.parent)
        vocab_json = md.parent / "vocabulary.json"
        vocab_json.write_text('{"concepts": {"from-last-online-run": {}}}')
        before = vocab_json.read_text()

        result = cli.parse_command(md, tingbok_url=TINGBOK, offline=True)

        assert result == 0
        assert vocab_json.read_text() == before
        assert "keeping" in capsys.readouterr().out
        assert no_network == []

    def test_offline_without_tingbok_vocabulary_writes_a_first_vocabulary_json(
        self, tmp_path, monkeypatch, home, no_network
    ) -> None:
        md = self._inventory(tmp_path)
        monkeypatch.chdir(md.parent)

        assert cli.parse_command(md, tingbok_url=TINGBOK, offline=True) == 0

        assert "food/spices/cumin" in json.loads((md.parent / "vocabulary.json").read_text())["concepts"]

    def test_offline_parse_with_tingbok_package(self, tmp_path, monkeypatch, home, no_network) -> None:
        """The in-process tingbok answers offline, and does so without the network."""
        pytest.importorskip("tingbok.embedded")
        tingbok_embedded.reset()  # undo the conftest stub: use the real package
        md = self._inventory(tmp_path)
        monkeypatch.chdir(md.parent)
        vocab_json = md.parent / "vocabulary.json"
        vocab_json.write_text('{"concepts": {}}')
        old = time.time() - 3600
        os.utime(vocab_json, (old, old))

        result = cli.parse_command(md, tingbok_url=TINGBOK, offline=True)

        assert result == 0
        assert no_network == []
        assert tingbok_embedded.get_module() is not None
        assert vocab_json.stat().st_mtime > old  # rewritten, from the package's answers


class TestParseOfflineFlag:
    def test_flag_reaches_parse_command(self, tmp_path, monkeypatch) -> None:
        md = tmp_path / "inventory.md"
        md.write_text("## ID:Box1 Test\n")
        monkeypatch.chdir(tmp_path)

        with patch.object(cli, "parse_command", return_value=0) as parse:
            assert cli.main(["parse", str(md), "--offline"]) == 0

        assert parse.call_args.kwargs["offline"] is True

    def test_default_is_online(self, tmp_path, monkeypatch) -> None:
        md = tmp_path / "inventory.md"
        md.write_text("## ID:Box1 Test\n")
        monkeypatch.chdir(tmp_path)

        with patch.object(cli, "parse_command", return_value=0) as parse:
            assert cli.main(["parse", str(md)]) == 0

        assert parse.call_args.kwargs["offline"] is False


def test_the_note_never_reaches_tingbok(tmp_path) -> None:
    md = tmp_path / "inventory.md"
    md.write_text("## ID:Box1 Test\n\n* EAN:1 category:rope Seastar 12 mm -- left by a guest\n")
    item = parser.parse_inventory(md)["containers"][0]["items"][0]

    assert parse_stages.ean_observation(item).name == "Seastar 12 mm"
