---
name: mc-autolaunch
description: >-
  Launch Minecraft Netease (MC Studio) game sessions programmatically.
  Query available Addon projects, configure launcher/logging ports,
  and start game processes without the MC Studio GUI.
  Use when the user wants to launch a Minecraft Netease game, list available
  projects/addons, or manage game launch configuration.
allowed-tools: Bash(python:*) Read
metadata:
  author: KiraY
  version: "0.1"
compatibility: >-
  Requires Python 3.8+, Windows with MC Studio installed.
  mc_launcher.py and config/ must be present in the project root.
---

# MC AutoLaunch

Automate launching Minecraft Netease game sessions via `mc_launcher.py`.

## Quick reference

| Action | Command |
|---|---|
| List projects | `python mc_launcher.py --show-projects` |
| Launch project | `python mc_launcher.py --project "<name_or_id>"` |
| Launch with fixed ports | `python mc_launcher.py --project "<name_or_id>" --launcher-port 19100 --logging-port 19101` |

## Step-by-step instructions

### 1. List available projects

Always start by querying the available projects:

```bash
python mc_launcher.py --show-projects
```

This outputs a JSON array to stdout:

```json
[
  {
    "id": "abc123-def456...",
    "name": "My Addon Project",
    "behavior_packs": 1,
    "resource_packs": 1
  }
]
```

If the list is empty, the user has no Addons in their MC Studio workspace.

### 2. Select and launch a project

Use `--project` with a project name or ID. Fuzzy matching is supported (substring match):

```bash
python mc_launcher.py --project "My Addon"
```

- **Exact match** on name or ID is tried first.
- If no exact match, a **substring match** (case-insensitive) is used.
- If multiple projects match, the command exits with an error listing the ambiguous matches. Use a more specific query.

### 3. Specify ports (optional)

By default, launcher and logging TCP server ports are auto-assigned. To use fixed ports:

```bash
python mc_launcher.py --project "My Addon" --launcher-port 19100 --logging-port 19101
```

This is useful when the agent needs to connect to the TCP servers at known addresses.

### 4. Monitor the game process

After launch, `mc_launcher.py` blocks waiting for the game process to exit. It prints:

- The game PID
- Launcher and logging port numbers
- Log file paths upon exit

The game logs are written to the `logs/` directory.

## Important notes

- The game executable path is derived from `config/user.json` (`mc_studio_root` + `game_version`).
- Game settings (game mode, difficulty, world type, cheats) are in `config/game.json`.
- Errors are written to **stderr**; structured data (like `--show-projects` JSON) goes to **stdout**.
- The launcher creates two TCP servers: one for launcher communication, one for game logging.
- Generated `.cppconfig` files are saved to `generated/`.

## Configuration files

See [references/CONFIG.md](references/CONFIG.md) for details on `config/user.json` and `config/game.json`.

## Edge cases

- **No Addons found**: The command exits with code 1 and prints an error to stderr.
- **Game EXE not found**: Exits with code 1. Check `mc_studio_root` and `game_version` in `config/user.json`.
- **Ambiguous project match**: Exits with code 1 and lists all matching projects. Retry with a more precise name or the full ID.
- **Port conflict**: If a specified port is already in use, the TCP server will fail to bind. Use `--launcher-port 0` or omit to auto-assign.
