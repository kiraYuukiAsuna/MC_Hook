# Configuration Reference

## config/user.json

User-specific settings. These rarely change between launches.

| Field | Type | Description |
|---|---|---|
| `account` | string | Netease account email |
| `player_user_id` | int | Player numeric ID |
| `player_user_name` | string | In-game display name |
| `mc_studio_root` | string | MC Studio installation root (e.g. `C:\MCStudioDownload`) |
| `game_version` | string | Game version string (e.g. `3.6.0.159311`) |
| `skin_path` | string | Absolute path to player skin image |
| `auth_server_url` | string | Authentication server URL |
| `web_server_url` | string | Web server URL |
| `core_server_url` | string | Core server URL |
| `dc_web` | string | Data collection gateway URL |
| `dc_uid` | string | Data collection user ID |

## config/game.json

Game session settings. Modify these to change the world that gets created.

| Field | Type | Default | Description |
|---|---|---|---|
| `game_type` | int | 1 | 0=Survival, 1=Creative, 2=Adventure |
| `difficulty` | int | 2 | 0=Peaceful, 1=Easy, 2=Normal, 3=Hard |
| `world_type` | int | 2 | 0=Old World, 1=Infinite, 2=Flat |
| `permission_level` | int | 1 | Player permission level |
| `cheat` | bool | true | Enable cheats |
| `seed` | string | "" | World seed (empty = random) |
| `start_with_map` | bool | false | Start with a map item |
| `bonus_items` | bool | false | Start with bonus chest |
| `cheat_info` | object | — | Detailed cheat/gamerule toggles (see below) |
| `logging_ip` | string | "127.0.0.1" | IP for the logging TCP server |

### cheat_info fields

| Field | Type | Default |
|---|---|---|
| `pvp` | bool | true |
| `show_coordinates` | bool | false |
| `always_day` | bool | false |
| `daylight_cycle` | bool | true |
| `fire_spreads` | bool | true |
| `tnt_explodes` | bool | true |
| `keep_inventory` | bool | true |
| `mob_spawn` | bool | true |
| `natural_regeneration` | bool | true |
| `mob_loot` | bool | true |
| `mob_griefing` | bool | true |
| `tile_drops` | bool | true |
| `entities_drop_loot` | bool | true |
| `weather_cycle` | bool | true |
| `command_blocks_enabled` | bool | true |
| `random_tick_speed` | int | 1 |
