# roborock-mcp

A small [MCP](https://modelcontextprotocol.io) server that lets Claude control a Roborock vacuum.
It is built on [python-roborock](https://github.com/Python-roborock/python-roborock).

Unofficial: not affiliated with or endorsed by Roborock.

## Tools

| Tool | What it does |
|---|---|
| `list_devices` | Lists the devices on the account and whether they are supported |
| `get_status` | State, battery, errors and suction |
| `list_rooms` | Room names on the current map |
| `start_cleaning` | Cleans the whole home, or only the rooms you name |
| `pause_cleaning`, `resume_cleaning`, `stop_cleaning` | Control the current clean |
| `return_to_dock` | Sends the vacuum to its dock |
| `locate` | Plays a sound on the vacuum |

## Setup

You need [uv](https://docs.astral.sh/uv/) and git.

1. Log in once, in a terminal. Roborock emails you a code; type it when asked.

   ```sh
   uvx --from git+https://github.com/MiguelGarcaoSilva/roborock-mcp roborock-mcp login you@example.com
   ```

2. Add the server to `claude_desktop_config.json`, next to any servers already there:

   ```json
   {
     "mcpServers": {
       "roborock": {
         "command": "uvx",
         "args": ["--from", "git+https://github.com/MiguelGarcaoSilva/roborock-mcp", "roborock-mcp"]
       }
     }
   }
   ```

   If Claude Desktop cannot find `uvx`, use its full path (`which uvx`).

3. Restart Claude Desktop and try "what rooms does the vacuum know?".

For Claude Code:

```sh
claude mcp add roborock -s user -- uvx --from git+https://github.com/MiguelGarcaoSilva/roborock-mcp roborock-mcp
```

## Models

| Protocol | Models | State |
|---|---|---|
| V1 | S, Q5, Q7 Max, Qrevo, Saros and similar | Tested against python-roborock's simulator |
| B01 / Q10 | Some newer Q10 models | Tested against the simulator; no `locate` |
| B01 / Q7 | Some newer Q7 models | Tested with stubs only; no `resume_cleaning` |

Not yet confirmed on real hardware. Washers and wet/dry vacuums are listed but cannot be controlled.

## Your account

- Your Roborock password is never asked for. Login uses the emailed code.
- The resulting token is saved to `~/.config/roborock-mcp/credentials.json`, readable only by your user.
  Anyone with that file can control your devices, so do not share or commit it.
- `ROBOROCK_MCP_CREDENTIALS` changes the location. `roborock-mcp logout` deletes the file.
- The server talks only to Roborock's servers and to the vacuum itself.

## Development

```sh
uv sync
uv run pytest
```

MIT licensed.
