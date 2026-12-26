"""Login by emailed code, and storage of the resulting session token."""

import json
import os
from pathlib import Path

from roborock.data import UserData
from roborock.devices.device_manager import UserParams
from roborock.web_api import RoborockApiClient


def credentials_path() -> Path:
    if override := os.environ.get("ROBOROCK_MCP_CREDENTIALS"):
        return Path(override).expanduser()
    return Path.home() / ".config" / "roborock-mcp" / "credentials.json"


def save(email: str, user_data: UserData, base_url: str | None) -> Path:
    path = credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = {"email": email, "base_url": base_url, "user_data": user_data.as_dict()}
    # The temporary file is private from the moment it exists, then replaces the old one.
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(payload, f)
    tmp.replace(path)
    return path


def load() -> UserParams | None:
    path = credentials_path()
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    return UserParams(
        username=data["email"],
        user_data=UserData.from_dict(data["user_data"]),
        base_url=data.get("base_url"),
    )


async def login(email: str) -> Path:
    client = RoborockApiClient(email)
    await client.request_code_v4()
    print(f"Roborock sent a code to {email}.")
    code = input("Code: ").strip()
    user_data = await client.code_login_v4(code)
    return save(email, user_data, await client.base_url)
