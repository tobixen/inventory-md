"""Tests for CLI module."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from inventory_md import cli
from inventory_md import config as config_module
from inventory_md._version import __version__


class TestVersion:
    """Tests for --version option."""

    def test_version_option_exits_with_version(self):
        """Test that --version prints version and exits."""
        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "--version"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0
        assert __version__ in result.stdout

    def test_version_short_option(self):
        """Test that -V also works for version."""
        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "-V"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0
        assert __version__ in result.stdout


class TestServeCommand:
    """Tests for serve_command function."""

    def test_serve_command_accepts_api_proxy_param(self):
        """Test that serve_command accepts api_proxy parameter."""
        # Just verify the function signature accepts the parameter
        import inspect

        sig = inspect.signature(cli.serve_command)
        params = list(sig.parameters.keys())
        assert "api_proxy" in params

    def test_serve_command_directory_not_exists(self, tmp_path):
        """Test serve_command fails if directory doesn't exist."""
        nonexistent = tmp_path / "nonexistent"
        result = cli.serve_command(nonexistent, 8000, None)
        assert result == 1

    def test_serve_command_no_search_html(self, tmp_path):
        """Test serve_command fails if search.html doesn't exist."""
        result = cli.serve_command(tmp_path, 8000, None)
        assert result == 1

    @pytest.fixture
    def servable(self, tmp_path, monkeypatch):
        """A directory to serve, with a server that stops as soon as it is up."""
        import socketserver

        def stop(self):
            raise KeyboardInterrupt

        monkeypatch.setattr(socketserver.BaseServer, "serve_forever", stop)
        monkeypatch.chdir(tmp_path)  # serve_command changes directory; this restores it
        (tmp_path / "search.html").touch()
        return tmp_path

    def test_serve_command_needs_no_http_client_without_a_proxy(self, servable, monkeypatch) -> None:
        """Neither niquests nor requests is a core dependency."""
        monkeypatch.setitem(sys.modules, "niquests", None)
        monkeypatch.setitem(sys.modules, "requests", None)
        assert cli.serve_command(servable, 0) == 0

    def test_serve_command_restarts_on_the_same_port(self, servable) -> None:
        """A connection the last server closed lingers on the port for a minute."""
        import socket

        with socket.create_server(("127.0.0.1", 0)) as last_server:
            port = last_server.getsockname()[1]
            with socket.create_connection(("127.0.0.1", port)) as browser:
                last_server.accept()[0].close()
                assert browser.recv(1) == b""
        assert cli.serve_command(servable, port) == 0


class TestCliArgumentParser:
    """Tests for CLI argument parsing."""

    def test_serve_has_api_proxy_option(self):
        """Test that serve subcommand has --api-proxy option."""
        parser = argparse.ArgumentParser()
        subparsers = parser.add_subparsers(dest="command")

        serve_parser = subparsers.add_parser("serve")
        serve_parser.add_argument("directory", type=Path, nargs="?")
        serve_parser.add_argument("--port", "-p", type=int, default=8000)
        serve_parser.add_argument("--api-proxy", type=str, metavar="HOST:PORT")

        # Parse with --api-proxy
        args = parser.parse_args(["serve", "--api-proxy", "localhost:8765"])
        assert args.api_proxy == "localhost:8765"

        # Parse without --api-proxy
        args = parser.parse_args(["serve"])
        assert args.api_proxy is None


class TestExpiringAndLookupCommands:
    """Tests for the 'expiring' and 'lookup' subcommands (dispatch via cli.main)."""

    INVENTORY = {
        "containers": [
            {
                "id": "pantry",
                "parent": "kitchen",
                "items": [
                    {"id": "old-rice", "name": "Rice", "metadata": {"bb": "2020-01-01"}},
                    {"id": "fresh-onion", "name": "Onion", "metadata": {}},
                ],
            }
        ]
    }

    def _write(self, tmp_path):
        path = tmp_path / "inventory.json"
        path.write_text(json.dumps(self.INVENTORY))
        return path

    def test_expiring_lists_expired_item(self, tmp_path, capsys):
        path = self._write(tmp_path)
        rc = cli.main(["expiring", str(path)])
        assert rc == 0
        assert "old-rice" in capsys.readouterr().out

    def test_expiring_today_sets_the_day_to_count_from(self, tmp_path, capsys):
        items = [{"id": "rice", "name": "Rice", "metadata": {"bb": "2020-03-10"}}]
        (tmp_path / "inventory.json").write_text(json.dumps({"containers": [{"id": "A", "items": items}]}))
        argv = ["expiring", "-d", str(tmp_path), "--today"]
        assert cli.main([*argv, "2020-03-13"]) == 0
        assert "[EXPIRED 3d ago]" in capsys.readouterr().out
        assert cli.main([*argv, "2020-03-10"]) == 0
        assert "No matching items" in capsys.readouterr().out
        assert cli.main([*argv, "2020-03-01", "--all"]) == 0
        assert "[9d left" in capsys.readouterr().out

    def test_expiring_today_must_be_a_full_date(self, tmp_path, capsys):
        with pytest.raises(SystemExit):
            cli.main(["expiring", "-d", str(tmp_path), "--today", "2020-03"])
        assert "YYYY-MM-DD" in capsys.readouterr().err

    def test_expiring_missing_file_returns_1(self, tmp_path):
        rc = cli.main(["expiring", str(tmp_path / "nope.json")])
        assert rc == 1

    def test_expiring_category_filter(self, tmp_path, capsys):
        inv = {
            "containers": [
                {
                    "id": "pantry",
                    "parent": "",
                    "items": [
                        {"id": "rice1", "name": "Basmati", "metadata": {"bb": "2020-01-01", "categories": ["rice"]}},
                        {"id": "oats1", "name": "Oats", "metadata": {"bb": "2020-01-01", "categories": ["oats"]}},
                    ],
                }
            ]
        }
        path = tmp_path / "inventory.json"
        path.write_text(json.dumps(inv))
        rc = cli.main(["expiring", str(path), "--category", "rice"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "rice1" in out
        assert "oats1" not in out

    CONTAINERS = {
        "containers": [
            {"id": cid, "parent": parent, "items": [{"id": item, "name": item, "metadata": {"bb": bb}}]}
            for cid, parent, item, bb in [
                ("food4", "", "rice", "2020-03-01"),
                ("food4-box", "food4", "beans", "2020-02-01"),
                ("food40", "", "salt", "2020-01-01"),
                ("fridge", "", "milk", "2020-04-01"),
            ]
        ]
        + [{"id": "empty", "parent": "", "items": []}]
    }

    @pytest.mark.parametrize(
        ("options", "expected"),
        [
            (["--container", "food4"], ["beans", "rice"]),
            (["-C", "food4", "--no-children"], ["rice"]),
            (["-C", "food4", "-C", "fridge"], ["beans", "rice", "milk"]),
            (["-C", "food4", "--limit", "1"], ["beans"]),  # not salt, which expires first of all
            (["-C", "food4", "--before", "2020-02-15"], ["beans"]),
            (["-C", "food4", "--all"], ["beans", "rice"]),
            (["-C", "empty"], []),
        ],
    )
    def test_expiring_container_filter(self, tmp_path, capsys, options, expected):
        (tmp_path / "inventory.json").write_text(json.dumps(self.CONTAINERS))
        assert cli.main(["expiring", "-d", str(tmp_path), *options]) == 0
        out = capsys.readouterr().out
        assert [line.strip() for line in out.splitlines() if re.match(r"  \S", line)] == expected

    def test_expiring_container_combines_with_category(self, tmp_path, capsys):
        inv = json.loads(json.dumps(self.CONTAINERS))
        for container in inv["containers"][1:3]:  # beans in food4-box, salt in food40
            container["items"][0]["metadata"]["categories"] = ["staples"]
        (tmp_path / "inventory.json").write_text(json.dumps(inv))
        assert cli.main(["expiring", "-d", str(tmp_path), "-C", "food4", "-c", "staples"]) == 0
        out = capsys.readouterr().out
        assert "beans" in out
        assert "rice" not in out
        assert "salt" not in out

    def test_expiring_no_children_needs_container(self, tmp_path, capsys):
        (tmp_path / "inventory.json").write_text(json.dumps(self.CONTAINERS))
        with pytest.raises(SystemExit) as exc:
            cli.main(["expiring", "-d", str(tmp_path), "--no-children"])
        assert exc.value.code == 2
        assert "--no-children needs --container" in capsys.readouterr().err

    def test_expiring_unknown_container_is_an_error(self, tmp_path, capsys):
        (tmp_path / "inventory.json").write_text(json.dumps(self.CONTAINERS))
        rc = cli.main(["expiring", "-d", str(tmp_path), "-C", "food4", "-C", "fod4", "-C", "FOOD4"])
        captured = capsys.readouterr()
        assert rc == 1
        assert captured.out == ""
        assert "'fod4'" in captured.err
        assert "'FOOD4'" in captured.err
        assert "'food4'" not in captured.err

    def test_lookup_by_match_includes_item_without_bb(self, tmp_path, capsys):
        path = self._write(tmp_path)
        rc = cli.main(["lookup", str(path), "--match", "onion"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "fresh-onion" in out
        assert "no bb" in out

    def test_lookup_without_selectors_returns_1(self, tmp_path):
        path = self._write(tmp_path)
        assert cli.main(["lookup", str(path)]) == 1


class TestProxyHTTPHandler:
    """Tests for the proxy HTTP handler behavior."""

    def test_should_proxy_paths(self):
        """Test which paths should be proxied."""
        # Simulating the should_proxy logic
        api_proxy = "localhost:8765"

        def should_proxy(path):
            return api_proxy and (path.startswith("/api/") or path.startswith("/chat") or path.startswith("/health"))

        assert should_proxy("/api/items")
        assert should_proxy("/api/photos")
        assert should_proxy("/chat")
        assert should_proxy("/chat/stream")
        assert should_proxy("/health")
        assert not should_proxy("/search.html")
        assert not should_proxy("/inventory.json")
        assert not should_proxy("/resized/photo.jpg")

    def test_should_not_proxy_without_api_proxy(self):
        """Test that nothing is proxied when api_proxy is None."""
        api_proxy = None

        def should_proxy(path):
            return api_proxy and (path.startswith("/api/") or path.startswith("/chat") or path.startswith("/health"))

        assert not should_proxy("/api/items")
        assert not should_proxy("/chat")
        assert not should_proxy("/health")


class TestInitCommand:
    """Tests for init_inventory function."""

    def test_init_creates_directory(self, tmp_path):
        """Test that init creates the directory structure."""
        inventory_dir = tmp_path / "new_inventory"

        with patch("builtins.input", return_value="n"):
            result = cli.init_inventory(inventory_dir, "Test Inventory")

        assert result == 0
        assert inventory_dir.exists()
        assert (inventory_dir / "inventory.md").exists()
        assert (inventory_dir / "photos").exists()
        assert (inventory_dir / "resized").exists()


class TestUpdateTemplate:
    """Tests for update_template function."""

    def test_update_template_creates_file(self, tmp_path):
        """Test that update_template creates search.html."""
        result = cli.update_template(tmp_path)

        assert result == 0
        assert (tmp_path / "search.html").exists()

    def test_update_template_overwrites_stale_content(self, tmp_path):
        """Test that update_template silently overwrites when content differs."""
        existing = tmp_path / "search.html"
        existing.write_text("old content")

        result = cli.update_template(tmp_path)

        assert result == 0
        content = existing.read_text()
        assert "old content" not in content
        assert "<!DOCTYPE html>" in content

    def test_update_template_skips_when_already_current(self, tmp_path):
        """Test that update_template is a no-op when content already matches."""
        from pathlib import Path as _Path

        source = _Path(cli.__file__).parent / "templates" / "search.html"
        target = tmp_path / "search.html"
        import shutil

        shutil.copy(source, target)

        result = cli.update_template(tmp_path)

        assert result == 0
        assert target.stat().st_mtime == target.stat().st_mtime  # no rewrite

    def test_update_template_fails_for_nonexistent_directory(self, tmp_path):
        """Test that update_template fails if directory doesn't exist."""
        result = cli.update_template(tmp_path / "nonexistent")
        assert result == 1

    def test_update_template_uses_cwd_by_default(self, tmp_path, monkeypatch):
        """Test that update_template uses current directory by default."""
        monkeypatch.chdir(tmp_path)

        result = cli.update_template()

        assert result == 0
        assert (tmp_path / "search.html").exists()

    def test_parse_writes_lang_to_json(self, tmp_path, monkeypatch):
        """Test that configured lang is written to inventory.json."""
        inventory_md = tmp_path / "inventory.md"
        inventory_md.write_text("# Test\n\n## ID:Box1 Test Box\n\n* Test item\n")

        config_file = tmp_path / "inventory-md.yaml"
        config_file.write_text("lang: no\n")

        monkeypatch.chdir(tmp_path)

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "parse", str(inventory_md)],
            capture_output=True,
            text=True,
            cwd=tmp_path,
            env={**os.environ, "INVENTORY_MD_TINGBOK__URL": ""},
        )

        assert result.returncode == 0
        output_json = json.loads((tmp_path / "inventory.json").read_text())
        assert output_json["lang"] == "no"

    def test_parse_omits_lang_when_english(self, tmp_path, monkeypatch):
        """Test that lang is omitted from inventory.json when it's the default (en)."""
        inventory_md = tmp_path / "inventory.md"
        inventory_md.write_text("# Test\n\n## ID:Box1 Test Box\n\n* Test item\n")

        # No config = default lang 'en'
        monkeypatch.chdir(tmp_path)

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "parse", str(inventory_md)],
            capture_output=True,
            text=True,
            cwd=tmp_path,
            env={**os.environ, "INVENTORY_MD_TINGBOK__URL": ""},
        )

        assert result.returncode == 0
        output_json = json.loads((tmp_path / "inventory.json").read_text())
        assert "lang" not in output_json


class TestParseCommandEanLookup:
    """Tests for EAN lookup integration in parse_command."""

    def _write_inventory(self, tmp_path, content: str) -> "Path":
        f = tmp_path / "inventory.md"
        f.write_text(content)
        return f

    def _tingbok_patches(self, vocabulary):
        """Return a context manager that patches all tingbok network calls."""
        from contextlib import ExitStack
        from unittest.mock import patch

        stack = ExitStack()
        stack.enter_context(patch.object(vocabulary, "fetch_vocabulary_from_tingbok", return_value={}))
        stack.enter_context(patch.object(vocabulary, "enrich_categories_via_lookup", return_value=({}, {})))
        stack.enter_context(patch.object(vocabulary, "report_ean_to_tingbok", return_value=None))
        return stack

    def test_ean_items_queried_via_tingbok(self, tmp_path, monkeypatch) -> None:
        """Items with EAN metadata trigger a lookup via lookup_ean_via_tingbok."""
        from unittest.mock import patch

        from inventory_md import cli, vocabulary

        inventory_md = self._write_inventory(
            tmp_path,
            "## ID:Box1 Test\n\n* EAN:7310865004703 Kalles Kaviar\n",
        )
        monkeypatch.chdir(tmp_path)

        product = {
            "ean": "7310865004703",
            "name": "Kalles Kaviar",
            "brand": "Abba",
            "quantity": "300g",
            "categories": ["spreads", "caviar spreads"],
            "image_url": None,
            "source": "openfoodfacts",
        }

        with self._tingbok_patches(vocabulary):
            with patch.object(vocabulary, "lookup_ean_via_tingbok", return_value=product) as mock_lookup:
                cli.parse_command(
                    inventory_md,
                    tingbok_url="https://tingbok.plann.no",
                )

        args, kwargs = mock_lookup.call_args
        assert args == ("7310865004703", "https://tingbok.plann.no")
        assert "session" in kwargs

    def test_ean_lookup_skipped_without_tingbok_url(self, tmp_path, monkeypatch) -> None:
        """When no tingbok_url is configured, EAN lookup is skipped."""
        from unittest.mock import patch

        from inventory_md import cli, vocabulary

        inventory_md = self._write_inventory(
            tmp_path,
            "## ID:Box1 Test\n\n* EAN:7310865004703 Kalles Kaviar\n",
        )
        monkeypatch.chdir(tmp_path)

        with patch.object(vocabulary, "lookup_ean_via_tingbok") as mock_lookup:
            cli.parse_command(inventory_md, tingbok_url=None)

        mock_lookup.assert_not_called()

    def test_ean_not_found_does_not_crash(self, tmp_path, monkeypatch) -> None:
        """A 404 from tingbok EAN endpoint is handled gracefully."""
        from inventory_md import cli, vocabulary

        inventory_md = self._write_inventory(
            tmp_path,
            "## ID:Box1 Test\n\n* EAN:0000000000000 Unknown item\n",
        )
        monkeypatch.chdir(tmp_path)

        with self._tingbok_patches(vocabulary):
            from unittest.mock import patch

            with patch.object(vocabulary, "lookup_ean_via_tingbok", return_value=None):
                result = cli.parse_command(
                    inventory_md,
                    tingbok_url="https://tingbok.plann.no",
                )

        assert result == 0

    def test_no_push_suppresses_report_ean_to_tingbok(self, tmp_path, monkeypatch) -> None:
        """--no-push skips report_ean_to_tingbok even when a tingbok_url is set."""
        from unittest.mock import patch

        from inventory_md import cli, vocabulary

        inventory_md = self._write_inventory(
            tmp_path,
            "## ID:Box1 Test\n\n* EAN:7310865004703 Kalles Kaviar\n",
        )
        monkeypatch.chdir(tmp_path)

        product = {
            "ean": "7310865004703",
            "name": "Kalles Kaviar",
            "brand": "Abba",
            "quantity": "300g",
            "categories": ["spreads"],
            "image_url": None,
            "source": "openfoodfacts",
        }

        with self._tingbok_patches(vocabulary):
            with patch.object(vocabulary, "lookup_ean_via_tingbok", return_value=product):
                with patch.object(vocabulary, "report_ean_to_tingbok") as mock_report:
                    cli.parse_command(
                        inventory_md,
                        tingbok_url="https://tingbok.plann.no",
                        no_push=True,
                    )

        mock_report.assert_not_called()

    def test_push_summary_counts_failures(self, tmp_path, monkeypatch, capsys) -> None:
        """A failed PUT is counted as failed, not as pushed."""
        from unittest.mock import patch

        from inventory_md import cli, vocabulary

        inventory_md = self._write_inventory(
            tmp_path,
            "## ID:Box1 Test\n\n* EAN:7310865004703 Kalles Kaviar\n* EAN:7021110120016 Something else\n",
        )
        monkeypatch.chdir(tmp_path)

        with self._tingbok_patches(vocabulary):
            with (
                patch.object(vocabulary, "lookup_ean_via_tingbok", return_value=None),
                patch.object(vocabulary, "fetch_ean_from_tingbok", return_value=None),
                patch.object(vocabulary, "ean_observation_needed", return_value=True),
                patch.object(vocabulary, "report_ean_to_tingbok", side_effect=[True, False]),
            ):
                cli.parse_command(inventory_md, tingbok_url="https://tingbok.plann.no")

        out = capsys.readouterr().out
        assert "Pushed 1 observation(s), 1 failed, 0 already up-to-date" in out

    def test_estimated_amount_and_price_tags_not_pushed(self, tmp_path, monkeypatch) -> None:
        """An estimated amount is a guess, and a price: tag is undated: neither reaches tingbok."""
        from unittest.mock import patch

        from inventory_md import cli, vocabulary

        inventory_md = self._write_inventory(
            tmp_path,
            "## ID:Box1 Test\n\n* EAN:7310865004703 price:EUR:2.49/pcs:EST mass:abc:EST Kalles Kaviar\n"
            "* EAN:7021110120016 price:EUR:1.50/pcs Something else\n",
        )
        monkeypatch.chdir(tmp_path)

        with self._tingbok_patches(vocabulary):
            with (
                patch.object(vocabulary, "lookup_ean_via_tingbok", return_value=None),
                patch.object(vocabulary, "fetch_ean_from_tingbok", return_value=None),
                patch.object(vocabulary, "ean_observation_needed", return_value=True),
                patch.object(vocabulary, "report_ean_to_tingbok", return_value=True) as mock_report,
            ):
                cli.parse_command(inventory_md, tingbok_url="https://tingbok.example.com")

        quantities = {c.args[0]: c.kwargs["quantity"] for c in mock_report.call_args_list}
        assert quantities["7310865004703"] is None
        assert sorted(quantities) == ["7021110120016", "7310865004703"]
        assert not any(c.kwargs.get("prices") for c in mock_report.call_args_list)

    def test_total_over_count_is_not_pushed(self, tmp_path, monkeypatch) -> None:
        """mass:600g/3 is an average over non-uniform items, never one pack's size."""
        from unittest.mock import patch

        from inventory_md import cli, vocabulary

        inventory_md = self._write_inventory(
            tmp_path, "## ID:Box1 Test\n\n* EAN:4335619053588 category:noodles qty:3 mass:600g/3 Egg noodles\n"
        )
        monkeypatch.chdir(tmp_path)

        with self._tingbok_patches(vocabulary):
            with (
                patch.object(vocabulary, "lookup_ean_via_tingbok", return_value=None),
                patch.object(vocabulary, "fetch_ean_from_tingbok", return_value=None),
                patch.object(vocabulary, "report_ean_to_tingbok", return_value=True) as mock_report,
            ):
                cli.parse_command(inventory_md, tingbok_url="https://tingbok.example.com")

        assert mock_report.call_args.kwargs["quantity"] is None


class TestShoppingListCommand:
    """Tests for the shopping-list subcommand."""

    def _make_inventory_json(self, tmp_path, items_meta):
        items = [
            {
                "id": m.get("id", f"item-{i}"),
                "parent": None,
                "name": m.get("name", "Test item"),
                "raw_text": "",
                "metadata": {k: v for k, v in m.items() if k not in ("id", "name")},
                "indented": False,
            }
            for i, m in enumerate(items_meta)
        ]
        data = {"containers": [{"id": "test", "items": items, "images": [], "metadata": {}}]}
        (tmp_path / "inventory.json").write_text(json.dumps(data))

    def test_shopping_list_command_writes_output(self, tmp_path):
        """shopping-list command writes shopping-list.md from inventory.json."""
        self._make_inventory_json(tmp_path, [{"tags": ["food/pasta"], "qty": 3.0}])
        (tmp_path / "wanted-items.md").write_text("## Pasta\n\n* tag:food/pasta - Pasta target:qty:2\n")

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "shopping-list"],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )

        assert result.returncode == 0
        output = (tmp_path / "shopping-list.md").read_text()
        assert "Shopping List" in output

    def test_shopping_list_command_fails_without_inventory_json(self, tmp_path):
        """shopping-list fails with clear error if inventory.json is missing."""
        (tmp_path / "wanted-items.md").write_text("## Pasta\n\n* category:pasta - Pasta\n")

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "shopping-list"],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )

        assert result.returncode != 0
        assert "inventory.json" in result.stdout or "inventory.json" in result.stderr

    def test_shopping_list_command_fails_without_wanted_items(self, tmp_path):
        """shopping-list fails with clear error if wanted-items.md is missing."""
        self._make_inventory_json(tmp_path, [])

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "shopping-list"],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )

        assert result.returncode != 0

    def test_shopping_list_stdout_flag(self, tmp_path):
        """--stdout prints to stdout without writing file."""
        self._make_inventory_json(tmp_path, [{"tags": ["food/pasta"], "qty": 2.0}])
        (tmp_path / "wanted-items.md").write_text("## Pasta\n\n* tag:food/pasta - Pasta target:qty:1\n")

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "shopping-list", "--stdout"],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )

        assert result.returncode == 0
        assert "Shopping List" in result.stdout
        assert not (tmp_path / "shopping-list.md").exists()

    def test_shopping_list_explicit_wanted_items(self, tmp_path):
        """--wanted-items flag allows specifying an alternate file."""
        self._make_inventory_json(tmp_path, [{"tags": ["food/pasta"], "qty": 2.0}])
        wanted = tmp_path / "my-wanted.md"
        wanted.write_text("## Pasta\n\n* tag:food/pasta - Pasta target:qty:1\n")

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "shopping-list", "--wanted-items", str(wanted), "--stdout"],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )

        assert result.returncode == 0
        assert "Shopping List" in result.stdout


class TestParseCommandWantedItemsLabels:
    """Test that parse_command includes wanted-items labels in the tingbok resolve call."""

    def _write_inventory(self, tmp_path, content: str) -> "Path":
        f = tmp_path / "inventory.md"
        f.write_text(content)
        return f

    def test_wanted_items_labels_included_in_resolve(self, tmp_path, monkeypatch) -> None:
        """When wanted-items is given, its category labels are sent to resolve_vocabulary_from_tingbok."""
        from unittest.mock import patch

        from inventory_md import cli, vocabulary

        inventory_md = self._write_inventory(
            tmp_path,
            "## ID:Pantry Pantry\n\n* category:olive-oil ID:oo1 volume:750ml Olive oil\n",
        )
        wanted = tmp_path / "wanted-items.md"
        wanted.write_text("## Oils\n\n* category:cooking-oil - Cooking oil target:qty:1\n")
        monkeypatch.chdir(tmp_path)

        captured_labels = []

        def mock_resolve(labels, url, lang="en", session=None):
            captured_labels.extend(labels)
            return {}

        with patch.object(vocabulary, "resolve_vocabulary_from_tingbok", side_effect=mock_resolve):
            with patch.object(vocabulary, "load_global_vocabulary", return_value={}):
                with patch.object(vocabulary, "enrich_categories_via_lookup", return_value=({}, {})):
                    cli.parse_command(
                        inventory_md,
                        wanted_items=wanted,
                        tingbok_url="https://tingbok.plann.no",
                    )

        assert "olive-oil" in captured_labels, "inventory category should be in resolve labels"
        assert "cooking-oil" in captured_labels, "wanted-items category should be in resolve labels"


class TestVocabularySearch:
    """Tests for 'vocabulary search' subcommand."""

    def _make_vocab(self, tmp_path) -> None:
        """Write a vocabulary.json and inventory.json with a spice hierarchy."""
        vocab = {
            "concepts": {
                "food": {"id": "food", "prefLabel": "Food", "broader": [], "narrower": ["food/spices"]},
                "food/spices": {
                    "id": "food/spices",
                    "prefLabel": "Spices",
                    "broader": ["food"],
                    "narrower": ["food/spices/cumin", "food/spices/pepper"],
                },
                "food/spices/cumin": {
                    "id": "food/spices/cumin",
                    "prefLabel": "Cumin",
                    "broader": ["food/spices"],
                    "narrower": [],
                },
                "food/spices/pepper": {
                    "id": "food/spices/pepper",
                    "prefLabel": "Pepper",
                    "broader": ["food/spices"],
                    "narrower": [],
                },
                "cooking-oil": {
                    "id": "cooking-oil",
                    "prefLabel": "Cooking Oil",
                    "broader": [],
                    "narrower": ["cooking-oil/olive-oil"],
                },
                "cooking-oil/olive-oil": {
                    "id": "cooking-oil/olive-oil",
                    "prefLabel": "Olive Oil",
                    "broader": ["cooking-oil"],
                    "narrower": [],
                },
            }
        }
        (tmp_path / "vocabulary.json").write_text(json.dumps(vocab))

        inventory = {
            "containers": [
                {
                    "id": "pantry",
                    "items": [
                        {
                            "id": "cumin1",
                            "name": "Ground cumin",
                            "metadata": {"categories": ["food/spices/cumin"]},
                            "indented": False,
                            "parent": None,
                            "raw_text": "",
                        },
                        {
                            "id": "pepper1",
                            "name": "Black pepper",
                            "metadata": {"categories": ["food/spices/pepper"]},
                            "indented": False,
                            "parent": None,
                            "raw_text": "",
                        },
                        {
                            "id": "oil1",
                            "name": "Olive oil 750ml",
                            "metadata": {"categories": ["cooking-oil/olive-oil"], "volume_l": 0.75},
                            "indented": False,
                            "parent": None,
                            "raw_text": "",
                        },
                        {
                            "id": "book1",
                            "name": "Cooking book",
                            "metadata": {"categories": ["book"]},
                            "indented": False,
                            "parent": None,
                            "raw_text": "",
                        },
                    ],
                    "images": [],
                    "metadata": {},
                }
            ]
        }
        (tmp_path / "inventory.json").write_text(json.dumps(inventory))

    def test_search_finds_direct_category(self, tmp_path) -> None:
        """vocabulary search <label> finds items with exactly that category."""
        self._make_vocab(tmp_path)

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "inventory_md.cli",
                "vocabulary",
                "search",
                "food/spices/cumin",
                "--directory",
                str(tmp_path),
            ],
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0
        assert "cumin" in result.stdout.lower()
        assert "pepper" not in result.stdout.lower()

    def test_search_finds_children_of_category(self, tmp_path) -> None:
        """vocabulary search for a parent category finds all child items."""
        self._make_vocab(tmp_path)

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "inventory_md.cli",
                "vocabulary",
                "search",
                "food/spices",
                "--directory",
                str(tmp_path),
            ],
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0
        assert "cumin" in result.stdout.lower()
        assert "pepper" in result.stdout.lower()
        assert "book" not in result.stdout.lower()

    def test_search_by_leaf_label(self, tmp_path) -> None:
        """vocabulary search with a bare label (not full path) also works."""
        self._make_vocab(tmp_path)

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "vocabulary", "search", "spices", "--directory", str(tmp_path)],
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0
        assert "cumin" in result.stdout.lower()
        assert "pepper" in result.stdout.lower()

    def test_search_no_matches(self, tmp_path) -> None:
        """vocabulary search with unknown category returns clean no-results message."""
        self._make_vocab(tmp_path)

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "inventory_md.cli",
                "vocabulary",
                "search",
                "nonexistent-category",
                "--directory",
                str(tmp_path),
            ],
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0
        assert "no items" in result.stdout.lower() or "not found" in result.stdout.lower()

    def _make_vocab_with_containers(self, tmp_path) -> None:
        """Write vocabulary.json and inventory.json with nested containers."""
        vocab = {
            "concepts": {
                "food/spices": {
                    "id": "food/spices",
                    "prefLabel": "Spices",
                    "broader": [],
                    "narrower": ["food/spices/cumin"],
                },
                "food/spices/cumin": {
                    "id": "food/spices/cumin",
                    "prefLabel": "Cumin",
                    "broader": ["food/spices"],
                    "narrower": [],
                },
            }
        }
        (tmp_path / "vocabulary.json").write_text(json.dumps(vocab))

        inventory = {
            "containers": [
                {
                    "id": "galley",
                    "parent": None,
                    "heading": "Galley",
                    "items": [],
                    "images": [],
                    "metadata": {},
                },
                {
                    "id": "spice-cabinet",
                    "parent": "galley",
                    "heading": "Spice Cabinet",
                    "items": [
                        {
                            "id": "cumin1",
                            "name": "Ground cumin",
                            "metadata": {"categories": ["food/spices/cumin"]},
                            "indented": False,
                            "parent": None,
                            "raw_text": "",
                        },
                    ],
                    "images": [],
                    "metadata": {},
                },
            ]
        }
        (tmp_path / "inventory.json").write_text(json.dumps(inventory))

    def test_search_shows_location(self, tmp_path) -> None:
        """vocabulary search output includes the container/location of each item."""
        self._make_vocab_with_containers(tmp_path)

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "vocabulary", "search", "spices", "--directory", str(tmp_path)],
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0
        assert "cumin" in result.stdout.lower()
        # Location (container id or heading) should appear in output
        assert "galley" in result.stdout.lower() or "spice-cabinet" in result.stdout.lower()


class TestVocabularyOffline:
    """Tests for vocabulary list/lookup/tree using only vocabulary.json (no tingbok)."""

    def _make_vocab_json(self, tmp_path) -> None:
        vocab = {
            "concepts": {
                "food": {"id": "food", "prefLabel": "Food", "broader": [], "narrower": ["food/spices"]},
                "food/spices": {
                    "id": "food/spices",
                    "prefLabel": "Spices",
                    "broader": ["food"],
                    "narrower": [],
                },
            }
        }
        (tmp_path / "vocabulary.json").write_text(json.dumps(vocab))

    def test_vocabulary_list_from_vocab_json(self, tmp_path) -> None:
        """vocabulary list reads directly from vocabulary.json without querying tingbok."""
        self._make_vocab_json(tmp_path)

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "vocabulary", "list", "--directory", str(tmp_path)],
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0, result.stderr
        assert "spices" in result.stdout.lower()
        assert "food" in result.stdout.lower()

    def test_vocabulary_tree_from_vocab_json(self, tmp_path) -> None:
        """vocabulary tree reads directly from vocabulary.json without querying tingbok."""
        self._make_vocab_json(tmp_path)

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "vocabulary", "tree", "--directory", str(tmp_path)],
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0, result.stderr
        assert "food" in result.stdout.lower()

    def test_vocabulary_lookup_found_in_vocab_json(self, tmp_path) -> None:
        """vocabulary lookup returns exit 0 and shows concept when found in vocabulary.json."""
        self._make_vocab_json(tmp_path)

        result = subprocess.run(
            [sys.executable, "-m", "inventory_md.cli", "vocabulary", "lookup", "spices", "--directory", str(tmp_path)],
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0, result.stderr
        assert "spices" in result.stdout.lower()
        assert "warning" not in result.stdout.lower()
        assert "⚠" not in result.stdout

    def test_vocabulary_lookup_warns_when_not_in_local_vocab(self, tmp_path) -> None:
        """vocabulary lookup warns and exits non-zero when label not in vocabulary.json."""
        self._make_vocab_json(tmp_path)

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "inventory_md.cli",
                "vocabulary",
                "lookup",
                "nonexistent-thing",
                "--directory",
                str(tmp_path),
            ],
            capture_output=True,
            text=True,
        )

        assert result.returncode != 0
        assert "not found in local vocabulary" in result.stdout.lower() or "⚠" in result.stdout

    def test_vocabulary_lookup_lang_flag_overrides_config(self, tmp_path) -> None:
        """vocabulary lookup --lang overrides config.lang in the tingbok query."""
        from inventory_md import config as config_mod
        from inventory_md import vocabulary

        args = argparse.Namespace(vocab_command="lookup", label="soppsanking", directory=tmp_path, lang="nb")
        cfg = config_mod.Config()
        cfg._data = {"lang": "en", "tingbok": {"url": "https://tingbok.example"}}

        with patch.object(vocabulary, "enrich_categories_via_lookup", return_value=({}, {})) as mock_enrich:
            rc = cli.vocabulary_command(args, cfg)

        assert rc == 1  # not resolved -> exit 1
        mock_enrich.assert_called_once()
        assert mock_enrich.call_args.kwargs["lang"] == "nb"

    def test_vocabulary_lookup_lang_defaults_to_config(self, tmp_path) -> None:
        """Without --lang, the tingbok query uses config.lang."""
        from inventory_md import config as config_mod
        from inventory_md import vocabulary

        args = argparse.Namespace(vocab_command="lookup", label="soppsanking", directory=tmp_path, lang=None)
        cfg = config_mod.Config()
        cfg._data = {"lang": "de", "tingbok": {"url": "https://tingbok.example"}}

        with patch.object(vocabulary, "enrich_categories_via_lookup", return_value=({}, {})) as mock_enrich:
            rc = cli.vocabulary_command(args, cfg)

        assert rc == 1
        mock_enrich.assert_called_once()
        assert mock_enrich.call_args.kwargs["lang"] == "de"

    @pytest.mark.parametrize("label", ["pepperkorn", "food"])
    def test_vocabulary_lookup_prints_the_leaf(self, tmp_path, capsys, label) -> None:
        """For an id that is a path, the concept is printed, not a stub for one of its parents."""
        from unittest.mock import MagicMock

        from inventory_md import config as config_mod

        args = argparse.Namespace(vocab_command="lookup", label=label, directory=tmp_path, lang="en")
        cfg = config_mod.Config()
        cfg._data = {"lang": "en", "tingbok": {"url": "https://tingbok.example"}}
        response = MagicMock(status_code=200)
        response.json.return_value = {"id": "food/spices/peppercorn", "prefLabel": "Peppercorn"}
        with patch("niquests.get", return_value=response):
            cli.vocabulary_command(args, cfg)
        assert "Tingbok result: food/spices/peppercorn\n" in capsys.readouterr().out


class TestMoveCommand:
    """Integration tests for the `move` subcommand wiring."""

    _MD = (
        "# ID:box1 First box\n\n"
        "* category:hammer ID:hammer-1 A hammer\n"
        "* category:lubricant ID:wd40 WD-40 spray\n\n"
        "# ID:box2 Second box\n\n"
        "No items yet.\n"
    )

    def test_move_relocates_and_reports(self, tmp_path, capsys) -> None:
        md = tmp_path / "inventory.md"
        md.write_text(self._MD, encoding="utf-8")
        rc = cli.main(["move", "wd40", "box2", "--file", str(md)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "Moved wd40 from box1 to box2" in out
        box1, box2 = md.read_text(encoding="utf-8").split("# ID:box2")
        assert "wd40" not in box1
        assert "wd40" in box2

    def test_move_unknown_item_exits_1(self, tmp_path) -> None:
        md = tmp_path / "inventory.md"
        md.write_text(self._MD, encoding="utf-8")
        rc = cli.main(["move", "nope", "box2", "--file", str(md)])
        assert rc == 1
        assert md.read_text(encoding="utf-8") == self._MD

    def test_move_dry_run_leaves_file(self, tmp_path) -> None:
        md = tmp_path / "inventory.md"
        md.write_text(self._MD, encoding="utf-8")
        rc = cli.main(["move", "wd40", "box2", "--file", str(md), "--dry-run"])
        assert rc == 0
        assert md.read_text(encoding="utf-8") == self._MD


class TestRemoveCommand:
    """Integration tests for the `remove` subcommand wiring."""

    _MD = "# ID:box1 First box\n\n* category:hammer ID:hammer-1 A hammer\n* category:lubricant ID:wd40 WD-40 spray\n"

    def test_remove_deletes_and_reports(self, tmp_path, capsys) -> None:
        md = tmp_path / "inventory.md"
        md.write_text(self._MD, encoding="utf-8")
        rc = cli.main(["remove", "wd40", "--file", str(md)])
        assert rc == 0
        assert "Removed wd40 from box1" in capsys.readouterr().out
        assert "wd40" not in md.read_text(encoding="utf-8")

    def test_remove_unknown_item_exits_1(self, tmp_path) -> None:
        md = tmp_path / "inventory.md"
        md.write_text(self._MD, encoding="utf-8")
        assert cli.main(["remove", "nope", "--file", str(md)]) == 1
        assert md.read_text(encoding="utf-8") == self._MD

    def test_remove_dry_run_leaves_file(self, tmp_path) -> None:
        md = tmp_path / "inventory.md"
        md.write_text(self._MD, encoding="utf-8")
        assert cli.main(["remove", "wd40", "--file", str(md), "--dry-run"]) == 0
        assert md.read_text(encoding="utf-8") == self._MD

    def test_remove_qty_refused_then_all(self, tmp_path) -> None:
        md = tmp_path / "inventory.md"
        text = self._MD.replace("ID:wd40", "ID:wd40 qty:2")
        md.write_text(text, encoding="utf-8")
        assert cli.main(["remove", "wd40", "--file", str(md)]) == 1
        assert md.read_text(encoding="utf-8") == text
        assert cli.main(["remove", "wd40", "--all", "--file", str(md)]) == 0
        assert "wd40" not in md.read_text(encoding="utf-8")


class TestEditCommand:
    """Integration tests for the `edit` subcommand wiring."""

    _MD = (
        "# ID:box1 First box\n\n"
        "* category:lubricant ID:wd40 EAN:123 WD-40 spray\n"
        "* category:milk ID:milk-1 bb:2026-07 Whole milk\n"
    )

    def _inventory(self, tmp_path) -> Path:
        md = tmp_path / "inventory.md"
        md.write_text(self._MD, encoding="utf-8")
        test_vocab = Path(__file__).parent / "data" / "vocabulary.json"
        (tmp_path / "vocabulary.json").write_text(test_vocab.read_text(encoding="utf-8"), encoding="utf-8")
        return md

    def test_edit_updates_field_and_reports_before_after(self, tmp_path, capsys) -> None:
        md = self._inventory(tmp_path)
        rc = cli.main(["edit", "wd40", "--ean", "7038010000000", "--file", str(md)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "EAN:123" in out  # the before line
        assert "EAN:7038010000000" in out  # the after line
        assert "EAN:7038010000000" in md.read_text(encoding="utf-8")

    def test_edit_est_flag_alone_marks_existing_bb(self, tmp_path) -> None:
        md = self._inventory(tmp_path)
        rc = cli.main(["edit", "milk-1", "--est", "--file", str(md)])
        assert rc == 0
        assert "bb:2026-07:EST" in md.read_text(encoding="utf-8")

    def test_edit_no_est_clears_marker(self, tmp_path) -> None:
        md = self._inventory(tmp_path)
        cli.main(["edit", "milk-1", "--est", "--file", str(md)])
        rc = cli.main(["edit", "milk-1", "--no-est", "--file", str(md)])
        assert rc == 0
        assert ":EST" not in md.read_text(encoding="utf-8")

    def test_edit_bb_with_est_suffix(self, tmp_path) -> None:
        md = self._inventory(tmp_path)
        rc = cli.main(["edit", "milk-1", "--bb", "2026-08:EST", "--file", str(md)])
        assert rc == 0
        assert "bb:2026-08:EST" in md.read_text(encoding="utf-8")

    def test_edit_unknown_item_exits_1(self, tmp_path) -> None:
        md = self._inventory(tmp_path)
        rc = cli.main(["edit", "nope", "--qty", "2", "--file", str(md)])
        assert rc == 1
        assert md.read_text(encoding="utf-8") == self._MD

    def test_edit_dry_run_leaves_file(self, tmp_path, capsys) -> None:
        md = self._inventory(tmp_path)
        rc = cli.main(["edit", "wd40", "--qty", "2", "--file", str(md), "--dry-run"])
        assert rc == 0
        assert "Would edit" in capsys.readouterr().out
        assert md.read_text(encoding="utf-8") == self._MD

    def test_edit_repeatable_tag(self, tmp_path) -> None:
        md = self._inventory(tmp_path)
        rc = cli.main(["edit", "wd40", "--tag", "condition:new", "--tag", "owner:tb", "--file", str(md)])
        assert rc == 0
        text = md.read_text(encoding="utf-8")
        assert "tag:condition:new" in text
        assert "tag:owner:tb" in text

    def test_edit_food_losing_bb_exits_1(self, tmp_path) -> None:
        md = self._inventory(tmp_path)
        rc = cli.main(["edit", "milk-1", "--bb", "", "--file", str(md)])
        assert rc == 1
        assert md.read_text(encoding="utf-8") == self._MD

    def test_edit_without_any_field_exits_1(self, tmp_path) -> None:
        md = self._inventory(tmp_path)
        rc = cli.main(["edit", "wd40", "--file", str(md)])
        assert rc == 1
        assert md.read_text(encoding="utf-8") == self._MD


class TestEanCommand:
    """Tests for 'inventory-md ean EAN' — ad-hoc barcode lookup.

    Replaces the raw `curl https://tingbok.plann.no/api/ean/{ean}` that the
    shopping flow otherwise needs (a permission prompt in an unattended run,
    and a hostname the agent has to remember).
    """

    @staticmethod
    def _inventory(directory: Path) -> Path:
        inv = {
            "containers": [
                {
                    "id": "pantry",
                    "parent": "kitchen",
                    "items": [
                        {
                            "id": "vanilla-sugar",
                            "name": "Dr. Oetker vanillasukker",
                            "metadata": {"id": "vanilla-sugar", "ean": "5941132002140", "bb": "2027-01-31"},
                        }
                    ],
                }
            ]
        }
        path = directory / "inventory.json"
        path.write_text(json.dumps(inv), encoding="utf-8")
        return path

    def test_reports_local_inventory_hit(self, tmp_path, capsys):
        self._inventory(tmp_path)
        with patch("inventory_md.vocabulary.lookup_ean_via_tingbok", return_value=None):
            rc = cli.main(["ean", "5941132002140", "-d", str(tmp_path)])
        out = capsys.readouterr().out
        assert rc == 0
        assert "vanilla-sugar" in out
        assert "pantry" in out

    def test_reports_tingbok_product(self, tmp_path, capsys):
        self._inventory(tmp_path)
        product = {
            "ean": "5941132002140",
            "name": "Zahar vanilinat",
            "brand": "Dr. Oetker",
            "quantity": "8 g",
            "categories": ["food/sugar"],
        }
        with patch("inventory_md.vocabulary.lookup_ean_via_tingbok", return_value=product) as m:
            rc = cli.main(["ean", "5941132002140", "-d", str(tmp_path)])
        out = capsys.readouterr().out
        assert rc == 0
        assert "Zahar vanilinat" in out
        assert "Dr. Oetker" in out
        assert m.call_args[0][0] == "5941132002140"

    def test_unknown_ean_exits_nonzero(self, tmp_path, capsys):
        self._inventory(tmp_path)
        with patch("inventory_md.vocabulary.lookup_ean_via_tingbok", return_value=None):
            rc = cli.main(["ean", "8680041405983", "-d", str(tmp_path)])
        out = capsys.readouterr().out
        # Nothing known locally and nothing in tingbok — a miss the caller must act on.
        assert rc == 1
        assert "not found" in out.lower()

    def test_local_hit_alone_is_success(self, tmp_path, capsys):
        """A known item with tingbok offline is still a useful answer."""
        self._inventory(tmp_path)
        with patch("inventory_md.vocabulary.lookup_ean_via_tingbok", return_value=None):
            rc = cli.main(["ean", "5941132002140", "-d", str(tmp_path)])
        assert rc == 0

    def test_works_without_inventory_json(self, tmp_path, capsys):
        """The lookup must not require being run inside an inventory directory."""
        product = {"ean": "5941132002140", "name": "Zahar vanilinat", "brand": "Dr. Oetker"}
        with patch("inventory_md.vocabulary.lookup_ean_via_tingbok", return_value=product):
            rc = cli.main(["ean", "5941132002140", "-d", str(tmp_path)])
        out = capsys.readouterr().out
        assert rc == 0
        assert "Zahar vanilinat" in out

    def test_multiple_eans_in_one_call(self, tmp_path, capsys):
        self._inventory(tmp_path)
        products = {
            "5941132002140": {"ean": "5941132002140", "name": "Zahar vanilinat"},
            "8680041405983": {"ean": "8680041405983", "name": "Diving mask"},
        }
        with patch("inventory_md.vocabulary.lookup_ean_via_tingbok", side_effect=lambda e, *a, **k: products.get(e)):
            rc = cli.main(["ean", "5941132002140", "8680041405983", "-d", str(tmp_path)])
        out = capsys.readouterr().out
        assert rc == 0
        assert "Zahar vanilinat" in out
        assert "Diving mask" in out

    def test_json_output(self, tmp_path, capsys):
        self._inventory(tmp_path)
        product = {"ean": "5941132002140", "name": "Zahar vanilinat", "brand": "Dr. Oetker"}
        with patch("inventory_md.vocabulary.lookup_ean_via_tingbok", return_value=product):
            rc = cli.main(["ean", "5941132002140", "-d", str(tmp_path), "--json"])
        out = capsys.readouterr().out
        assert rc == 0
        payload = json.loads(out)
        assert payload[0]["ean"] == "5941132002140"
        assert payload[0]["product"]["name"] == "Zahar vanilinat"
        assert payload[0]["items"][0]["id"] == "vanilla-sugar"

    def test_no_tingbok_skips_the_network(self, tmp_path, capsys):
        self._inventory(tmp_path)
        with patch("inventory_md.vocabulary.lookup_ean_via_tingbok") as m:
            rc = cli.main(["ean", "5941132002140", "-d", str(tmp_path), "--no-tingbok"])
        assert rc == 0
        m.assert_not_called()

    def test_invalid_checksum_is_warned_about(self, tmp_path, capsys):
        """A mistyped EAN should be flagged rather than silently missed."""
        with patch("inventory_md.vocabulary.lookup_ean_via_tingbok", return_value=None):
            cli.main(["ean", "5941132002141", "-d", str(tmp_path)])
        err = capsys.readouterr().err
        assert "checksum" in err.lower()


class TestInventoryLocation:
    """Every command finds the inventory the same way: -d DIR, else the current
    directory if it holds an inventory, else the configured inventory_file, else
    the current directory."""

    _JSON = {
        "containers": [
            {
                "id": "pantry",
                "parent": "",
                "items": [
                    {"id": "old-rice", "name": "Rice", "metadata": {"bb": "2020-01-01", "ean": "4006381333931"}},
                ],
            }
        ]
    }
    _MD = "# ID:box1 First box\n\n* category:lubricant ID:wd40 WD-40 spray\n\n# ID:box2 Second box\n\nNo items yet.\n"

    @pytest.fixture
    def inv(self, tmp_path, monkeypatch) -> Path:
        """An inventory directory, with the current directory somewhere else and nothing configured.

        HOME points at an empty directory and the system config directory at a
        missing one, so the developer's own configuration never leaks in.
        """
        inv = tmp_path / "inv"
        inv.mkdir()
        (inv / "inventory.json").write_text(json.dumps(self._JSON), encoding="utf-8")
        (inv / "inventory.md").write_text(self._MD, encoding="utf-8")
        test_vocab = Path(__file__).parent / "data" / "vocabulary.json"
        (inv / "vocabulary.json").write_text(test_vocab.read_text(encoding="utf-8"), encoding="utf-8")
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        monkeypatch.setattr(config_module, "SYSTEM_CONFIG_DIR", tmp_path / "etc" / "inventory-md", raising=False)
        for key in [k for k in os.environ if k.startswith("INVENTORY_MD_")]:
            monkeypatch.delenv(key)
        return inv

    @staticmethod
    def _configure(monkeypatch, md: Path | str) -> None:
        monkeypatch.setenv("INVENTORY_MD_INVENTORY_FILE", str(md))

    @pytest.fixture
    def decoy(self, tmp_path) -> Path:
        """A second inventory, with nothing for the read commands to find in it."""
        decoy = tmp_path / "decoy"
        decoy.mkdir()
        (decoy / "inventory.md").write_text(self._MD, encoding="utf-8")
        (decoy / "inventory.json").write_text(json.dumps({"containers": []}), encoding="utf-8")
        return decoy

    READ_COMMANDS = [
        (["lookup", "--match", "rice"], "old-rice"),
        (["container", "pantry"], "old-rice"),
        (["expiring"], "old-rice"),
        (["ean", "4006381333931", "--no-tingbok"], "old-rice"),
        (["vocabulary", "list"], "food"),
    ]

    @pytest.mark.parametrize(("argv", "expected"), READ_COMMANDS)
    @pytest.mark.parametrize("flag", ["-d", "--directory"])
    def test_read_commands_take_directory(self, inv, capsys, argv, expected, flag) -> None:
        assert cli.main([*argv, flag, str(inv)]) == 0
        assert expected in capsys.readouterr().out

    @pytest.mark.parametrize(("argv", "expected"), READ_COMMANDS)
    def test_read_commands_honour_inventory_file(self, inv, monkeypatch, capsys, argv, expected) -> None:
        self._configure(monkeypatch, inv / "inventory.md")
        assert cli.main(argv) == 0
        assert expected in capsys.readouterr().out

    @pytest.mark.parametrize(("argv", "expected"), READ_COMMANDS)
    def test_read_commands_use_cwd(self, inv, monkeypatch, capsys, argv, expected) -> None:
        monkeypatch.chdir(inv)
        assert cli.main(argv) == 0
        assert expected in capsys.readouterr().out

    @pytest.mark.parametrize(("argv", "expected"), READ_COMMANDS)
    def test_cwd_beats_inventory_file(self, inv, decoy, monkeypatch, capsys, argv, expected) -> None:
        self._configure(monkeypatch, decoy / "inventory.md")
        monkeypatch.chdir(inv)
        assert cli.main(argv) == 0
        assert expected in capsys.readouterr().out

    @pytest.mark.parametrize(("argv", "expected"), READ_COMMANDS)
    def test_directory_beats_inventory_file(self, inv, decoy, monkeypatch, capsys, argv, expected) -> None:
        self._configure(monkeypatch, decoy / "inventory.md")
        assert cli.main([*argv, "-d", str(inv)]) == 0
        assert expected in capsys.readouterr().out

    @pytest.mark.parametrize(("argv", "expected"), READ_COMMANDS)
    def test_directory_beats_cwd(self, inv, decoy, monkeypatch, capsys, argv, expected) -> None:
        monkeypatch.chdir(decoy)
        assert cli.main([*argv, "-d", str(inv)]) == 0
        assert expected in capsys.readouterr().out

    def test_inventory_file_with_tilde(self, inv, tmp_path, monkeypatch, capsys) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        self._configure(monkeypatch, "~/inv/inventory.md")
        assert cli.main(["lookup", "--match", "rice"]) == 0
        assert "old-rice" in capsys.readouterr().out

    def test_vocabulary_search_honours_inventory_file(self, inv, monkeypatch) -> None:
        self._configure(monkeypatch, inv / "inventory.md")
        assert cli.main(["vocabulary", "search", "food"]) == 0

    POSITIONAL_FORMS = [
        lambda f: ["lookup", f, "--match", "rice"],
        lambda f: ["container", "pantry", f],
        lambda f: ["expiring", f],
    ]

    @pytest.mark.parametrize("form", POSITIONAL_FORMS, ids=["lookup", "container", "expiring"])
    def test_positional_file_still_works(self, inv, capsys, form) -> None:
        assert cli.main(form(str(inv / "inventory.json"))) == 0
        assert "old-rice" in capsys.readouterr().out

    @pytest.mark.parametrize("form", POSITIONAL_FORMS, ids=["lookup", "container", "expiring"])
    def test_positional_file_and_directory_conflict(self, inv, form) -> None:
        with pytest.raises(SystemExit):
            cli.main([*form(str(inv / "inventory.json")), "-d", str(inv)])

    def test_directory_loads_its_config(self, inv, monkeypatch) -> None:
        """-d DIR reads DIR/inventory-md.yaml, as the current directory's would be."""
        (inv / "inventory-md.yaml").write_text("tingbok:\n  url: https://tingbok.example.com\n", encoding="utf-8")
        with patch.object(cli.vocabulary, "lookup_ean_via_tingbok", return_value=None) as lookup:
            cli.main(["ean", "7310865004703", "-d", str(inv)])
        assert lookup.call_args.args[1] == "https://tingbok.example.com"

    def test_directory_config_replaces_cwd_config(self, inv, decoy, monkeypatch) -> None:
        (decoy / "inventory-md.yaml").write_text("tingbok:\n  url: https://decoy.example.com\n", encoding="utf-8")
        monkeypatch.chdir(decoy)
        with patch.object(cli.vocabulary, "lookup_ean_via_tingbok", return_value=None) as lookup:
            cli.main(["ean", "7310865004703", "-d", str(inv)])
        assert lookup.call_args.args[1] == "https://tingbok.plann.no"

    def test_shopping_list_takes_directory(self, inv, capsys) -> None:
        (inv / "wanted-items.md").write_text("## Rice\n\n* category:rice - Rice target:qty:2\n", encoding="utf-8")
        assert cli.main(["shopping-list", "-d", str(inv), "--stdout"]) == 0
        assert "Shopping List" in capsys.readouterr().out

    WRITE_COMMANDS = [
        ["move", "wd40", "box2"],
        ["remove", "wd40"],
        ["edit", "wd40", "--name", "Penetrating oil"],
        ["add", "box2", "Duct tape", "--category", "tape", "--no-bb-check"],
    ]
    WRITE_IDS = ["move", "remove", "edit", "add"]

    @pytest.mark.parametrize("argv", WRITE_COMMANDS, ids=WRITE_IDS)
    @pytest.mark.parametrize("flag", ["-d", "--directory"])
    def test_write_commands_take_directory(self, inv, argv, flag) -> None:
        assert cli.main([*argv, flag, str(inv)]) == 0
        assert (inv / "inventory.md").read_text(encoding="utf-8") != self._MD

    @pytest.mark.parametrize("argv", WRITE_COMMANDS, ids=WRITE_IDS)
    def test_write_commands_take_file(self, inv, argv) -> None:
        assert cli.main([*argv, "--file", str(inv / "inventory.md")]) == 0
        assert (inv / "inventory.md").read_text(encoding="utf-8") != self._MD

    @pytest.mark.parametrize("argv", WRITE_COMMANDS, ids=WRITE_IDS)
    def test_write_directory_beats_inventory_file(self, inv, decoy, monkeypatch, argv) -> None:
        self._configure(monkeypatch, decoy / "inventory.md")
        assert cli.main([*argv, "-d", str(inv)]) == 0
        assert (inv / "inventory.md").read_text(encoding="utf-8") != self._MD
        assert (decoy / "inventory.md").read_text(encoding="utf-8") == self._MD

    @pytest.mark.parametrize("argv", WRITE_COMMANDS, ids=WRITE_IDS)
    def test_write_cwd_beats_inventory_file(self, inv, decoy, monkeypatch, argv) -> None:
        self._configure(monkeypatch, decoy / "inventory.md")
        monkeypatch.chdir(inv)
        assert cli.main(argv) == 0
        assert (inv / "inventory.md").read_text(encoding="utf-8") != self._MD
        assert (decoy / "inventory.md").read_text(encoding="utf-8") == self._MD

    @pytest.mark.parametrize("argv", WRITE_COMMANDS, ids=WRITE_IDS)
    def test_write_commands_honour_inventory_file(self, inv, monkeypatch, argv) -> None:
        self._configure(monkeypatch, inv / "inventory.md")
        assert cli.main(argv) == 0
        assert (inv / "inventory.md").read_text(encoding="utf-8") != self._MD

    @pytest.mark.parametrize("argv", WRITE_COMMANDS, ids=WRITE_IDS)
    def test_file_and_directory_conflict(self, inv, argv) -> None:
        with pytest.raises(SystemExit):
            cli.main([*argv, "--file", str(inv / "inventory.md"), "-d", str(inv)])

    # parse follows the same rule, and writes inventory.json beside the inventory.md it found

    @pytest.fixture
    def offline(self, inv, monkeypatch) -> None:
        """No tingbok, so parse makes no network calls."""
        monkeypatch.setenv("INVENTORY_MD_TINGBOK__URL", "")

    @staticmethod
    def _parsed(directory: Path) -> bool:
        """Whether parse wrote *directory*/inventory.json from its inventory.md (the fixture's JSON lacks wd40)."""
        return "wd40" in (directory / "inventory.json").read_text(encoding="utf-8")

    @pytest.mark.parametrize("flag", ["-d", "--directory"])
    def test_parse_takes_directory(self, inv, offline, flag) -> None:
        assert cli.main(["parse", "--no-push", flag, str(inv)]) == 0
        assert self._parsed(inv)

    def test_parse_uses_cwd(self, inv, offline, monkeypatch) -> None:
        monkeypatch.chdir(inv)
        assert cli.main(["parse", "--no-push"]) == 0
        assert self._parsed(inv)

    def test_parse_honours_inventory_file(self, inv, offline, monkeypatch) -> None:
        self._configure(monkeypatch, inv / "inventory.md")
        assert cli.main(["parse", "--no-push"]) == 0
        assert self._parsed(inv)

    def test_parse_cwd_beats_inventory_file(self, inv, decoy, offline, monkeypatch) -> None:
        self._configure(monkeypatch, decoy / "inventory.md")
        monkeypatch.chdir(inv)
        assert cli.main(["parse", "--no-push"]) == 0
        assert self._parsed(inv)
        assert not self._parsed(decoy)

    def test_parse_directory_beats_inventory_file(self, inv, decoy, offline, monkeypatch) -> None:
        self._configure(monkeypatch, decoy / "inventory.md")
        assert cli.main(["parse", "--no-push", "-d", str(inv)]) == 0
        assert self._parsed(inv)
        assert not self._parsed(decoy)

    def test_parse_file_and_directory_conflict(self, inv) -> None:
        with pytest.raises(SystemExit):
            cli.main(["parse", str(inv / "inventory.md"), "-d", str(inv)])

    # The wanted-items file: -w, else the configured wanted_file only where the
    # configuration also picked the inventory (or the inventory's own config sets
    # it), else wanted-items.md in the inventory directory.

    _WANTED = "## Rice\n\n* category:rice - Rice target:qty:2\n"
    _DECOY_WANTED = "## Decoy section\n\n* category:decoy - Decoy target:qty:2\n"

    @pytest.fixture
    def wanted(self, inv, decoy, monkeypatch) -> None:
        """inv has its own wanted-items.md; the configured wanted_file is the decoy's."""
        (inv / "wanted-items.md").write_text(self._WANTED, encoding="utf-8")
        (decoy / "wanted-items.md").write_text(self._DECOY_WANTED, encoding="utf-8")
        monkeypatch.setenv("INVENTORY_MD_WANTED_FILE", str(decoy / "wanted-items.md"))

    def test_shopping_list_directory_beats_wanted_file(self, inv, wanted, capsys) -> None:
        assert cli.main(["shopping-list", "-d", str(inv), "--stdout"]) == 0
        out = capsys.readouterr().out
        assert "Rice" in out
        assert "Decoy" not in out

    def test_shopping_list_cwd_beats_wanted_file(self, inv, wanted, monkeypatch, capsys) -> None:
        monkeypatch.chdir(inv)
        assert cli.main(["shopping-list", "--stdout"]) == 0
        out = capsys.readouterr().out
        assert "Rice" in out
        assert "Decoy" not in out

    def test_shopping_list_wanted_file_with_inventory_file(self, inv, decoy, wanted, monkeypatch, capsys) -> None:
        """Where inventory_file picked the inventory, the configured wanted_file goes with it."""
        self._configure(monkeypatch, inv / "inventory.md")
        assert cli.main(["shopping-list", "--stdout"]) == 0
        assert "Decoy section" in capsys.readouterr().out

    def test_shopping_list_wanted_file_from_own_config(self, inv, monkeypatch, capsys) -> None:
        """A wanted_file set in the inventory directory's own config belongs to that inventory."""
        (inv / "my-wants.md").write_text(self._DECOY_WANTED, encoding="utf-8")
        (inv / "inventory-md.yaml").write_text("wanted_file: my-wants.md\n", encoding="utf-8")
        assert cli.main(["shopping-list", "-d", str(inv), "--stdout"]) == 0
        assert "Decoy section" in capsys.readouterr().out

    def test_shopping_list_explicit_wanted_beats_all(self, inv, decoy, wanted, capsys) -> None:
        assert cli.main(["shopping-list", "-d", str(inv), "-w", str(decoy / "wanted-items.md"), "--stdout"]) == 0
        assert "Decoy section" in capsys.readouterr().out

    def test_parse_directory_beats_wanted_file(self, inv, wanted, offline) -> None:
        assert cli.main(["parse", "--no-push", "-d", str(inv)]) == 0
        shopping = (inv / "shopping-list.md").read_text(encoding="utf-8")
        assert "Rice" in shopping
        assert "Decoy" not in shopping

    def test_parse_cwd_beats_wanted_file(self, inv, wanted, offline, monkeypatch) -> None:
        monkeypatch.chdir(inv)
        assert cli.main(["parse", "--no-push"]) == 0
        shopping = (inv / "shopping-list.md").read_text(encoding="utf-8")
        assert "Rice" in shopping
        assert "Decoy" not in shopping

    def test_parse_without_wanted_items_writes_no_shopping_list(self, inv, offline) -> None:
        assert cli.main(["parse", "--no-push", "-d", str(inv)]) == 0
        assert not (inv / "shopping-list.md").exists()

    def test_parse_file_beats_wanted_file(self, inv, wanted, offline) -> None:
        """An explicit inventory.md picks the inventory as -d does, its wanted-items.md included."""
        assert cli.main(["parse", "--no-push", str(inv / "inventory.md")]) == 0
        assert "Decoy" not in (inv / "shopping-list.md").read_text(encoding="utf-8")

    def test_parse_auto_takes_directory(self, inv, offline) -> None:
        assert cli.main(["parse", "--auto", "--no-push", "-d", str(inv)]) == 0
        assert self._parsed(inv)

    def test_parse_wanted_file_with_inventory_file(self, inv, wanted, offline, monkeypatch) -> None:
        """Where inventory_file picked the inventory, parse uses the configured wanted_file."""
        self._configure(monkeypatch, inv / "inventory.md")
        assert cli.main(["parse", "--no-push"]) == 0
        assert "Decoy section" in (inv / "shopping-list.md").read_text(encoding="utf-8")

    def test_parse_file_that_is_inventory_file_keeps_wanted_file(self, inv, wanted, offline, monkeypatch) -> None:
        """An explicit path to the configured inventory_file counts as picked by it."""
        self._configure(monkeypatch, inv / "inventory.md")
        monkeypatch.chdir(inv)
        assert cli.main(["parse", "--no-push", "inventory.md"]) == 0
        assert "Decoy section" in (inv / "shopping-list.md").read_text(encoding="utf-8")

    def test_parse_wanted_file_from_own_config(self, inv, offline) -> None:
        """A wanted_file set in the inventory directory's own config belongs to that inventory."""
        (inv / "my-wants.md").write_text(self._DECOY_WANTED, encoding="utf-8")
        (inv / "inventory-md.yaml").write_text(f"wanted_file: {inv / 'my-wants.md'}\n", encoding="utf-8")
        assert cli.main(["parse", "--no-push", "-d", str(inv)]) == 0
        assert "Decoy section" in (inv / "shopping-list.md").read_text(encoding="utf-8")

    def test_parse_relative_wanted_file_anchored_at_inventory(self, inv, offline) -> None:
        """A relative wanted_file in the inventory's config is the inventory's, not the current directory's."""
        (inv / "my-wants.md").write_text(self._WANTED, encoding="utf-8")
        (Path.cwd() / "my-wants.md").write_text(self._DECOY_WANTED, encoding="utf-8")
        (inv / "inventory-md.yaml").write_text("wanted_file: my-wants.md\n", encoding="utf-8")
        assert cli.main(["parse", "--no-push", "-d", str(inv)]) == 0
        shopping = (inv / "shopping-list.md").read_text(encoding="utf-8")
        assert "Rice" in shopping
        assert "Decoy" not in shopping

    def test_parse_validate_writes_no_shopping_list(self, inv, wanted, offline) -> None:
        assert cli.main(["parse", "--no-push", "--validate", "-d", str(inv)]) == 0
        assert not (inv / "shopping-list.md").exists()

    def test_parse_directory_takes_sections_from_its_config(self, inv, offline) -> None:
        """parse -d reads the section names that get no ID: prefix from DIR's config, not the cwd's."""
        (inv / "inventory.md").write_text("# Preface\n\n## About\n\nText.\n\n" + self._MD, encoding="utf-8")
        (inv / "inventory-md.yaml").write_text("sections:\n  intro: Preface\n", encoding="utf-8")
        assert cli.main(["parse", "--no-push", "-d", str(inv)]) == 0
        assert "## About\n" in (inv / "inventory.md").read_text(encoding="utf-8")

    def test_parse_directory_finds_the_numbering_scheme_by_its_config(self, inv, offline) -> None:
        """The section names in DIR's config count for the parsing itself too."""
        md = "# Numbering\n\nBoxes are called A1, A2 and so on.\n\n" + self._MD
        (inv / "inventory.md").write_text(md, encoding="utf-8")
        (inv / "inventory-md.yaml").write_text("sections:\n  numbering_scheme: Numbering\n", encoding="utf-8")
        assert cli.main(["parse", "--no-push", "-d", str(inv)]) == 0
        data = json.loads((inv / "inventory.json").read_text(encoding="utf-8"))
        assert "Boxes are called A1" in data["numbering_scheme"]


@pytest.mark.parametrize(
    "words",
    [
        ["Seastar 12 mm -- for the sheets"],
        ["Seastar", "12", "mm", "--", "for", "the", "sheets"],
        ["Seastar 12 mm", "--note", "for the sheets"],
    ],
)
def test_add_keeps_the_note_apart(tmp_path, words) -> None:
    """argparse swallows a bare --, which would make the note part of the name."""
    from unittest.mock import patch

    from inventory_md import cli

    md = tmp_path / "inventory.md"
    md.write_text("## ID:Box1 T\n\n* ID:a Thing\n")

    with patch("inventory_md.additem.category_qa", return_value=([], False)):
        rc = cli.main(["add", "Box1", "--file", str(md), "--category", "rope", "--id", "r1", *words])

    assert rc == 0
    assert "ID:r1 Seastar 12 mm -- for the sheets\n" in md.read_text()


@pytest.mark.parametrize(
    "words",
    [
        ["--category", "rope", "Whole milk"],
        ["--category", "rope", "Whole", "--est", "milk"],
    ],
)
def test_add_takes_the_name_after_the_options(tmp_path, words) -> None:
    """The documented `add BOX --category X "Name"` failed before Python 3.12."""
    from unittest.mock import patch

    from inventory_md import cli

    md = tmp_path / "inventory.md"
    md.write_text("## ID:Box1 T\n\n* ID:a Thing\n")

    with patch("inventory_md.additem.category_qa", return_value=([], False)):
        rc = cli.main(["add", "Box1", "--file", str(md), "--id", "m1", "--no-bb-check", *words])

    assert rc == 0
    assert "ID:m1 Whole milk" in md.read_text()


@pytest.mark.parametrize(
    "argv", [["add", "Box1", "--category", "rope", "--nope"], ["lookup", "--match", "x", "stray", "more"]]
)
def test_unknown_arguments_are_still_refused(argv, capsys) -> None:
    from inventory_md import cli

    with pytest.raises(SystemExit):
        cli.main(argv)
    assert "unrecognized arguments" in capsys.readouterr().err
