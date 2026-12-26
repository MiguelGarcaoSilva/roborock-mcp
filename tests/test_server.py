import json
import stat
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from mcp import Client
from roborock import RoborockCommand
from roborock.data.v1.v1_code_mappings import RoborockInCleaning
from roborock.exceptions import RoborockException
from roborock.testing.b01_q10_simulator import Q10VacuumSimulator
from roborock.testing.cloud import DEFAULT_USER_DATA, FakeRoborockCloud
from roborock.testing.v1_simulator import V1VacuumSimulator

from roborock_mcp import credentials, server
from roborock_mcp.vacuums import Q7Vacuum, V1Vacuum

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def credentials_file(tmp_path, monkeypatch):
    path = tmp_path / "private" / "credentials.json"
    monkeypatch.setenv("ROBOROCK_MCP_CREDENTIALS", str(path))
    return path


def text(result):
    return result.content[0].text


def v1(sent, duid="v1"):
    def record(name):
        def handler(params):
            sent.append((name, params))
            return "ok"

        return handler

    sim = V1VacuumSimulator(
        duid,
        custom_handlers={
            "get_room_mapping": lambda _: [[16, "100"], [17, "101"], [18, "102"]],
            **{n: record(n) for n in ("app_segment_clean", "app_start", "app_pause", "app_charge", "find_me")},
        },
    )
    sim.connect()
    return sim


async def call(cloud, *calls):
    credentials.save("me@example.com", DEFAULT_USER_DATA, "https://usiot.roborock.com")
    results = []
    with cloud.patch_device_manager():
        async with Client(server.mcp) as client:
            for name, args in calls:
                results.append(await client.call_tool(name, args))
    return results


def home(cloud):
    from roborock.data import HomeDataRoom

    data = cloud.web_api.get_default_home_data()
    data.rooms = [HomeDataRoom(id=i, name=n) for i, n in ((100, "Cozinha"), (101, "Salão"), (102, "Quarto"))]
    cloud.web_api.set_homes_response(data)


async def test_v1_status_rooms_and_cleaning():
    sent = []
    cloud = FakeRoborockCloud()
    cloud.add_device(v1(sent))
    home(cloud)
    status, rooms, some, unknown, empty, everything, pause, dock, find = await call(
        cloud,
        ("get_status", {}),
        ("list_rooms", {}),
        ("start_cleaning", {"rooms": ["cozinha", "SALAO"]}),
        ("start_cleaning", {"rooms": ["Cozinha", "Garagem"]}),
        ("start_cleaning", {"rooms": []}),
        ("start_cleaning", {}),
        ("pause_cleaning", {}),
        ("return_to_dock", {}),
        ("locate", {}),
    )
    assert status.structured_content["battery_percent"] == 100
    assert status.structured_content["state"] == "charging"
    assert rooms.structured_content["result"] == ["Cozinha", "Salão", "Quarto"]
    assert not some.is_error and "Cozinha, Salão" in text(some)
    assert unknown.is_error and "Garagem" in text(unknown) and "Quarto" in text(unknown)
    assert empty.is_error
    assert not any(r.is_error for r in (everything, pause, dock, find))
    # The unknown and empty requests must not have moved the vacuum.
    assert [name for name, _ in sent] == ["app_segment_clean", "app_start", "app_pause", "app_charge", "find_me"]
    assert sent[0][1] == [{"segments": [16, 17]}]


async def test_q10_status_and_controls():
    cloud = FakeRoborockCloud()
    sim = Q10VacuumSimulator("q10")
    cloud.add_device(sim)
    status, start, cleaning, pause, resume, dock, locate = await call(
        cloud,
        ("get_status", {}),
        ("start_cleaning", {}),
        ("get_status", {}),
        ("pause_cleaning", {}),
        ("resume_cleaning", {}),
        ("return_to_dock", {}),
        ("locate", {}),
    )
    assert status.structured_content["battery_percent"] == 100
    assert "clean" in cleaning.structured_content["state"]
    assert not any(r.is_error for r in (start, pause, resume, dock))
    assert sim.status[121] == 6
    assert locate.is_error


async def test_two_vacuums_need_a_choice():
    sent = []
    cloud = FakeRoborockCloud()
    cloud.add_device(v1(sent, "one"))
    cloud.add_device(v1(sent, "two"))
    listed, ambiguous, chosen, missing = await call(
        cloud,
        ("list_devices", {}),
        ("start_cleaning", {}),
        ("start_cleaning", {"device": "vacuum TWO"}),
        ("start_cleaning", {"device": "three"}),
    )
    assert all(d["supported"] for d in listed.structured_content["result"])
    assert ambiguous.is_error and "one" in text(ambiguous)
    assert not chosen.is_error
    assert missing.is_error
    assert len(sent) == 1


async def test_logged_out_explains_how_to_log_in():
    async with Client(server.mcp) as client:
        result = await client.call_tool("get_status", {})
    assert result.is_error and "roborock-mcp login" in text(result)


@pytest.mark.parametrize(
    ("in_cleaning", "command"),
    [
        (RoborockInCleaning.segment_clean_not_complete, RoborockCommand.RESUME_SEGMENT_CLEAN),
        (RoborockInCleaning.zone_clean_not_complete, RoborockCommand.RESUME_ZONED_CLEAN),
        (RoborockInCleaning.global_clean_not_complete, RoborockCommand.APP_START),
    ],
)
async def test_v1_resume_matches_the_paused_job(in_cleaning, command):
    api = SimpleNamespace(status=AsyncMock(in_cleaning=in_cleaning), command=AsyncMock())
    await V1Vacuum(api).resume()
    api.command.send.assert_awaited_once_with(command)


async def test_v1_resume_with_nothing_paused():
    api = SimpleNamespace(status=AsyncMock(in_cleaning=RoborockInCleaning.complete), command=AsyncMock())
    with pytest.raises(RoborockException):
        await V1Vacuum(api).resume()
    api.command.send.assert_not_awaited()


async def test_q7_rooms():
    rooms = {10: SimpleNamespace(name="Cozinha"), 11: SimpleNamespace(name=None)}
    api = AsyncMock()
    api.map_content.map_data = SimpleNamespace(rooms=rooms)
    assert await Q7Vacuum(api).rooms() == {10: "Cozinha", 11: "Room 11"}


async def test_login_saves_a_private_file_that_loads_again(credentials_file, monkeypatch, capsys):
    api = AsyncMock()
    api.code_login_v4.return_value = DEFAULT_USER_DATA

    async def base_url():
        return "https://euiot.roborock.com"

    api.base_url = base_url()
    monkeypatch.setattr(credentials, "RoborockApiClient", lambda _: api)
    monkeypatch.setattr("builtins.input", lambda _: " 123456 ")
    await credentials.login("me@example.com")
    api.request_code_v4.assert_awaited_once_with()
    api.code_login_v4.assert_awaited_once_with("123456")
    assert stat.S_IMODE(credentials_file.stat().st_mode) == 0o600
    assert json.loads(credentials_file.read_text())["email"] == "me@example.com"
    loaded = credentials.load()
    assert loaded.user_data == DEFAULT_USER_DATA
    assert loaded.base_url == "https://euiot.roborock.com"
    assert DEFAULT_USER_DATA.token not in capsys.readouterr().out


async def test_q10_that_stops_answering_is_an_error_not_old_data(monkeypatch):
    monkeypatch.setattr("roborock_mcp.vacuums.PUSH_TIMEOUT", 0.05)
    cloud = FakeRoborockCloud()
    sim = Q10VacuumSimulator("q10")
    cloud.add_device(sim)
    credentials.save("me@example.com", DEFAULT_USER_DATA, "https://usiot.roborock.com")
    with cloud.patch_device_manager():
        async with Client(server.mcp) as client:
            assert not (await client.call_tool("get_status", {})).is_error
            sim._is_online = False
            assert (await client.call_tool("get_status", {})).is_error
