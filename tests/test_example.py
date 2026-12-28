"""The demo inventory in ``example/`` parses cleanly and shows what it is there to show."""

import json
import re
import shutil
import socket
from datetime import date, datetime
from pathlib import Path

import pytest

from inventory_md import check_quality, cli, labels, queries, shopping_list, vocabulary

REPO = Path(__file__).parent.parent
EXAMPLE = REPO / "example"
#: The day the best-before dates in example/inventory.md are written for.
SEEN_ON = "2027-01-01"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Any connection attempt fails the test."""

    def refuse(*args, **kwargs):
        raise AssertionError(f"network access: {args[1:]}")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture(params=[None, 2040], ids=["now", "2040"])
def demo(request, tmp_path, monkeypatch, capsys):
    """A parsed copy of example/, today and in 2040; parsing it must give no warnings."""
    if request.param:

        class LaterDate(date):
            @classmethod
            def today(cls):
                return cls(request.param, 12, 31)

        class LaterDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(request.param, 12, 31, tzinfo=tz)

        monkeypatch.setattr(queries, "date", LaterDate)
        monkeypatch.setattr(shopping_list, "datetime", LaterDatetime)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    target = tmp_path / "demo"
    generated = (EXAMPLE / ".gitignore").read_text(encoding="utf-8").split()
    shutil.copytree(EXAMPLE, target, ignore=shutil.ignore_patterns(*(name.rstrip("/") for name in generated)))
    monkeypatch.chdir(target)
    assert cli.main(["parse"]) == 0
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert "No validation issues found" in output
    assert "⚠" not in output
    assert "❌" not in output
    return target


def _data(demo: Path) -> dict:
    return json.loads((demo / "inventory.json").read_text(encoding="utf-8"))


def _items(data: dict) -> list[dict]:
    return [item for container in data["containers"] for item in container["items"]]


def test_passes_the_quality_checks(demo):
    concepts = check_quality.load_vocabulary(demo / "inventory.json", None)
    results, fixes = check_quality.run_all_checks(_data(demo), concepts, "en", None)
    assert results == {"errors": [], "warnings": [], "info": []}
    assert fixes == {}


def test_food_has_a_date_and_an_amount(demo):
    """The two food checks need tingbok to tell what is food; here the demo's own vocabulary does."""
    concepts = vocabulary.load_local_vocabulary(demo / "vocabulary.json")

    def is_food(category: str) -> bool:
        return vocabulary.is_descendant_of(category, "food", concepts)

    assert is_food("milk")
    assert not is_food("hammer")
    assert check_quality.check_food_without_bb(_data(demo), is_food) == []
    assert check_quality.check_food_without_amount(_data(demo), is_food) == []


def test_every_category_is_in_the_vocabulary(demo):
    concepts = json.loads((EXAMPLE / "local-vocabulary.json").read_text(encoding="utf-8"))["concepts"]
    used = {cat for item in _items(_data(demo)) for cat in item["metadata"]["categories"]}
    assert used <= set(concepts)
    for concept in concepts.values():
        assert set(concept.get("broader", [])) <= set(concepts)


def test_expiry_report_as_of_the_day_the_demo_is_written_for(demo, capsys):
    assert SEEN_ON in (demo / "inventory.md").read_text(encoding="utf-8")
    assert f"--today {SEEN_ON}" in (demo / "README.md").read_text(encoding="utf-8")
    assert cli.main(["expiring", "--today", SEEN_ON, "--all"]) == 0
    report = capsys.readouterr().out
    assert report.count("EXPIRED") >= 3
    assert report.count("d left ⚠️") >= 3
    assert report.count("d left]") >= 3


def test_shows_the_features(demo):
    data = _data(demo)
    items = _items(data)
    assert data["intro"]
    assert data["numbering_scheme"]
    assert any(item["metadata"].get("tags") for item in items)
    assert any(item.get("note") for item in items)
    assert any(item["indented"] for item in items)
    for key in ("qty", "mass_g", "volume_l", "mass_averaged", "bb_inferred", "price", "value"):
        assert any(key in item["metadata"] for item in items), key
    shopping = (demo / "shopping-list.md").read_text(encoding="utf-8")
    assert "[!] " in shopping  # missing
    assert "[ ] " in shopping  # running low


def test_boxes_have_ids_that_can_be_printed_as_labels(demo):
    boxes = [c["id"] for c in _data(demo)["containers"] if re.fullmatch(r"[A-Z]{2}\d", c["id"])]
    assert len(boxes) >= 5
    assert all(labels.validate_label_id(box) for box in boxes)


def test_every_alias_finds_something(demo):
    text = (demo / "inventory.md").read_text(encoding="utf-8").lower()
    for word, aliases in json.loads((demo / "aliases.json").read_text(encoding="utf-8")).items():
        assert any(alias in text for alias in aliases), word


def test_photos(demo):
    photos = [p for p in (EXAMPLE / "photos").rglob("*") if p.is_file()]
    assert sum(p.stat().st_size for p in photos) < 300_000
    container_ids = {c["id"] for c in _data(demo)["containers"]}
    assert {p.parent.name for p in photos} == container_ids


def test_photo_registry_matches_the_inventory(demo):
    registry = json.loads((demo / "photo-registry.json").read_text(encoding="utf-8"))
    containers = {
        item["id"].lower(): container["id"] for container in _data(demo)["containers"] for item in container["items"]
    }
    assert registry["photos"]
    for name, photo in registry["photos"].items():
        assert (demo / "photos" / photo["container"] / name).exists()
        assert {containers[item_id] for item_id in photo["items"]} == {photo["container"]}


def test_has_no_barcodes():
    """``parse`` sends what it knows about an EAN to tingbok, which is public: no made-up ones."""
    text = (EXAMPLE / "inventory.md").read_text(encoding="utf-8")
    assert not re.search(r"\b(EAN|ISBN):", text, re.IGNORECASE)


def test_search_page_is_the_current_template():
    template = REPO / "src" / "inventory_md" / "templates" / "search.html"
    assert (EXAMPLE / "search.html").read_bytes() == template.read_bytes()
