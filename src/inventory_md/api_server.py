#!/usr/bin/env python3
"""
FastAPI server for inventory chatbot with Claude integration.

Provides conversational interface for querying inventory.
"""

import json
import logging
import os
import re
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import moveitem, queries, removeitem
from .parser import find_container_section

# Global inventory data
inventory_data: dict | None = None
inventory_path: Path | None = None
aliases: dict | None = None


# --- Security helpers ---


def sanitize_path_component(name: str, max_length: int = 100) -> str:
    """
    Sanitize a string for safe use as a path component.

    Removes path separators, parent directory references, and other dangerous characters.
    Raises ValueError if the result is empty or invalid.

    Args:
        name: The string to sanitize
        max_length: Maximum allowed length (default 100)

    Returns:
        Sanitized string safe for use in file paths

    Raises:
        ValueError: If the input cannot be sanitized to a valid path component
    """
    if not name:
        raise ValueError("Path component cannot be empty")

    # Remove path separators and null bytes
    sanitized = re.sub(r"[/\\:\x00]", "", name)

    # Remove parent directory references
    sanitized = sanitized.replace("..", "")

    # Remove leading/trailing dots and spaces
    sanitized = sanitized.strip(". ")

    # Limit length
    sanitized = sanitized[:max_length]

    if not sanitized:
        raise ValueError("Path component cannot be empty after sanitization")

    # Additional check: ensure it doesn't start with a dot (hidden file)
    if sanitized.startswith("."):
        sanitized = sanitized.lstrip(".")

    if not sanitized:
        raise ValueError("Invalid path component")

    return sanitized


def validate_container_id(container_id: str) -> str:
    """
    Validate and sanitize a container ID.

    Container IDs should be alphanumeric with optional hyphens/underscores.

    Args:
        container_id: The container ID to validate

    Returns:
        The validated container ID

    Raises:
        ValueError: If the container ID is invalid
    """
    if not container_id:
        raise ValueError("Container ID cannot be empty")

    # Allow alphanumeric, hyphens, underscores
    if not re.match(r"^[A-Za-z0-9_-]+$", container_id):
        raise ValueError(f"Invalid container ID: {container_id}")

    if len(container_id) > 50:
        raise ValueError("Container ID too long (max 50 characters)")

    return container_id


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Load inventory and aliases on startup."""
    global inventory_data, inventory_path, aliases

    # Look for inventory.json in current directory
    inventory_path = Path.cwd() / "inventory.json"
    if not inventory_path.exists():
        print(f"⚠️  Warning: inventory.json not found at {inventory_path}")
        print("   Server will start but chatbot won't work until inventory.json is available")
    else:
        with open(inventory_path, encoding="utf-8") as f:
            inventory_data = json.load(f)
        print(f"✅ Loaded inventory: {len(inventory_data.get('containers', []))} containers")

    # Load aliases
    aliases_path = Path.cwd() / "aliases.json"
    if aliases_path.exists():
        with open(aliases_path, encoding="utf-8") as f:
            aliases = json.load(f)
        print(f"✅ Loaded {len(aliases)} search aliases")
    else:
        print("⚠️  aliases.json not found, search aliases disabled")
        aliases = {}

    yield

    # Cleanup
    inventory_data = None


def require_auth(authorization: str | None = Header(default=None)) -> None:
    """FastAPI dependency: enforce Bearer token when API_TOKEN env var is set.

    If API_TOKEN is not configured the server runs open (local / trusted-LAN use).
    Set API_TOKEN in /etc/inventory-md/<instance>.conf to require authentication.
    """
    expected = os.environ.get("API_TOKEN")
    if not expected:
        return
    if authorization != f"Bearer {expected}":
        raise HTTPException(status_code=401, detail="Unauthorized")


app = FastAPI(title="Inventory Chatbot Server", lifespan=lifespan)

# Configure CORS from environment variable
# CORS_ORIGINS can be a comma-separated list of origins, or "*" for development
_cors_origins_env = os.environ.get("CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000")
if _cors_origins_env == "*":
    _cors_origins = ["*"]
    _cors_credentials = False  # Cannot use credentials with wildcard
else:
    _cors_origins = [origin.strip() for origin in _cors_origins_env.split(",") if origin.strip()]
    _cors_credentials = True

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_cors_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatMessage(BaseModel):
    """Chat message from user."""

    message: str
    model: str = "claude-haiku-4-5-20251001"  # Default to cheapest model


class ChatResponse(BaseModel):
    """Chat response from Claude."""

    response: str


# Tool definitions for Claude
INVENTORY_TOOLS = [
    {
        "name": "search_inventory",
        "description": "Search the inventory for items, containers, or content matching a query. Returns relevant containers and items.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query - can be item name, container ID, tag, or description text",
                }
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_container",
        "description": "Get detailed information about a specific container by its ID",
        "input_schema": {
            "type": "object",
            "properties": {
                "container_id": {"type": "string", "description": "The container ID (e.g., 'A23', 'H11', 'Box5')"}
            },
            "required": ["container_id"],
        },
    },
    {
        "name": "list_containers",
        "description": "List all containers, optionally filtered by location/parent, tags, or prefix",
        "input_schema": {
            "type": "object",
            "properties": {
                "parent": {"type": "string", "description": "Filter by parent location (e.g., 'Garasje', 'Loft')"},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Filter by tags (e.g., ['winter', 'sport'])",
                },
                "prefix": {"type": "string", "description": "Filter by container ID prefix (e.g., 'A', 'H', 'C')"},
            },
        },
    },
    {
        "name": "add_item",
        "description": "Add a new item to a specific container. This modifies the inventory permanently.",
        "input_schema": {
            "type": "object",
            "properties": {
                "container_id": {
                    "type": "string",
                    "description": "The container ID to add the item to (e.g., 'A23', 'H11')",
                },
                "item_description": {"type": "string", "description": "Description of the item to add"},
                "tags": {"type": "string", "description": "Optional comma-separated tags (e.g., 'elektronikk,hjem')"},
            },
            "required": ["container_id", "item_description"],
        },
    },
    {
        "name": "remove_item",
        "description": "Remove an item from a container. This modifies the inventory permanently.",
        "input_schema": {
            "type": "object",
            "properties": {
                "container_id": {"type": "string", "description": "The container ID to remove the item from"},
                "item_description": {
                    "type": "string",
                    "description": "Description of the item to remove (or part of it)",
                },
            },
            "required": ["container_id", "item_description"],
        },
    },
    {
        "name": "move_item",
        "description": "Move an item from one container to another. This removes the item from the source container and adds it to the destination container.",
        "input_schema": {
            "type": "object",
            "properties": {
                "source_container_id": {
                    "type": "string",
                    "description": "The container ID to move the item from (e.g., 'A23', 'H11')",
                },
                "destination_container_id": {
                    "type": "string",
                    "description": "The container ID to move the item to (e.g., 'B05', 'C12')",
                },
                "item_description": {
                    "type": "string",
                    "description": "Description of the item to move (or part of it)",
                },
                "tags": {
                    "type": "string",
                    "description": "Optional comma-separated tags for the item in the new location",
                },
            },
            "required": ["source_container_id", "destination_container_id", "item_description"],
        },
    },
    {
        "name": "add_todo",
        "description": "Add a change request or task to TODO.md. Use this when a request is too complex to handle directly or requires manual intervention (e.g., moving photos, reorganizing containers, complex metadata changes).",
        "input_schema": {
            "type": "object",
            "properties": {
                "task_description": {
                    "type": "string",
                    "description": "Detailed description of the task or change request",
                },
                "priority": {
                    "type": "string",
                    "description": "Priority level: low, medium, or high",
                    "enum": ["low", "medium", "high"],
                },
            },
            "required": ["task_description"],
        },
    },
]


def expand_query_with_aliases(query: str) -> list[str]:
    """Expand query with aliases. Returns list of search terms including query and all aliases."""
    if not aliases:
        return [query]

    query_lower = query.lower()
    search_terms = [query_lower]

    # Check if query matches any alias key
    if query_lower in aliases:
        search_terms.extend([a.lower() for a in aliases[query_lower]])

    return list(set(search_terms))  # Remove duplicates


def search_inventory(query: str) -> dict:
    """Search inventory for matching containers and items."""
    if not inventory_data:
        return {"error": "Inventory not loaded"}

    # Expand query with aliases
    search_terms = expand_query_with_aliases(query)

    results = {"matching_containers": [], "matching_items": []}

    for container in inventory_data.get("containers", []):
        container_match = False

        # Check container ID, heading, description with all search terms
        for term in search_terms:
            if (
                term in container.get("id", "").lower()
                or term in container.get("heading", "").lower()
                or term in container.get("description", "").lower()
            ):
                container_match = True
                break

        # Check tags
        if not container_match and container.get("metadata", {}).get("tags"):
            for tag in container["metadata"]["tags"]:
                for term in search_terms:
                    if term in tag.lower():
                        container_match = True
                        break
                if container_match:
                    break

        # Check items
        matching_items_in_container = []
        for item in container.get("items", []):
            item_text = queries.item_text(item) or item.get("raw_text", "")
            for term in search_terms:
                if term in item_text.lower():
                    matching_items_in_container.append(item_text)
                    container_match = True
                    break  # Don't add same item multiple times

        if container_match:
            results["matching_containers"].append(
                {
                    "id": container.get("id"),
                    "heading": container.get("heading"),
                    "parent": container.get("parent"),
                    "description": container.get("description"),
                    "tags": container.get("metadata", {}).get("tags", []),
                    "item_count": len(container.get("items", [])),
                    "image_count": len(container.get("images", [])),
                    "matching_items": matching_items_in_container[:5],  # Limit to 5
                }
            )

    return results


def get_container(container_id: str) -> dict:
    """Get detailed information about a container."""
    if not inventory_data:
        return {"error": "Inventory not loaded"}

    for container in inventory_data.get("containers", []):
        if container.get("id", "").lower() == container_id.lower():
            # Return full container info
            return {
                "id": container.get("id"),
                "heading": container.get("heading"),
                "parent": container.get("parent"),
                "description": container.get("description"),
                "metadata": container.get("metadata", {}),
                "items": [queries.item_text(item) or item.get("raw_text") for item in container.get("items", [])],
                "image_count": len(container.get("images", [])),
                "images": container.get("images", [])[:3],  # First 3 images
            }

    return {"error": f"Container '{container_id}' not found"}


def list_containers(parent: str | None = None, tags: list | None = None, prefix: str | None = None) -> dict:
    """List containers with optional filters."""
    if not inventory_data:
        return {"error": "Inventory not loaded"}

    containers = []

    for container in inventory_data.get("containers", []):
        # Apply filters
        if parent:
            container_parent = container.get("parent") or ""
            if container_parent.lower() != parent.lower():
                continue

        if prefix and not (container.get("id") or "").startswith(prefix):
            continue

        if tags:
            container_tags = container.get("metadata", {}).get("tags", [])
            if not any(tag.lower() in [t.lower() for t in container_tags] for tag in tags):
                continue

        containers.append(
            {
                "id": container.get("id"),
                "heading": container.get("heading"),
                "parent": container.get("parent"),
                "tags": container.get("metadata", {}).get("tags", []),
                "item_count": len(container.get("items", [])),
                "image_count": len(container.get("images", [])),
            }
        )

    return {
        "count": len(containers),
        "containers": containers[:50],  # Limit to 50
    }


def reload_inventory() -> bool:
    """Reload inventory.json after markdown changes."""
    global inventory_data

    if not inventory_path or not inventory_path.exists():
        return False

    try:
        with open(inventory_path, encoding="utf-8") as f:
            inventory_data = json.load(f)
        return True
    except Exception as e:
        print(f"❌ Error reloading inventory: {e}")
        return False


def git_pull() -> bool:
    """Pull latest changes from remote before making modifications.

    This reduces the chance of conflicts by ensuring we have the latest
    version before making changes.
    """
    if not inventory_path:
        return False

    import subprocess

    try:
        inventory_dir = inventory_path.parent
        safe_dir_option = ["-c", f"safe.directory={inventory_dir}"]

        # Check if there's a remote configured
        result = subprocess.run(["git", *safe_dir_option, "remote"], cwd=inventory_dir, capture_output=True)

        if not result.stdout.decode().strip():
            # No remote configured, nothing to pull
            return True

        # Pull latest changes
        result = subprocess.run(["git", *safe_dir_option, "pull", "--ff-only"], cwd=inventory_dir, capture_output=True)

        if result.returncode == 0:
            stdout = result.stdout.decode().strip()
            if "Already up to date" not in stdout:
                print(f"✅ Git pull: {stdout}")
                # Reload inventory after pull in case files changed
                reload_inventory()
            return True
        else:
            stderr = result.stderr.decode() if result.stderr else ""
            if "Not possible to fast-forward" in stderr or "diverged" in stderr:
                print("⚠️  Git pull failed: branches have diverged. Manual merge needed.")
            else:
                print(f"⚠️  Git pull failed: {stderr.strip()}")
            return False

    except Exception as e:
        print(f"⚠️  Git pull failed: {e}")
        return False


def git_commit(message: str) -> bool:
    """Create a git commit for inventory changes."""
    if not inventory_path:
        return False

    import subprocess

    try:
        inventory_dir = inventory_path.parent

        # Build git command with safe.directory set inline (avoids modifying global config)
        # This allows the service user to operate on directories owned by other users
        safe_dir_option = ["-c", f"safe.directory={inventory_dir}"]

        # Add changes (inventory.md, inventory.json, photo-listings/, resized/)
        # Note: photos/ is typically in .gitignore and should not be added
        subprocess.run(
            ["git", *safe_dir_option, "add", "inventory.md", "inventory.json", "photo-listings/", "resized/"],
            cwd=inventory_dir,
            check=False,  # Don't fail if some files don't exist
            capture_output=True,
        )

        # Commit with message
        result = subprocess.run(
            ["git", *safe_dir_option, "commit", "-m", message], cwd=inventory_dir, capture_output=True
        )

        if result.returncode == 0:
            print(f"✅ Git commit: {message}")

            # Try to push to remote
            push_result = subprocess.run(["git", *safe_dir_option, "push"], cwd=inventory_dir, capture_output=True)

            if push_result.returncode == 0:
                print("✅ Git push successful")
            else:
                # Push failed - log but don't fail the operation
                stderr = push_result.stderr.decode() if push_result.stderr else ""
                if "rejected" in stderr or "non-fast-forward" in stderr:
                    print("⚠️  Git push rejected - pull needed. Resolve conflicts on laptop.")
                elif "No configured push destination" in stderr or "no upstream" in stderr:
                    print("ℹ️  No git remote configured - commits are local only")
                else:
                    print(f"ℹ️  Git push failed: {stderr.strip()}")

            return True
        else:
            # Check if it's just "nothing to commit"
            stderr = result.stderr.decode() if result.stderr else ""
            stdout = result.stdout.decode() if result.stdout else ""
            output = stderr + stdout
            if "nothing to commit" in output or "no changes added" in output:
                print("ℹ️  Git commit skipped: no changes")
                return True  # Not an error
            else:
                print(f"ℹ️  Git commit skipped: {output.strip()}")
                return False

    except subprocess.CalledProcessError as e:
        # Should not happen since we use check=False, but keep for safety
        stderr = e.stderr.decode() if e.stderr else "unknown error"
        print(f"ℹ️  Git commit skipped: {stderr}")
        return False
    except Exception as e:
        print(f"⚠️  Git commit failed: {e}")
        return False


def add_child_to_item(container_id: str, parent_item: str, child_description: str) -> dict:
    """Add a child item to a parent item, promoting the parent to a container if needed."""
    if not inventory_path:
        return {"error": "Inventory path not set"}

    markdown_path = inventory_path.parent / "inventory.md"
    if not markdown_path.exists():
        return {"error": "inventory.md not found"}

    # Pull latest changes before modifying
    git_pull()

    try:
        # Read markdown file
        with open(markdown_path, encoding="utf-8") as f:
            lines = f.readlines()

        # Find the parent container
        _cs = find_container_section(lines, container_id)
        if _cs is None:
            return {"error": f"Container ID:{container_id} not found"}
        container_line_idx, container_section_end, container_level = _cs

        # Check if parent item already exists as a container (heading)
        parent_id = None
        parent_container_idx = None

        # Look for parent as a heading first
        for i in range(container_line_idx + 1, container_section_end):
            if lines[i].startswith("## ") and parent_item.lower() in lines[i].lower():
                parent_container_idx = i
                if "ID:" in lines[i]:
                    parent_id = lines[i].split("ID:")[1].split()[0]
                break

        # If parent not found as heading, look for it as a bullet item
        parent_bullet_idx = None
        if parent_container_idx is None:
            for i in range(container_line_idx + 1, container_section_end):
                if lines[i].startswith("* ") and parent_item.lower() in lines[i].lower():
                    parent_bullet_idx = i
                    break

        # Case 1: Parent is already a container (has heading)
        if parent_container_idx is not None:
            if parent_id is None:
                return {"error": f"Parent heading '{parent_item}' has no ID: token — cannot add child"}
            result = add_item_to_container(parent_id, child_description, None)
            if "error" in result:
                return result
            return {"success": True, "message": f"Added child '{child_description}' to {parent_id}", "promoted": False}

        # Case 2: Parent is a bullet item - need to promote it
        if parent_bullet_idx is not None:
            # Extract or generate ID from parent item
            parent_text = lines[parent_bullet_idx].strip()[2:]  # Remove "* "

            # Try to extract ID from the item text (e.g., "ID:D01 - description")
            if "ID:" in parent_text or "id:" in parent_text.lower():
                # Extract ID
                import re

                match = re.search(r"[Ii][Dd]:(\S+)", parent_text)
                if match:
                    parent_id = match.group(1)
                    # Remove ID: prefix from description
                    parent_desc = re.sub(r"[Ii][Dd]:\S+\s*-?\s*", "", parent_text).strip()
                else:
                    # Generate ID from first word
                    parent_id = parent_text.split()[0] if parent_text else "Item"
                    parent_desc = parent_text
            else:
                # Generate ID from first word or first few characters
                parent_id = parent_text.split()[0][:10] if parent_text else "Item"
                parent_desc = parent_text

            # Create new heading for promoted parent
            new_heading = f"## ID:{parent_id} {parent_desc}\n"
            new_child_item = f"* {child_description}\n"

            # Insert new heading and child at the bullet position
            lines[parent_bullet_idx] = new_heading
            lines.insert(parent_bullet_idx + 1, "\n")
            lines.insert(parent_bullet_idx + 2, new_child_item)
            lines.insert(parent_bullet_idx + 3, "\n")

            # Write back
            with open(markdown_path, "w", encoding="utf-8") as f:
                f.writelines(lines)

            # Regenerate JSON and photo listings
            from inventory_md import parser

            data = parser.parse_inventory(markdown_path)
            parser.save_json(data, inventory_path)
            parser.generate_photo_listings(markdown_path.parent)

            # Reload
            reload_inventory()

            # Git commit
            git_commit(f"Promote {parent_id} and add child: {child_description}")

            return {
                "success": True,
                "message": f"Promoted '{parent_item}' to container {parent_id} and added child",
                "promoted": True,
                "container_id": parent_id,
            }

        return {"error": f"Parent item '{parent_item}' not found in container {container_id}"}

    except Exception as e:
        return {"error": f"Failed to add child item: {str(e)}"}


def add_item_to_container(container_id: str, item_description: str, tags: str | None = None) -> dict:
    """Add an item to a container by modifying the markdown file."""
    if not inventory_path:
        return {"error": "Inventory path not set"}

    markdown_path = inventory_path.parent / "inventory.md"
    if not markdown_path.exists():
        return {"error": "inventory.md not found"}

    # Pull latest changes before modifying
    git_pull()

    try:
        # Read markdown file
        with open(markdown_path, encoding="utf-8") as f:
            lines = f.readlines()

        # Find the container (can be # or ## heading)
        _cs = find_container_section(lines, container_id)
        if _cs is None:
            return {"error": f"Container ID:{container_id} not found in markdown"}
        container_line_idx = _cs[0]

        # Find where to insert the item (after the header, before next ## or end)
        insert_idx = container_line_idx + 1

        # Skip blank lines and description
        while insert_idx < len(lines) and (
            lines[insert_idx].strip() == "" or not lines[insert_idx].startswith(("*", "#"))
        ):
            insert_idx += 1

        # Create the item line
        if tags:
            item_line = f"* tag:{tags} {item_description}\n"
        else:
            item_line = f"* {item_description}\n"

        # Insert the item
        lines.insert(insert_idx, item_line)

        # Write back to file
        with open(markdown_path, "w", encoding="utf-8") as f:
            f.writelines(lines)

        # Regenerate JSON and photo listings
        from inventory_md import parser

        data = parser.parse_inventory(markdown_path)
        parser.save_json(data, inventory_path)
        parser.generate_photo_listings(markdown_path.parent)

        # Reload inventory data
        reload_inventory()

        # Git commit
        git_commit(f"Add item to {container_id}: {item_description}")

        return {
            "success": True,
            "message": f"Added '{item_description}' to container {container_id}",
            "container_id": container_id,
            "item": item_description,
        }

    except Exception as e:
        return {"error": f"Failed to add item: {str(e)}"}


def remove_container(container_id: str) -> dict:
    """Remove a container from the inventory by removing its section from the markdown file."""
    if not inventory_path:
        return {"error": "Inventory path not set"}

    markdown_path = inventory_path.parent / "inventory.md"
    if not markdown_path.exists():
        return {"error": "inventory.md not found"}

    # Pull latest changes before modifying
    git_pull()

    try:
        # Read markdown file
        with open(markdown_path, encoding="utf-8") as f:
            lines = f.readlines()

        # Find the container section (can be # or ## heading)
        _cs = find_container_section(lines, container_id)
        if _cs is None:
            return {"error": f"Container ID:{container_id} not found"}
        container_start_idx, container_end_idx, _ = _cs

        # Remove the container section
        del lines[container_start_idx:container_end_idx]

        # Write back
        with open(markdown_path, "w", encoding="utf-8") as f:
            f.writelines(lines)

        # Regenerate JSON and photo listings
        from inventory_md import parser

        data = parser.parse_inventory(markdown_path)
        parser.save_json(data, inventory_path)
        parser.generate_photo_listings(markdown_path.parent)

        # Reload
        reload_inventory()

        # Git commit
        git_commit(f"Remove container {container_id}")

        return {"success": True, "message": f"Removed container {container_id}", "container_id": container_id}

    except Exception as e:
        return {"error": f"Failed to remove container: {str(e)}"}


_ITEM_ID_RE = re.compile(r"(?:^|\s)ID:(\S+)")


def _find_item_line(lines: list[str], container_id: str, item_description: str) -> tuple[int, str | None] | dict:
    """Index of the first top-level item in ``container_id`` matching
    ``item_description`` (case-insensitive substring), plus its ``ID:`` if it
    has one; an ``{"error": ...}`` dict when there is no such container or item."""
    _cs = find_container_section(lines, container_id)
    if _cs is None:
        return {"error": f"Container ID:{container_id} not found"}
    container_line_idx, container_section_end, _ = _cs
    for i in range(container_line_idx + 1, container_section_end):
        if lines[i].startswith("* ") and item_description.lower() in lines[i].lower():
            m = _ITEM_ID_RE.search(lines[i])
            return i, m.group(1) if m else None
    return {"error": f"Item '{item_description}' not found in container {container_id}"}


def _refresh_after_write(markdown_path: Path, commit_message: str) -> None:
    """Regenerate JSON and photo listings, reload, and commit after inventory.md changed."""
    from inventory_md import parser

    data = parser.parse_inventory(markdown_path)
    parser.save_json(data, inventory_path)
    parser.generate_photo_listings(markdown_path.parent)
    reload_inventory()
    git_commit(commit_message)


def remove_item_from_container(container_id: str, item_description: str) -> dict:
    """Remove an item from a container by modifying the markdown file.

    An ``ID:``-tagged item goes through :func:`removeitem.remove_item`, so its
    sub-bullets go with it and a bullet holding other ID'd items is refused.
    The whole line is removed whatever its ``qty`` — the API has always done so.
    """
    if not inventory_path:
        return {"error": "Inventory path not set"}

    markdown_path = inventory_path.parent / "inventory.md"
    if not markdown_path.exists():
        return {"error": "inventory.md not found"}

    # Pull latest changes before modifying
    git_pull()

    try:
        with open(markdown_path, encoding="utf-8") as f:
            lines = f.readlines()

        found = _find_item_line(lines, container_id, item_description)
        if isinstance(found, dict):
            return found
        index, item_id = found
        removed_item_text = lines[index][2:].strip()

        if item_id:
            result = removeitem.remove_item(markdown_path, item_id=item_id, remove_all=True)
            if result.errors:
                return {"error": "; ".join(result.errors)}
        else:
            del lines[index]
            with open(markdown_path, "w", encoding="utf-8") as f:
                f.writelines(lines)

        _refresh_after_write(markdown_path, f"Remove item from {container_id}: {removed_item_text[:50]}")

        return {
            "success": True,
            "message": f"Removed '{removed_item_text}' from container {container_id}",
            "container_id": container_id,
            "removed_item": removed_item_text,
        }

    except Exception as e:
        return {"error": f"Failed to remove item: {str(e)}"}


def add_todo(task_description: str, priority: str = "medium") -> dict:
    """Add a task or change request to TODO.md."""
    if not inventory_path:
        return {"error": "Inventory path not set"}

    todo_path = inventory_path.parent / "TODO.md"

    # Pull latest changes before modifying
    git_pull()

    try:
        # Read existing TODO.md or create new one
        if todo_path.exists():
            with open(todo_path, encoding="utf-8") as f:
                content = f.read()
        else:
            content = "# TODO\n\nInventory change requests and tasks.\n\n"

        # Add timestamp
        from datetime import datetime

        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")

        # Format priority marker
        priority_marker = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(priority, "🟡")

        # Append new task
        new_task = f"\n## {priority_marker} {timestamp}\n\n{task_description}\n"
        content += new_task

        # Write back
        with open(todo_path, "w", encoding="utf-8") as f:
            f.write(content)

        # Commit to git
        git_commit(f"Add TODO: {task_description[:50]}{'...' if len(task_description) > 50 else ''}")

        return {
            "success": True,
            "message": f"Added task to TODO.md with priority: {priority} (committed to git)",
            "task": task_description,
        }

    except Exception as e:
        return {"error": f"Failed to add TODO: {str(e)}"}


def _move_id_item(
    markdown_path: Path, item_id: str, source_container_id: str, destination_container_id: str, tags: str | None
) -> dict:
    """Move ``item_id`` with :func:`moveitem.move_item`, refusing a copy of the
    ID found outside ``source_container_id``."""
    check = moveitem.move_item(markdown_path, item_id=item_id, container_id=destination_container_id, dry_run=True)
    if check.errors:
        return {"error": "; ".join(check.errors)}
    if check.from_container != source_container_id:
        return {
            "error": f"ID:{item_id} is first found in container {check.from_container}, "
            f"not {source_container_id}; is the ID duplicated?"
        }
    result = moveitem.move_item(markdown_path, item_id=item_id, container_id=destination_container_id)
    if result.errors:
        return {"error": "; ".join(result.errors)}
    if tags:
        lines = markdown_path.read_text(encoding="utf-8").split("\n")
        block = moveitem.find_item_block(lines, item_id)
        if block is not None:
            line = lines[block[0]]
            bullet_end = len(line) - len(line.lstrip()) + 2
            lines[block[0]] = f"{line[:bullet_end]}tag:{tags} {line[bullet_end:]}"
            markdown_path.write_text("\n".join(lines), encoding="utf-8")
    moved = result.item_line.strip()[2:] if result.item_line else item_id
    _refresh_after_write(
        markdown_path, f"Move item from {source_container_id} to {destination_container_id}: {moved[:50]}"
    )
    return {
        "success": True,
        "message": f"Moved '{moved}' from {source_container_id} to {destination_container_id}",
        "source": source_container_id,
        "destination": destination_container_id,
        "item": moved,
    }


def move_item(
    source_container_id: str, destination_container_id: str, item_description: str, tags: str | None = None
) -> dict:
    """Move an item from one container to another.

    An ``ID:``-tagged item is relocated by :func:`moveitem.move_item`, carrying
    its sub-bullets along, and ``tags`` are prefixed to its line; a free-text
    item is removed and re-added by text.
    """
    if inventory_path:
        markdown_path = inventory_path.parent / "inventory.md"
        if markdown_path.exists():
            git_pull()
            try:
                found = _find_item_line(
                    markdown_path.read_text(encoding="utf-8").splitlines(), source_container_id, item_description
                )
                if isinstance(found, dict):
                    return {"error": f"Failed to remove item from {source_container_id}: {found['error']}"}
                _, item_id = found
                if item_id:
                    return _move_id_item(markdown_path, item_id, source_container_id, destination_container_id, tags)
            except Exception as e:
                return {"error": f"Failed to move item: {str(e)}"}

    # First, remove from source
    remove_result = remove_item_from_container(source_container_id, item_description)
    if "error" in remove_result:
        return {"error": f"Failed to remove item from {source_container_id}: {remove_result['error']}"}

    # Get the actual removed item text (in case it was a partial match)
    removed_item = remove_result.get("removed_item", item_description)

    # Then add to destination
    add_result = add_item_to_container(destination_container_id, removed_item, tags)
    if "error" in add_result:
        # Try to restore the item to the source container
        restore_result = add_item_to_container(source_container_id, removed_item, None)
        if "error" in restore_result:
            return {
                "error": f"Failed to add item to {destination_container_id} and could not restore: {add_result['error']}"
            }
        return {
            "error": f"Failed to add item to {destination_container_id}, restored to {source_container_id}: {add_result['error']}"
        }

    return {
        "success": True,
        "message": f"Moved '{removed_item}' from {source_container_id} to {destination_container_id}",
        "source": source_container_id,
        "destination": destination_container_id,
        "item": removed_item,
    }


def execute_tool(tool_name: str, tool_input: dict) -> dict:
    """Execute a tool and return results."""
    if tool_name == "search_inventory":
        return search_inventory(tool_input["query"])
    elif tool_name == "get_container":
        return get_container(tool_input["container_id"])
    elif tool_name == "list_containers":
        return list_containers(
            parent=tool_input.get("parent"), tags=tool_input.get("tags"), prefix=tool_input.get("prefix")
        )
    elif tool_name == "add_item":
        return add_item_to_container(
            container_id=tool_input["container_id"],
            item_description=tool_input["item_description"],
            tags=tool_input.get("tags"),
        )
    elif tool_name == "remove_item":
        return remove_item_from_container(
            container_id=tool_input["container_id"], item_description=tool_input["item_description"]
        )
    elif tool_name == "move_item":
        return move_item(
            source_container_id=tool_input["source_container_id"],
            destination_container_id=tool_input["destination_container_id"],
            item_description=tool_input["item_description"],
            tags=tool_input.get("tags"),
        )
    elif tool_name == "add_todo":
        return add_todo(task_description=tool_input["task_description"], priority=tool_input.get("priority", "medium"))
    else:
        return {"error": f"Unknown tool: {tool_name}"}


@app.post("/api/chat", response_model=ChatResponse)
def chat(message: ChatMessage, _auth: None = Depends(require_auth)) -> ChatResponse:
    """Handle chat messages and return Claude's response."""

    # Check for API key
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="ANTHROPIC_API_KEY environment variable not set")

    if not inventory_data:
        raise HTTPException(
            status_code=500, detail="Inventory data not loaded. Ensure inventory.json exists in the current directory."
        )

    # Initialize Claude client (lazy import)
    try:
        import anthropic
    except ImportError:
        raise HTTPException(
            status_code=500, detail="anthropic package not installed. Install with: pip install inventory-md[chat]"
        ) from None
    client = anthropic.Anthropic(api_key=api_key)

    # System prompt with inventory context
    system_prompt = f"""You are a helpful assistant for managing a personal inventory system.

The inventory contains {len(inventory_data.get("containers", []))} containers with various items stored in them.

You have access to tools to:
- Search and query the inventory
- Get container details
- List containers
- **Add items** to containers
- **Remove items** from containers
- **Add tasks to TODO.md** for complex changes you cannot handle directly

When users ask about their inventory:
1. Use the appropriate tools to find information
2. Provide clear, concise answers
3. Reference specific container IDs when relevant
4. If items are in multiple containers, list them all
5. Be conversational and helpful
6. Match the user's language (respond in the same language they use)

When users want to modify the inventory:
1. For simple changes (add/remove items): Use add_item or remove_item tools directly
2. For moving items between containers: Use move_item (never remove_item + add_item, which loses sub-bullets and records the item as consumed)
3. For complex changes you CANNOT handle (moving photos between containers, reorganizing container structure, changing container metadata): Use add_todo to create a task
4. Always confirm what was done and mention that it has been committed to git

IMPORTANT: If a user asks you to do something that requires:
- Moving photo directories between containers
- Reorganizing container structure (merging/splitting containers)
- Changing container headings or metadata
- System or design changes

Use the add_todo tool to record the request in TODO.md. Explain to the user that this requires manual intervention and you've added it to the TODO list.

You CAN directly handle:
- Moving items/boxes between containers (use move_item)
- Adding new items
- Removing items
- Searching and querying

Important notes:
- Container IDs like A23, H11, C04 refer to physical boxes/containers
- Tags help categorize items (e.g., tag:winter, tag:sport)
- Some containers have parent locations (e.g., Garasje=garage, Loft=attic)
"""

    # Create messages array
    messages = [{"role": "user", "content": message.message}]

    # Initial API call (use model from request)
    response = client.messages.create(
        model=message.model, max_tokens=4096, tools=INVENTORY_TOOLS, system=system_prompt, messages=messages
    )

    # Handle tool use loop (cap at 10 rounds to prevent runaway token burn)
    max_tool_rounds = 10
    tool_rounds = 0
    while response.stop_reason == "tool_use" and tool_rounds < max_tool_rounds:
        tool_rounds += 1
        tool_results = []

        for block in response.content:
            if block.type == "tool_use":
                tool_result = execute_tool(block.name, block.input)
                tool_results.append(
                    {"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(tool_result)}
                )

        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": tool_results})

        response = client.messages.create(
            model=message.model, max_tokens=4096, tools=INVENTORY_TOOLS, system=system_prompt, messages=messages
        )

    if tool_rounds >= max_tool_rounds and response.stop_reason == "tool_use":
        logging.getLogger(__name__).warning("chat: tool-use loop hit %d-round cap", max_tool_rounds)

    # Extract final text response
    final_response = ""
    for block in response.content:
        if hasattr(block, "text"):
            final_response += block.text

    return ChatResponse(response=final_response)


@app.get("/api/containers")
def list_containers_api() -> dict:
    """List all containers for dropdown selection."""
    if not inventory_data:
        raise HTTPException(status_code=500, detail="Inventory not loaded")

    containers = [
        {"id": c["id"], "heading": c.get("heading", ""), "parent": c.get("parent", "")}
        for c in inventory_data.get("containers", [])
    ]

    return {"containers": sorted(containers, key=lambda x: x["id"])}


@app.post("/api/items")
def add_item_api(
    container_id: str = Form(...),
    item_description: str = Form(...),
    tags: str = Form(""),
    _auth: None = Depends(require_auth),
) -> dict:
    """Add an item to a container (mobile-friendly endpoint)."""
    # Validate container_id
    try:
        validate_container_id(container_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None

    # Basic validation for item_description
    if not item_description or not item_description.strip():
        raise HTTPException(status_code=400, detail="Item description cannot be empty")
    if len(item_description) > 500:
        raise HTTPException(status_code=400, detail="Item description too long (max 500 characters)")

    result = add_item_to_container(container_id, item_description.strip(), tags.strip() if tags else None)

    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])

    return result


@app.post("/api/items/add-child")
def add_child_item_api(
    container_id: str = Form(...),
    parent_item: str = Form(...),
    child_description: str = Form(...),
    _auth: None = Depends(require_auth),
) -> dict:
    """Add a child item to a parent item (promotes parent to container if needed)."""
    # Validate container_id
    try:
        validate_container_id(container_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None

    # Basic validation for descriptions
    if not parent_item or not parent_item.strip():
        raise HTTPException(status_code=400, detail="Parent item cannot be empty")
    if not child_description or not child_description.strip():
        raise HTTPException(status_code=400, detail="Child description cannot be empty")

    result = add_child_to_item(container_id, parent_item.strip(), child_description.strip())

    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])

    return result


@app.delete("/api/items")
def remove_item_api(container_id: str, item_description: str, _auth: None = Depends(require_auth)) -> dict:
    """Remove an item from a container (mobile-friendly endpoint)."""
    # Validate container_id
    try:
        validate_container_id(container_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None

    if not item_description or not item_description.strip():
        raise HTTPException(status_code=400, detail="Item description cannot be empty")

    result = remove_item_from_container(container_id, item_description.strip())

    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])

    return result


@app.delete("/api/containers")
def remove_container_api(container_id: str, _auth: None = Depends(require_auth)) -> dict:
    """Remove an entire container from the inventory."""
    # Validate container_id
    try:
        validate_container_id(container_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None

    result = remove_container(container_id)

    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])

    return result


@app.post("/api/photos")
def upload_photo(
    container_id: str = Form(...), photo: UploadFile = File(...), _auth: None = Depends(require_auth)
) -> dict:
    """Upload a photo to a container."""
    if not inventory_path:
        raise HTTPException(status_code=500, detail="Inventory path not set")

    # Pull latest changes before modifying
    git_pull()

    # Validate and sanitize container_id (prevent path traversal)
    try:
        safe_container_id = validate_container_id(container_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None

    # Validate and sanitize filename (prevent path traversal)
    try:
        safe_filename = sanitize_path_component(photo.filename or "upload.jpg")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Invalid filename: {e}") from None

    # Validate file type
    allowed_extensions = {".jpg", ".jpeg", ".png", ".gif"}
    file_ext = Path(safe_filename).suffix.lower()
    if file_ext not in allowed_extensions:
        raise HTTPException(status_code=400, detail="Invalid file type. Only images allowed.")

    # Create photos directory if it doesn't exist
    photos_dir = inventory_path.parent / "photos" / safe_container_id
    photos_dir.mkdir(parents=True, exist_ok=True)

    # Save photo with sanitized filename
    photo_path = photos_dir / safe_filename
    try:
        with open(photo_path, "wb") as f:
            shutil.copyfileobj(photo.file, f)
    except PermissionError:
        raise HTTPException(status_code=500, detail="Permission denied writing photo") from None
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"Failed to save photo: {e}") from None

    # Regenerate inventory to discover new photo
    from inventory_md import parser

    markdown_path = inventory_path.parent / "inventory.md"
    data = parser.parse_inventory(markdown_path)
    parser.save_json(data, inventory_path)
    parser.generate_photo_listings(markdown_path.parent)

    # Reload inventory
    reload_inventory()

    # Git commit
    git_commit(f"Add photo to {safe_container_id}: {safe_filename}")

    return {
        "success": True,
        "message": f"Photo {safe_filename} uploaded to {safe_container_id}",
        "photo_path": f"photos/{safe_container_id}/{safe_filename}",
    }


@app.get("/health")
def health() -> dict:
    """Health check endpoint."""
    return {
        "status": "ok",
        "inventory_loaded": inventory_data is not None,
        "container_count": len(inventory_data.get("containers", [])) if inventory_data else 0,
        "chat_available": bool(os.environ.get("ANTHROPIC_API_KEY")),
    }


if __name__ == "__main__":
    import uvicorn

    print("🤖 Starting Inventory Chatbot Server...")
    print("📍 Server will run at: http://localhost:8765")
    print("💬 Chat endpoint: http://localhost:8765/chat")
    print("❤️  Health check: http://localhost:8765/health")
    print()
    print("Make sure ANTHROPIC_API_KEY is set in your environment!")
    print()

    uvicorn.run(app, host="0.0.0.0", port=8765)
