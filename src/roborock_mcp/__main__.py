"""Command line: `roborock-mcp` runs the server, `roborock-mcp login EMAIL` logs in."""

import argparse
import asyncio
import sys

from roborock.exceptions import RoborockException

from . import credentials


def main() -> None:
    parser = argparse.ArgumentParser(prog="roborock-mcp", description="MCP server for Roborock vacuums")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("login", help="log in with a code sent by email").add_argument("email")
    commands.add_parser("logout", help="delete the saved token from this computer")
    args = parser.parse_args()

    if args.command == "login":
        try:
            path = asyncio.run(credentials.login(args.email))
        except RoborockException as err:
            sys.exit(f"Login failed: {err}")
        print(f"Logged in. Token saved to {path} (keep this file private).")
    elif args.command == "logout":
        credentials.credentials_path().unlink(missing_ok=True)
        print("Token deleted from this computer.")
    else:
        from .server import mcp

        mcp.run()


if __name__ == "__main__":
    main()
