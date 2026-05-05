"""
InputController - 外部键鼠模拟控制器

运行在游戏进程外部，通过 TCP 接收游戏内 mctest InputBridge 的指令，
使用 Win32 API (ctypes.windll) 模拟键盘和鼠标输入到游戏窗口。

核心设计：所有耗时操作在后台线程执行，立即回复 accepted 给游戏侧，
确保游戏 tick 不被阻塞。

零外部依赖，仅使用 Python 3 标准库 + Windows ctypes。

使用方式:
    python input_controller.py --port 19200
    python input_controller.py --port 19200 --window-title "Minecraft"

通信协议 (JSON over TCP, \\n 分隔):
    请求: {"id": N, "action": "mouse_hold", "params": {"button": "left", "duration_ms": 5000}}
    响应: {"id": N, "status": "accepted"}   ← 立即返回，不等执行完成
"""

import argparse
import ctypes
import ctypes.wintypes
import json
import socket
import sys
import threading
import time
from datetime import datetime

# ============================================================================
# Win32 常量和结构体
# ============================================================================

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_KEYDOWN = 0x0000
KEYEVENTF_KEYUP = 0x0002

SW_RESTORE = 9


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.wintypes.LONG),
        ("dy", ctypes.wintypes.LONG),
        ("mouseData", ctypes.wintypes.DWORD),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("time", ctypes.wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.wintypes.WORD),
        ("wScan", ctypes.wintypes.WORD),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("time", ctypes.wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


# ============================================================================
# 虚拟键码映射
# ============================================================================

VK_MAP = {
    "a": 0x41, "b": 0x42, "c": 0x43, "d": 0x44, "e": 0x45,
    "f": 0x46, "g": 0x47, "h": 0x48, "i": 0x49, "j": 0x4A,
    "k": 0x4B, "l": 0x4C, "m": 0x4D, "n": 0x4E, "o": 0x4F,
    "p": 0x50, "q": 0x51, "r": 0x52, "s": 0x53, "t": 0x54,
    "u": 0x55, "v": 0x56, "w": 0x57, "x": 0x58, "y": 0x59,
    "z": 0x5A,
    "0": 0x30, "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
    "5": 0x35, "6": 0x36, "7": 0x37, "8": 0x38, "9": 0x39,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73,
    "f5": 0x74, "f6": 0x75, "f7": 0x76, "f8": 0x77,
    "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "escape": 0x1B, "esc": 0x1B,
    "tab": 0x09, "space": 0x20,
    "enter": 0x0D, "return": 0x0D,
    "backspace": 0x08, "delete": 0x2E, "insert": 0x2D,
    "shift": 0x10, "lshift": 0xA0, "rshift": 0xA1,
    "ctrl": 0x11, "lctrl": 0xA2, "rctrl": 0xA3,
    "alt": 0x12, "lalt": 0xA4, "ralt": 0xA5,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
}

MOUSE_BUTTON_MAP = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


# ============================================================================
# Win32 输入发送
# ============================================================================

def send_input(*inputs):
    n = len(inputs)
    arr = (INPUT * n)(*inputs)
    user32.SendInput(n, ctypes.pointer(arr), ctypes.sizeof(INPUT))


def make_mouse_input(flags, dx=0, dy=0):
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi.dx = dx
    inp.union.mi.dy = dy
    inp.union.mi.dwFlags = flags
    inp.union.mi.time = 0
    inp.union.mi.dwExtraInfo = None
    return inp


def make_key_input(vk, flags=0):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki.wVk = vk
    inp.union.ki.wScan = 0
    inp.union.ki.dwFlags = flags
    inp.union.ki.time = 0
    inp.union.ki.dwExtraInfo = None
    return inp


# ============================================================================
# 窗口管理
# ============================================================================

def find_game_window(title_keyword="Minecraft"):
    result = []

    def enum_callback(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if title_keyword.lower() in buf.value.lower():
                    result.append(hwnd)
        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(
        ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM,
    )
    user32.EnumWindows(WNDENUMPROC(enum_callback), 0)
    return result[0] if result else None


def focus_window(hwnd):
    if not hwnd:
        return False
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.1)
    return True


# ============================================================================
# 输入操作执行（在后台线程中调用）
# ============================================================================

def do_mouse_click(button="left", hold_ms=100):
    down_flag, up_flag = MOUSE_BUTTON_MAP.get(button, MOUSE_BUTTON_MAP["left"])
    send_input(make_mouse_input(down_flag))
    time.sleep(hold_ms / 1000.0)
    send_input(make_mouse_input(up_flag))


def do_mouse_hold(button="left", duration_ms=1000):
    down_flag, up_flag = MOUSE_BUTTON_MAP.get(button, MOUSE_BUTTON_MAP["left"])
    send_input(make_mouse_input(down_flag))
    time.sleep(duration_ms / 1000.0)
    send_input(make_mouse_input(up_flag))


def do_mouse_move(dx=0, dy=0):
    send_input(make_mouse_input(MOUSEEVENTF_MOVE, dx=dx, dy=dy))


def do_key_press(key, hold_ms=100):
    vk = VK_MAP.get(key.lower())
    if vk is None:
        return False
    send_input(make_key_input(vk, KEYEVENTF_KEYDOWN))
    time.sleep(hold_ms / 1000.0)
    send_input(make_key_input(vk, KEYEVENTF_KEYUP))
    return True


def do_key_hold(key, duration_ms=1000):
    vk = VK_MAP.get(key.lower())
    if vk is None:
        return False
    send_input(make_key_input(vk, KEYEVENTF_KEYDOWN))
    time.sleep(duration_ms / 1000.0)
    send_input(make_key_input(vk, KEYEVENTF_KEYUP))
    return True


def do_combo(actions):
    """并行执行多个操作"""
    threads = []
    for act in actions:
        t = _make_action_thread(act)
        if t:
            threads.append(t)

    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)


def do_sequence(steps):
    """顺序执行操作序列"""
    for step in steps:
        action_type = step.get("action", "")

        if action_type == "wait":
            time.sleep(step.get("ms", 100) / 1000.0)
        elif action_type == "mouse_click":
            do_mouse_click(step.get("button", "left"), step.get("hold_ms", 100))
        elif action_type == "mouse_hold":
            do_mouse_hold(step.get("button", "left"), step.get("duration_ms", 1000))
        elif action_type == "mouse_move":
            do_mouse_move(step.get("dx", 0), step.get("dy", 0))
        elif action_type == "key_press":
            do_key_press(step.get("key", ""), step.get("hold_ms", 100))
        elif action_type == "key_hold":
            do_key_hold(step.get("key", ""), step.get("duration_ms", 1000))


def _make_action_thread(act):
    """根据 action dict 创建执行线程"""
    action_type = act.get("action", "")
    if action_type == "key_hold":
        return threading.Thread(
            target=do_key_hold,
            args=(act.get("key", "w"), act.get("duration_ms", 1000)),
        )
    elif action_type == "key_press":
        return threading.Thread(
            target=do_key_press,
            args=(act.get("key", "w"), act.get("hold_ms", 100)),
        )
    elif action_type == "mouse_hold":
        return threading.Thread(
            target=do_mouse_hold,
            args=(act.get("button", "left"), act.get("duration_ms", 1000)),
        )
    elif action_type == "mouse_click":
        return threading.Thread(
            target=do_mouse_click,
            args=(act.get("button", "left"), act.get("hold_ms", 100)),
        )
    elif action_type == "mouse_move":
        return threading.Thread(
            target=do_mouse_move,
            args=(act.get("dx", 0), act.get("dy", 0)),
        )
    return None


# ============================================================================
# 任务追踪器 - 跟踪后台执行的操作
# ============================================================================

class TaskTracker:
    """追踪后台执行的输入操作数量"""

    def __init__(self):
        self._active = 0
        self._lock = threading.Lock()

    def start_task(self):
        with self._lock:
            self._active += 1

    def finish_task(self):
        with self._lock:
            self._active = max(0, self._active - 1)

    @property
    def active_count(self):
        with self._lock:
            return self._active

    @property
    def is_busy(self):
        return self.active_count > 0


# ============================================================================
# TCP 服务器
# ============================================================================

class InputControllerServer:
    """
    TCP 服务器，监听来自游戏内 InputBridge 的指令

    核心特性：
    - 收到指令后立即回复 {"status": "accepted"}
    - 在后台线程中执行耗时的键鼠操作
    - 支持 query_status 查询当前是否有操作正在执行

    参数:
        host: 监听地址
        port: 监听端口
        window_title: 游戏窗口标题关键词
    """

    def __init__(self, host="127.0.0.1", port=19200, window_title="Minecraft"):
        self.host = host
        self.port = port
        self.window_title = window_title
        self.server_socket = None
        self.running = False
        self.game_hwnd = None
        self._lock = threading.Lock()
        self._tracker = TaskTracker()

    def _log(self, msg):
        timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{timestamp}] [InputCtrl] {msg}")

    def start(self):
        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server_socket.bind((self.host, self.port))
        self.server_socket.listen(2)
        self.server_socket.settimeout(1.0)
        self.running = True

        self._log(f"已启动, 监听 {self.host}:{self.port}")
        self._log(f"等待游戏窗口 '{self.window_title}' ...")

        threading.Thread(target=self._find_window_loop, daemon=True).start()

        while self.running:
            try:
                client, addr = self.server_socket.accept()
                self._log(f"新连接: {addr}")
                threading.Thread(
                    target=self._handle_client,
                    args=(client, addr),
                    daemon=True,
                ).start()
            except socket.timeout:
                continue
            except OSError:
                break

    def stop(self):
        self.running = False
        if self.server_socket:
            self.server_socket.close()
        self._log("已关闭")

    def _find_window_loop(self):
        while self.running and not self.game_hwnd:
            hwnd = find_game_window(self.window_title)
            if hwnd:
                self.game_hwnd = hwnd
                self._log(f"已找到游戏窗口: hwnd={hwnd}")
            time.sleep(2)

    def _handle_client(self, client, addr):
        recv_buf = ""
        try:
            while self.running:
                data = client.recv(4096)
                if not data:
                    break
                recv_buf += data.decode("utf-8", errors="replace")

                while "\n" in recv_buf:
                    line, recv_buf = recv_buf.split("\n", 1)
                    line = line.strip()
                    if not line:
                        continue
                    response = self._dispatch(line)
                    client.sendall((json.dumps(response) + "\n").encode("utf-8"))

        except (ConnectionResetError, OSError):
            pass
        finally:
            self._log(f"断开: {addr}")
            client.close()

    def _dispatch(self, raw):
        """
        指令分发：
        - query_status / signal: 同步处理，直接返回结果
        - 其他操作: 立即返回 accepted，后台线程执行
        """
        try:
            cmd = json.loads(raw)
        except json.JSONDecodeError as e:
            return {"id": 0, "status": "error", "msg": f"JSON error: {e}"}

        msg_id = cmd.get("id", 0)
        action = cmd.get("action", "")
        params = cmd.get("params", {})

        self._log(f"指令: {action} (id={msg_id})")

        # 同步处理的指令
        if action == "query_status":
            return {
                "id": msg_id,
                "status": "ok",
                "busy": self._tracker.is_busy,
                "active_tasks": self._tracker.active_count,
            }

        if action == "signal":
            signal = params.get("signal", "")
            self._log(f"信号: {signal}, data={params.get('data')}")
            return {"id": msg_id, "status": "accepted"}

        # 异步处理的指令：立即返回 accepted，后台执行
        threading.Thread(
            target=self._execute_action,
            args=(msg_id, action, params),
            daemon=True,
        ).start()

        return {"id": msg_id, "status": "accepted"}

    def _execute_action(self, msg_id, action, params):
        """在后台线程中执行实际的键鼠操作"""
        self._tracker.start_task()
        try:
            # 确保游戏窗口在前台
            self._ensure_focus()

            if action == "mouse_click":
                do_mouse_click(
                    button=params.get("button", "left"),
                    hold_ms=params.get("hold_ms", 100),
                )
            elif action == "mouse_hold":
                do_mouse_hold(
                    button=params.get("button", "left"),
                    duration_ms=params.get("duration_ms", 1000),
                )
            elif action == "mouse_move":
                do_mouse_move(
                    dx=params.get("dx", 0),
                    dy=params.get("dy", 0),
                )
            elif action == "key_press":
                do_key_press(
                    key=params.get("key", ""),
                    hold_ms=params.get("hold_ms", 100),
                )
            elif action == "key_hold":
                do_key_hold(
                    key=params.get("key", ""),
                    duration_ms=params.get("duration_ms", 1000),
                )
            elif action == "combo":
                do_combo(params.get("actions", []))
            elif action == "sequence":
                do_sequence(params.get("steps", []))
            else:
                self._log(f"未知指令: {action}")

            self._log(f"完成: {action} (id={msg_id})")

        except Exception as e:
            self._log(f"执行失败: {action} (id={msg_id}): {e}")
        finally:
            self._tracker.finish_task()

    def _ensure_focus(self):
        with self._lock:
            if not self.game_hwnd:
                self.game_hwnd = find_game_window(self.window_title)

            if self.game_hwnd:
                if not user32.IsWindow(self.game_hwnd):
                    self._log("窗口失效，重新查找...")
                    self.game_hwnd = find_game_window(self.window_title)

                if self.game_hwnd:
                    fg = user32.GetForegroundWindow()
                    if fg != self.game_hwnd:
                        focus_window(self.game_hwnd)


# ============================================================================
# 命令行入口
# ============================================================================

def parse_args():
    parser = argparse.ArgumentParser(
        description="InputController - MC 游戏键鼠模拟控制器",
    )
    parser.add_argument(
        "--host", default="127.0.0.1",
        help="监听地址 (默认 127.0.0.1)",
    )
    parser.add_argument(
        "--port", type=int, default=19200,
        help="监听端口 (默认 19200)",
    )
    parser.add_argument(
        "--window-title", default="Minecraft",
        help="游戏窗口标题关键词 (默认 'Minecraft')",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    print("=" * 50)
    print("  MC InputController - 键鼠模拟控制器")
    print("=" * 50)
    print(f"  监听: {args.host}:{args.port}")
    print(f"  窗口: {args.window_title}")
    print()

    server = InputControllerServer(
        host=args.host,
        port=args.port,
        window_title=args.window_title,
    )

    try:
        server.start()
    except KeyboardInterrupt:
        print("\n中断")
    finally:
        server.stop()


if __name__ == "__main__":
    main()
