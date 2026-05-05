"""
MC Netease 游戏启动器 - 脱离 MC Studio 独立拉起游戏进程
自动扫描 Addon 目录，生成配置文件并启动游戏

配置文件:
  config/user.json  - 用户相关: 账号、玩家信息、路径、服务器地址
  config/game.json  - 游戏设置: 游戏模式、难度、世界类型、作弊选项等
"""

import argparse
import base64
import json
import os
import shutil
import subprocess
import socket
import sys
import threading
import time
from datetime import datetime

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))


# ============ 加载配置 ============

def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


USER_CFG = load_json(os.path.join(PROJECT_DIR, "config", "user.json"))
GAME_CFG = load_json(os.path.join(PROJECT_DIR, "config", "game.json"))

# 用户配置派生路径
MC_STUDIO_ROOT = USER_CFG["mc_studio_root"]
ACCOUNT = USER_CFG["account"]
GAME_VERSION = USER_CFG["game_version"]
GAME_EXE = os.path.join(MC_STUDIO_ROOT, "game", "MinecraftPE_Netease", GAME_VERSION, "Minecraft.Windows.exe")
ADDON_DIR = os.path.join(MC_STUDIO_ROOT, "work", ACCOUNT, "Cpp", "AddOn")

# 输出目录
GEN_CONFIG_DIR = os.path.join(PROJECT_DIR, "generated")
LOG_OUTPUT_DIR = os.path.join(PROJECT_DIR, "logs")
ERROR_LOG_DIR = os.path.join(os.environ["LOCALAPPDATA"], "Netease", "MCStudio", "log", "x64_mc", "errorlogs")


# ============ TCP 服务器 ============

class TCPServer:
    """通用 TCP 服务器，接受连接并记录收到的数据到控制台和日志文件。"""

    def __init__(self, name, host, port, log_file):
        self.name = name
        self.host = host
        self.port = port
        self.server_socket = None
        self.running = False
        self.clients = []
        self._thread = None
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(log_file), exist_ok=True)
        self._log_file = open(log_file, "a", encoding="utf-8")
        self.log_path = log_file

    def _log(self, msg):
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        line = f"[{timestamp}] [{self.name}] {msg}"
        print(line)
        with self._lock:
            self._log_file.write(line + "\n")
            self._log_file.flush()

    def start(self):
        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server_socket.bind((self.host, self.port))
        self.server_socket.listen(5)
        self.server_socket.settimeout(1.0)
        self.running = True
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        self._log(f"TCP 服务器已启动, 监听 {self.host}:{self.port}")

    def _accept_loop(self):
        while self.running:
            try:
                client, addr = self.server_socket.accept()
                self._log(f"新连接: {addr}")
                self.clients.append(client)
                t = threading.Thread(target=self._handle_client, args=(client, addr), daemon=True)
                t.start()
            except socket.timeout:
                continue
            except OSError:
                break

    def _handle_client(self, client, addr):
        try:
            while self.running:
                data = client.recv(4096)
                if not data:
                    break
                try:
                    text = data.decode("utf-8", errors="replace")
                except Exception:
                    text = data.hex()
                self._log(f"[{addr}] ({len(data)} bytes): {text}")
        except (ConnectionResetError, OSError):
            pass
        finally:
            self._log(f"连接断开: {addr}")
            client.close()

    def stop(self):
        self.running = False
        for c in self.clients:
            try:
                c.close()
            except OSError:
                pass
        if self.server_socket:
            self.server_socket.close()
        if self._thread:
            self._thread.join(timeout=3)
        self._log("服务器已关闭")
        self._log_file.close()


# ============ Addon 扫描 ============

def scan_addon(addon_path):
    """扫描一个 Addon 目录，提取 behavior_pack 和 resource_pack 信息。"""
    addon_id = os.path.basename(addon_path)
    info = {
        "id": addon_id,
        "name": addon_id,
        "path": addon_path,
        "behavior_packs": [],
        "resource_packs": [],
    }

    mcscfg = os.path.join(addon_path, "work.mcscfg")
    if os.path.exists(mcscfg):
        with open(mcscfg, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        info["name"] = cfg.get("Name", addon_id)

    for entry in sorted(os.listdir(addon_path)):
        entry_path = os.path.join(addon_path, entry)
        if not os.path.isdir(entry_path):
            continue

        manifest_path = os.path.join(entry_path, "pack_manifest.json")
        if not os.path.exists(manifest_path):
            continue

        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)

        header = manifest.get("header", {})
        pack_uuid = header.get("uuid", "")
        pack_version = header.get("version", [0, 0, 1])

        if entry.startswith("behavior_pack"):
            info["behavior_packs"].append({
                "dir_name": entry, "uuid": pack_uuid, "version": pack_version,
            })
        elif entry.startswith("resource_pack"):
            info["resource_packs"].append({
                "dir_name": entry, "uuid": pack_uuid, "version": pack_version,
            })

    return info


def sync_world_packs_json(addon):
    """同步 addon 根目录下的 world_*_packs.json。

    官方文档要求 world_behavior_packs.json / world_resource_packs.json
    与各自 pack_manifest.json 的 header.uuid/header.version 保持一致，
    否则测试世界可能不会加载 addon。
    """

    def expected_entries(packs):
        entries = []
        for pack in packs:
            if not pack.get("uuid"):
                continue
            entries.append({
                "pack_id": pack["uuid"],
                "type": "Addon",
                "version": pack.get("version", [0, 0, 1]),
            })
        return entries

    def read_json_if_exists(path):
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return None

    def sync_file(path, entries):
        current = read_json_if_exists(path)

        if not entries:
            if os.path.exists(path):
                os.remove(path)
            return

        if current == entries:
            return

        with open(path, "w", encoding="utf-8") as f:
            json.dump(entries, f, ensure_ascii=False, indent=4)

    addon_path = addon["path"]
    behavior_packs = sorted(addon.get("behavior_packs", []), key=lambda item: item["dir_name"])
    resource_packs = sorted(addon.get("resource_packs", []), key=lambda item: item["dir_name"])

    sync_file(
        os.path.join(addon_path, "world_behavior_packs.json"),
        expected_entries(behavior_packs),
    )
    sync_file(
        os.path.join(addon_path, "world_resource_packs.json"),
        expected_entries(resource_packs),
    )


def deploy_addon_packs(addon):
    """将 Addon 的 behavior_packs 和 resource_packs 拷贝到游戏运行目录。
    
    这是因为 MC Netease 客户端在独立启动时，可能无法正确从 LocalComponentPathsDict 
    加载所有资源，手动拷贝到 AppData 下的 behavior_packs/resource_packs 目录是更可靠的做法。
    """
    print(f"正在同步 Addon 资源到游戏 AppData 目录...")
    
    # 构造 com.netease 路径
    com_netease_dir = os.path.join(os.environ["APPDATA"], "MinecraftPE_Netease", "games", "com.netease")
    target_bp_root = os.path.join(com_netease_dir, "behavior_packs")
    target_rp_root = os.path.join(com_netease_dir, "resource_packs")
    
    os.makedirs(target_bp_root, exist_ok=True)
    os.makedirs(target_rp_root, exist_ok=True)
    
    # 部署 Behavior Packs
    for bp in addon["behavior_packs"]:
        src = os.path.join(addon["path"], bp["dir_name"])
        dst = os.path.join(target_bp_root, bp["dir_name"])
        print(f"  部署行为包: {bp['dir_name']}")
        if os.path.exists(dst):
            try:
                shutil.rmtree(dst)
            except Exception as e:
                print(f"  警告: 无法清理旧的行为包 {dst}: {e}")
        try:
            shutil.copytree(src, dst)
        except Exception as e:
            print(f"  错误: 无法拷贝行为包到 {dst}: {e}")
        
    # 部署 Resource Packs
    for rp in addon["resource_packs"]:
        src = os.path.join(addon["path"], rp["dir_name"])
        dst = os.path.join(target_rp_root, rp["dir_name"])
        print(f"  部署资源包: {rp['dir_name']}")
        if os.path.exists(dst):
            try:
                shutil.rmtree(dst)
            except Exception as e:
                print(f"  警告: 无法清理旧的资源包 {dst}: {e}")
        try:
            shutil.copytree(src, dst)
        except Exception as e:
            print(f"  错误: 无法拷贝资源包到 {dst}: {e}")
    
    print("资源同步完成。\n")


def list_addons():
    """扫描 Addon 目录，返回所有 Addon 信息列表。"""
    addons = []
    if not os.path.exists(ADDON_DIR):
        return addons
    for d in os.listdir(ADDON_DIR):
        addon_path = os.path.join(ADDON_DIR, d)
        if os.path.isdir(addon_path):
            addons.append(scan_addon(addon_path))
    return addons


# ============ 配置生成 ============

def find_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def generate_config(addon, launcher_port, logging_port):
    """根据 user.json + game.json + Addon 信息生成 cppconfig。"""
    token = base64.b64encode(os.urandom(16)).decode()

    resource_pack_dirs = [rp["dir_name"] for rp in addon["resource_packs"]]
    behavior_pack_dirs = [bp["dir_name"] for bp in addon["behavior_packs"]]
    all_pack_uuids = [bp["uuid"] for bp in addon["behavior_packs"]] + \
                     [rp["uuid"] for rp in addon["resource_packs"]]

    os.makedirs(GEN_CONFIG_DIR, exist_ok=True)
    config_path = os.path.join(GEN_CONFIG_DIR, f"{addon['id']}.cppconfig")

    config = {
        "version": GAME_VERSION,
        "client_type": 0,
        "MainComponentId": addon["id"],
        "LocalComponentPathsDict": {
            addon["id"]: {
                "cfg_path": addon["path"],
                "work_path": addon["path"],
            }
        },
        "LocalComponentPaths": None,
        "world_info": {
            "level_id": addon["id"],
            "game_type": GAME_CFG["game_type"],
            "difficulty": GAME_CFG["difficulty"],
            "permission_level": GAME_CFG["permission_level"],
            "cheat": GAME_CFG["cheat"],
            "cheat_info": GAME_CFG["cheat_info"],
            "resource_packs": resource_pack_dirs,
            "behavior_packs": behavior_pack_dirs,
            "name": addon["name"],
            "world_type": GAME_CFG["world_type"],
            "start_with_map": GAME_CFG["start_with_map"],
            "bonus_items": GAME_CFG["bonus_items"],
            "seed": GAME_CFG["seed"],
        },
        "room_info": {
            "ip": "",
            "port": 0,
            "muiltClient": False,
            "room_name": "",
            "token": token,
            "room_id": 0,
            "host_id": 0,
            "allow_pe": True,
            "max_player": 0,
            "visibility_mode": 0,
            "is_pe": False,
            "tag_ids": None,
            "item_ids": [],
        },
        "player_info": {
            "user_id": USER_CFG["player_user_id"],
            "user_name": USER_CFG["player_user_name"],
            "urs": USER_CFG["account"],
        },
        "skin_info": {
            "skin": USER_CFG["skin_path"],
        },
        "anti_addiction_info": {
            "enable": False,
            "left_time": 0,
            "exp_multiplier": 1.0,
            "block_multplier": 1.0,
            "first_message": "",
        },
        "misc": {
            "multiplayer_game_type": 0,
            "game_id": None,
            "auth_server_url": USER_CFG["auth_server_url"],
            "launcher_port": launcher_port,
            "sensitive_word_file": "",
            "is_store_enabled": 1,
        },
        "path": config_path,
        "web_server_url": USER_CFG["web_server_url"],
        "core_server_url": USER_CFG["core_server_url"],
        "last_play_time": int(time.time()),
        "vip_using_mod": all_pack_uuids,
        "isCloud": False,
    }

    return config, config_path


def save_config(config_data, config_path):
    os.makedirs(os.path.dirname(config_path), exist_ok=True)
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config_data, f, ensure_ascii=False, indent=2)


# ============ 游戏启动 ============

def generate_error_log_path():
    os.makedirs(ERROR_LOG_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
    return os.path.join(ERROR_LOG_DIR, f"{timestamp}.log")


def launch_game(config_path, logging_port, error_log_path=None):
    if error_log_path is None:
        error_log_path = generate_error_log_path()

    logging_ip = GAME_CFG["logging_ip"]

    cmd = [
        GAME_EXE,
        f'config={config_path}',
        f'errorlog={error_log_path}',
        'dc_tag1=studio_no_launcher',
        f'dc_web={USER_CFG["dc_web"]}',
        f'dc_uid={USER_CFG["dc_uid"]}',
        f'loggingIP={logging_ip}',
        f'loggingPort={logging_port}',
    ]

    print(f"\n启动命令:")
    print(f"  {GAME_EXE}")
    for arg in cmd[1:]:
        print(f"    {arg}")
    print()

    process = subprocess.Popen(cmd, cwd=os.path.dirname(GAME_EXE))
    return process


# ============ 命令行参数 ============

def parse_args():
    parser = argparse.ArgumentParser(
        description="MC Netease 游戏启动器 - 支持命令行参数，适合 AI Agent 调用",
    )
    parser.add_argument(
        "--show-projects", action="store_true",
        help="以 JSON 格式输出所有可用项目（Addon）列表，然后退出",
    )
    parser.add_argument(
        "--project",
        help="要启动的项目名称或 ID（支持模糊匹配）。不指定则进入交互选择模式",
    )
    parser.add_argument(
        "--launcher-port", type=int, default=0,
        help="Launcher TCP 服务器端口号（默认自动分配）",
    )
    parser.add_argument(
        "--logging-port", type=int, default=0,
        help="Logging TCP 服务器端口号（默认自动分配）",
    )
    parser.add_argument(
        "--input-controller", action="store_true",
        help="同时启动 InputController 键鼠模拟控制器",
    )
    parser.add_argument(
        "--input-port", type=int, default=19200,
        help="InputController 监听端口（默认 19200）",
    )
    parser.add_argument(
        "--window-title", default="Minecraft",
        help="游戏窗口标题关键词（默认 'Minecraft'）",
    )
    return parser.parse_args()


def find_addon_by_query(addons, query):
    """根据名称或 ID 匹配 Addon，支持精确匹配和模糊匹配。"""
    query_lower = query.lower()

    # 精确匹配 ID 或名称
    for addon in addons:
        if addon["id"] == query or addon["name"] == query:
            return addon

    # 模糊匹配：ID 或名称包含 query
    matches = []
    for addon in addons:
        if query_lower in addon["id"].lower() or query_lower in addon["name"].lower():
            matches.append(addon)

    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        print(f"错误: '{query}' 匹配到多个项目:", file=sys.stderr)
        for m in matches:
            print(f"  - {m['name']} (ID: {m['id']})", file=sys.stderr)
        print("请使用更精确的名称或完整 ID", file=sys.stderr)
        sys.exit(1)

    return None


# ============ 主流程 ============

def show_projects():
    """以 JSON 格式输出所有可用项目，供 AI Agent 解析。"""
    addons = list_addons()
    projects = []
    for addon in addons:
        projects.append({
            "id": addon["id"],
            "name": addon["name"],
            "behavior_packs": len(addon["behavior_packs"]),
            "resource_packs": len(addon["resource_packs"]),
        })
    print(json.dumps(projects, ensure_ascii=False, indent=2))


def main():
    args = parse_args()

    # --show-projects 模式：输出项目列表后退出
    if args.show_projects:
        show_projects()
        return

    print("=" * 50)
    print("  MC Netease 独立启动器")
    print("=" * 50)
    print()

    # 检查游戏 exe
    if not os.path.exists(GAME_EXE):
        print(f"错误: 找不到游戏文件 {GAME_EXE}", file=sys.stderr)
        sys.exit(1)

    # 扫描 Addon
    addons = list_addons()
    if not addons:
        print(f"错误: 在 {ADDON_DIR} 下没有找到 Addon", file=sys.stderr)
        sys.exit(1)

    # 选择 Addon：命令行指定 or 交互选择
    if args.project:
        selected_addon = find_addon_by_query(addons, args.project)
        if not selected_addon:
            print(f"错误: 找不到匹配 '{args.project}' 的项目", file=sys.stderr)
            print("可用项目:", file=sys.stderr)
            for addon in addons:
                print(f"  - {addon['name']} (ID: {addon['id']})", file=sys.stderr)
            sys.exit(1)
        print(f"已选择: {selected_addon['name']}")
    else:
        print("可用的 Addon:")
        for i, addon in enumerate(addons):
            bp_count = len(addon["behavior_packs"])
            rp_count = len(addon["resource_packs"])
            print(f"  [{i}] {addon['name']} (ID: {addon['id'][:8]}..., BP:{bp_count} RP:{rp_count})")
        print()

        while True:
            try:
                choice = input(f"请选择 Addon [0-{len(addons)-1}]: ").strip()
                idx = int(choice)
                if 0 <= idx < len(addons):
                    break
            except (ValueError, EOFError):
                pass
            print("无效选择，请重试")

        selected_addon = addons[idx]
        print(f"\n已选择: {selected_addon['name']}")

    # 分配端口（命令行指定 > 自动分配）
    launcher_port = args.launcher_port if args.launcher_port else find_free_port()
    logging_port = args.logging_port if args.logging_port else find_free_port()

    sync_world_packs_json(selected_addon)
    deploy_addon_packs(selected_addon)

    config_data, config_path = generate_config(selected_addon, launcher_port, logging_port)
    save_config(config_data, config_path)
    print(f"配置已生成: {config_path}")
    print(f"  launcher_port = {launcher_port}")
    print(f"  logging_port  = {logging_port}")

    error_log_path = generate_error_log_path()
    print(f"  error_log = {error_log_path}")

    # 日志文件时间戳
    log_timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")

    # 启动 Launcher TCP 服务器
    launcher_server = TCPServer(
        name="Launcher",
        host="127.0.0.1",
        port=launcher_port,
        log_file=os.path.join(LOG_OUTPUT_DIR, f"launcher_{log_timestamp}.log"),
    )
    launcher_server.start()

    # 启动 Logging TCP 服务器
    logging_ip = GAME_CFG["logging_ip"]
    logging_server = TCPServer(
        name="Logging",
        host=logging_ip,
        port=logging_port,
        log_file=os.path.join(LOG_OUTPUT_DIR, f"gamelog_{log_timestamp}.log"),
    )
    logging_server.start()

    # 可选：启动 InputController
    input_controller_proc = None
    if args.input_controller:
        input_controller_script = os.path.join(PROJECT_DIR, "input_controller.py")
        if os.path.exists(input_controller_script):
            input_cmd = [
                sys.executable, input_controller_script,
                "--host", "127.0.0.1",
                "--port", str(args.input_port),
                "--window-title", args.window_title,
            ]
            input_controller_proc = subprocess.Popen(input_cmd)
            print(f"InputController 已启动, PID: {input_controller_proc.pid}, 端口: {args.input_port}")
        else:
            print(f"警告: 找不到 {input_controller_script}, 跳过 InputController")

    # 启动游戏
    process = launch_game(config_path, logging_port, error_log_path)
    print(f"游戏进程已启动, PID: {process.pid}")

    # 等待游戏退出
    print("等待游戏退出... (Ctrl+C 可强制退出启动器)\n")
    try:
        retcode = process.wait()
        print(f"\n游戏已退出, 返回码: {retcode}")
    except KeyboardInterrupt:
        print("\n启动器被中断")
    finally:
        launcher_server.stop()
        logging_server.stop()
        if input_controller_proc:
            input_controller_proc.terminate()
            input_controller_proc.wait(timeout=5)
            print("InputController 已停止")

    print(f"\n日志文件:")
    print(f"  Launcher: {launcher_server.log_path}")
    print(f"  GameLog:  {logging_server.log_path}")

    if os.path.exists(error_log_path) and os.path.getsize(error_log_path) > 0:
        print(f"  ErrorLog: {error_log_path}")


if __name__ == "__main__":
    main()
