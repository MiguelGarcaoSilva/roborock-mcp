"""The MCP tools."""

import asyncio
import unicodedata
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from roborock.devices.device import RoborockDevice
from roborock.devices.device_manager import DeviceManager, create_device_manager
from roborock.exceptions import RoborockException

from . import credentials
from .vacuums import Vacuum, adapt

LOGIN_HINT = "Run `roborock-mcp login you@example.com` in a terminal, then try again."

_manager: DeviceManager | None = None
_connect_lock = asyncio.Lock()


async def _devices() -> list[RoborockDevice]:
    """Connect on first use, so that the server starts even when offline or logged out."""
    global _manager
    async with _connect_lock:
        if _manager is None:
            params = credentials.load()
            if params is None:
                raise ToolError(f"Not logged in to Roborock. {LOGIN_HINT}")
            try:
                _manager = await create_device_manager(params)
            except RoborockException as err:
                raise ToolError(f"Could not connect to Roborock: {err}. If the login expired: {LOGIN_HINT}") from err
    return await _manager.get_devices()


async def close() -> None:
    global _manager
    if _manager is not None:
        await _manager.close()
        _manager = None


@asynccontextmanager
async def _lifespan(_: MCPServer) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await close()


mcp = MCPServer("roborock", lifespan=_lifespan)
READ = ToolAnnotations(read_only_hint=True)
ACT = ToolAnnotations(read_only_hint=False, destructive_hint=False)


def _normalise(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.strip().casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


async def _find(device: str | None) -> tuple[str, Vacuum]:
    vacuums = [(d, v) for d in await _devices() if (v := adapt(d)) is not None]
    if device is not None:
        wanted = _normalise(device)
        matches = [(d, v) for d, v in vacuums if d.duid == device or _normalise(d.name) == wanted]
    else:
        matches = vacuums
    if len(matches) == 1:
        return matches[0][0].name, matches[0][1]
    known = ", ".join(f"{d.name} ({d.duid})" for d, _ in vacuums) or "none"
    if not matches:
        raise ToolError(f"No matching vacuum. Supported vacuums on this account: {known}")
    raise ToolError(f"More than one vacuum matches; say which one: {known}")


async def _run(device: str | None, action: str, done: str) -> str:
    name, vacuum = await _find(device)
    try:
        await getattr(vacuum, action)()
    except RoborockException as err:
        raise ToolError(f"{name}: {err}") from err
    return f"{name}: {done}"


def _match_rooms(wanted: list[str], rooms: dict[int, str]) -> list[int]:
    """Turn room names into ids. Never guesses: an unknown or repeated name is an error."""
    ids: list[int] = []
    for name in wanted:
        found = [i for i, room in rooms.items() if _normalise(room) == _normalise(name)]
        if len(found) != 1:
            problem = "is not a room" if not found else "matches more than one room"
            raise ToolError(f"{name!r} {problem} on the current map. Rooms: {', '.join(rooms.values()) or 'none'}")
        if found[0] not in ids:
            ids.append(found[0])
    return ids


@mcp.tool(annotations=READ)
async def list_devices() -> list[dict[str, Any]]:
    """List the Roborock devices on the account and whether this server can control them."""
    return [
        {
            "name": d.name,
            "id": d.duid,
            "model": d.product.model,
            "connected": d.is_connected,
            "supported": adapt(d) is not None,
        }
        for d in await _devices()
    ]


@mcp.tool(annotations=READ)
async def get_status(device: str | None = None) -> dict[str, Any]:
    """Get state, battery and errors. `device` is a name or id; leave it out if there is only one vacuum."""
    name, vacuum = await _find(device)
    try:
        return {"name": name, **await vacuum.status()}
    except RoborockException as err:
        raise ToolError(f"{name}: {err}") from err


@mcp.tool(annotations=READ)
async def list_rooms(device: str | None = None) -> list[str]:
    """List the room names on the vacuum's current map."""
    name, vacuum = await _find(device)
    try:
        return list((await vacuum.rooms()).values())
    except RoborockException as err:
        raise ToolError(f"{name}: {err}") from err


@mcp.tool(annotations=ACT)
async def start_cleaning(rooms: list[str] | None = None, device: str | None = None) -> str:
    """Start cleaning now. Pass room names from list_rooms to clean only those; leave `rooms` out for the whole home."""
    if rooms is None:
        return await _run(device, "clean_all", "cleaning the whole home")
    if not rooms:
        raise ToolError("`rooms` is empty. Name at least one room, or leave it out to clean the whole home.")
    name, vacuum = await _find(device)
    try:
        available = await vacuum.rooms()
        ids = _match_rooms(rooms, available)
        await vacuum.clean_rooms(ids)
    except RoborockException as err:
        raise ToolError(f"{name}: {err}") from err
    return f"{name}: cleaning {', '.join(available[i] for i in ids)}"


@mcp.tool(annotations=ACT)
async def pause_cleaning(device: str | None = None) -> str:
    """Pause the current clean."""
    return await _run(device, "pause", "pause sent")


@mcp.tool(annotations=ACT)
async def resume_cleaning(device: str | None = None) -> str:
    """Resume a paused clean where it left off."""
    return await _run(device, "resume", "resume sent")


@mcp.tool(annotations=ACT)
async def stop_cleaning(device: str | None = None) -> str:
    """Stop and discard the current clean. The vacuum stays where it is."""
    return await _run(device, "stop", "stop sent")


@mcp.tool(annotations=ACT)
async def return_to_dock(device: str | None = None) -> str:
    """Send the vacuum back to its dock."""
    return await _run(device, "dock", "returning to the dock")


@mcp.tool(annotations=ACT)
async def locate(device: str | None = None) -> str:
    """Make the vacuum play a sound so it can be found."""
    return await _run(device, "locate", "playing a sound")
