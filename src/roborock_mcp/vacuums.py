"""One small interface over the three protocols that Roborock vacuums speak.

V1: S, Q5, Q7 Max, Qrevo, Saros and similar.  B01/Q7 and B01/Q10: some newer Q models.
"""

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from roborock import RoborockCommand
from roborock.data.v1.v1_code_mappings import RoborockInCleaning
from roborock.devices.device import RoborockDevice
from roborock.exceptions import RoborockException
from roborock.roborock_message import RoborockB01Props

PUSH_TIMEOUT = 10


def _name(value: Any) -> str | None:
    return None if value is None else str(getattr(value, "name", value)).lower()


class Vacuum(ABC):
    @abstractmethod
    async def status(self) -> dict[str, Any]: ...

    @abstractmethod
    async def rooms(self) -> dict[int, str]:
        """Room id -> name, for the current map."""

    @abstractmethod
    async def clean_all(self) -> None: ...

    @abstractmethod
    async def clean_rooms(self, ids: list[int]) -> None: ...

    @abstractmethod
    async def pause(self) -> None: ...

    @abstractmethod
    async def resume(self) -> None: ...

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    async def dock(self) -> None: ...

    @abstractmethod
    async def locate(self) -> None: ...


class V1Vacuum(Vacuum):
    def __init__(self, api: Any) -> None:
        self._api = api

    async def _send(self, command: RoborockCommand) -> None:
        await self._api.command.send(command)

    async def status(self) -> dict[str, Any]:
        s = self._api.status
        await s.refresh()
        return {
            "state": _name(s.state),
            "battery_percent": s.battery,
            "error": _name(s.error_code) if s.error_code else None,
            "dock_error": _name(s.dock_error_status) if s.dock_error_status else None,
            "suction": s.fan_speed_name,
            "last_or_current_clean_minutes": None if s.clean_time is None else round(s.clean_time / 60),
            "last_or_current_clean_m2": None if s.clean_area is None else round(s.clean_area / 1_000_000, 1),
        }

    async def rooms(self) -> dict[int, str]:
        await self._api.rooms.refresh()
        return {room.segment_id: room.name for room in self._api.rooms.rooms or []}

    async def clean_all(self) -> None:
        await self._send(RoborockCommand.APP_START)

    async def clean_rooms(self, ids: list[int]) -> None:
        await self._api.rooms.clean_segments(ids)

    async def pause(self) -> None:
        await self._send(RoborockCommand.APP_PAUSE)

    async def resume(self) -> None:
        # Each kind of job has its own resume command; app_start would start a full clean.
        await self._api.status.refresh()
        match self._api.status.in_cleaning:
            case RoborockInCleaning.segment_clean_not_complete:
                await self._send(RoborockCommand.RESUME_SEGMENT_CLEAN)
            case RoborockInCleaning.zone_clean_not_complete:
                await self._send(RoborockCommand.RESUME_ZONED_CLEAN)
            case RoborockInCleaning.global_clean_not_complete:
                await self._send(RoborockCommand.APP_START)
            case _:
                raise RoborockException("There is no paused clean to resume")

    async def stop(self) -> None:
        await self._send(RoborockCommand.APP_STOP)

    async def dock(self) -> None:
        await self._send(RoborockCommand.APP_CHARGE)

    async def locate(self) -> None:
        await self._send(RoborockCommand.FIND_ME)


class Q7Vacuum(Vacuum):
    def __init__(self, api: Any) -> None:
        self._api = api

    async def status(self) -> dict[str, Any]:
        p = await self._api.query_values(
            [
                RoborockB01Props.STATUS,
                RoborockB01Props.FAULT,
                RoborockB01Props.QUANTITY,
                RoborockB01Props.WIND,
            ]
        )
        if p is None:
            raise RoborockException("The vacuum did not report its status")
        return {
            "state": _name(p.status),
            "battery_percent": p.quantity,
            "error": _name(p.fault) if p.fault else None,
            "suction": _name(p.wind),
        }

    async def rooms(self) -> dict[int, str]:
        await self._api.map.refresh()
        await self._api.map_content.refresh()
        map_data = self._api.map_content.map_data
        rooms = (map_data.rooms if map_data else None) or {}
        return {room_id: room.name or f"Room {room_id}" for room_id, room in rooms.items()}

    async def clean_all(self) -> None:
        await self._api.start_clean()

    async def clean_rooms(self, ids: list[int]) -> None:
        await self._api.clean_segments(ids)

    async def pause(self) -> None:
        await self._api.pause_clean()

    async def resume(self) -> None:
        raise RoborockException("Resuming is not supported on this model yet; use the Roborock app")

    async def stop(self) -> None:
        await self._api.stop_clean()

    async def dock(self) -> None:
        await self._api.return_to_dock()

    async def locate(self) -> None:
        await self._api.find_me()


class Q10Vacuum(Vacuum):
    def __init__(self, api: Any) -> None:
        self._api = api

    async def _refresh(self, trait: Any, ready: Callable[[], Any]) -> None:
        """Ask for fresh data and wait until it is there: this model answers with a push, not a reply."""
        updated = asyncio.Event()
        unsubscribe = trait.add_update_listener(updated.set)
        try:
            await self._api.refresh()
            async with asyncio.timeout(PUSH_TIMEOUT):
                while not ready():
                    updated.clear()
                    await updated.wait()
        except TimeoutError:
            raise RoborockException("The vacuum did not answer in time") from None
        finally:
            unsubscribe()

    async def status(self) -> dict[str, Any]:
        s = self._api.status
        # Listeners only hear about changes, so forget the battery level to tell a fresh answer from none.
        s.battery = None
        await self._refresh(s, lambda: s.battery is not None)
        return {
            "state": _name(s.status),
            "battery_percent": s.battery,
            "error": _name(s.fault) if s.fault else None,
            "suction": _name(s.fan_level),
            "progress_percent": s.cleaning_progress,
        }

    async def rooms(self) -> dict[int, str]:
        if not self._api.map.rooms:
            await self._refresh(self._api.map, lambda: self._api.map.rooms)
        return {room.id: room.name for room in self._api.map.rooms}

    async def clean_all(self) -> None:
        await self._api.vacuum.start_clean()

    async def clean_rooms(self, ids: list[int]) -> None:
        await self._api.vacuum.clean_segments(ids)

    async def pause(self) -> None:
        await self._api.vacuum.pause_clean()

    async def resume(self) -> None:
        await self._api.vacuum.resume_clean()

    async def stop(self) -> None:
        await self._api.vacuum.stop_clean()

    async def dock(self) -> None:
        await self._api.vacuum.return_to_dock()

    async def locate(self) -> None:
        raise RoborockException("Locating is not supported on this model yet; use the Roborock app")


def adapt(device: RoborockDevice) -> Vacuum | None:
    """Return the adapter for a device, or None if it is not a supported vacuum."""
    adapters: list[tuple[Any, Callable[[Any], Vacuum]]] = [
        (device.v1_properties, V1Vacuum),
        (device.b01_q7_properties, Q7Vacuum),
        (device.b01_q10_properties, Q10Vacuum),
    ]
    return next((make(api) for api, make in adapters if api is not None), None)
