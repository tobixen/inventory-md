"""search.html acts on the part of its address after ``#``, which is what a QR label holds.

The page's own functions run in node, with a stand-in for the few parts of the
page they touch.  How it looks and scrolls has to be checked in a browser.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).parent.parent / "src" / "inventory_md" / "templates" / "search.html"
HTML = PAGE.read_text(encoding="utf-8")

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _function(name: str) -> str:
    """The source of a top-level function in the page's script."""
    match = re.search(rf"^ {{8}}function {name}\(.*?^ {{8}}}}$", HTML, re.DOTALL | re.MULTILINE)
    assert match, f"no function {name} in search.html"
    return match[0]


STUBS = """
const calls = [];
const log = name => (...args) => { calls.push([name, ...args]); };
const t = {containerNotFound: 'No container with this ID:'};
const inventoryData = {containers: ['Attic', 'AA0', 'aa1', 'Box/1 ø'].map(id => ({id}))};
const window = {location: {hash: HASH}};
const scrollToContainer = log('scroll'), showError = log('error');
const closeErrorModal = log('closeError'), closeLightbox = log('closeLightbox');
const document = {getElementById: () => ({classList: {contains: () => LIGHTBOX}})};
"""


def _open(hash_: str, lightbox: bool = False) -> list:
    script = "\n".join(
        [
            f"const HASH = {json.dumps(hash_)}, LIGHTBOX = {json.dumps(lightbox)};",
            STUBS,
            _function("openContainerFromHash"),
            "openContainerFromHash();",
            "console.log(JSON.stringify(calls));",
        ]
    )
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=30)
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    ("hash_", "container"),
    [
        ("#AA0", "AA0"),
        ("#aa0", "AA0"),
        ("#AA1", "aa1"),  # `labels generate` writes the ID in capitals
        ("#Box%2F1%20%C3%B8", "Box/1 ø"),
    ],
)
def test_hash_opens_the_container(hash_, container):
    assert ["scroll", container] in _open(hash_)
    assert "error" not in [call[0] for call in _open(hash_)]


@pytest.mark.parametrize("hash_", ["", "#"])
def test_no_hash_does_nothing(hash_):
    assert _open(hash_) == []


@pytest.mark.parametrize(
    ("hash_", "shown"),
    [
        ("#ZZ9", "ZZ9"),
        ("#%3Cimg%20src=x%20onerror=alert(1)%3E", "<img src=x onerror=alert(1)>"),
        ("#%E0%A4%A", "%E0%A4%A"),  # not decodable
        ('#AA0"],[x="', 'AA0"],[x="'),
    ],
)
def test_unknown_id_gives_a_message(hash_, shown):
    calls = _open(hash_)
    assert ["error", f"No container with this ID: {shown}"] in calls
    assert "scroll" not in [call[0] for call in calls]


def test_an_open_photo_is_closed():
    assert ["closeLightbox"] in _open("#AA0", lightbox=True)


def test_the_message_is_shown_as_text():
    assert "errorMessage.textContent = message" in _function("showError")


def test_runs_on_load_and_when_the_hash_changes():
    load = HTML[HTML.index("async function loadData()") :]
    assert re.search(r"displayResults\(\);\s+openContainerFromHash\(\);", load)
    assert "addEventListener('hashchange', openContainerFromHash)" in HTML


def test_every_language_has_the_message():
    assert HTML.count("containerNotFound: '") == HTML.count("noCategoriesFound: '")
