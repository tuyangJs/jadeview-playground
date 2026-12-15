from __future__ import annotations
import argparse
from base64 import b64decode
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import ctypes as C
import json
import os
from pathlib import Path
import platform
import re
from struct import calcsize, unpack_from
import sys
import threading
import time
from urllib.parse import urlsplit
import webbrowser
from .dev import vite_frontend
from .layout import layout_bounds


def jadeui_root():
    """Locate the jadeui SDK checkout this host is built against."""
    override = os.environ.get("JADEUI_SDK_PATH")
    candidates = [Path(override)] if override else []
    candidates.append(Path(__file__).resolve().parents[3] / "Jadeui")
    for candidate in candidates:
        if (candidate / "jadeui" / "__init__.py").is_file():
            return candidate
    return None


SDK_ROOT = jadeui_root()
if SDK_ROOT is None:
    raise ImportError("未找到 jadeui SDK，请把 JADEUI_SDK_PATH 指向 jadeui 仓库根目录")
if str(SDK_ROOT) not in sys.path:
    sys.path.insert(0, str(SDK_ROOT))

from jadeui import (Clipboard, IPCManager, JadeUIApp, JadeUIError, Japk, LocalServer, Menu,
    Notification, Storage, System, Tray, WebView, WebViewSettings, Window, on_app_event,
    on_webview_event, on_window_event)
from jadeui.core.types import JadeSplashOptions


def utf8(value):
    """把可选字符串转成运行库需要的 UTF-8 字节"""
    return value.encode("utf-8") if isinstance(value, str) else value


def frame_style_for(title_bar_style, frameless):
    """把 3.x 的 title_bar_style/noframe 组合映射成 jadeui 的 frame_style。

    jadeui 只暴露 normal / no-titlebar / borderless / title-overlay 四种固定组合，
    没有 BarOverlay_Rounded，也没有「无边框 + 覆盖层」；这里取最接近的组合。
    """
    if frameless:
        return "borderless"
    return {"default": "normal", "hidden": "no-titlebar", "BarOverlay": "title-overlay",
        "BarOverlay_Rounded": "title-overlay"}.get(title_bar_style, "normal")


def resolve_root() -> Path:
    """Resolve the workspace/bundle root for both source runs and compiled executables."""
    onefile_dir = os.environ.get("NUITKA_ONEFILE_DIRECTORY")
    if onefile_dir:
        exe_dir = Path(onefile_dir).resolve()
    elif "__compiled__" in globals():
        argv0 = Path(sys.argv[0]).resolve() if sys.argv and sys.argv[0] else None
        exe_dir = argv0.parent if argv0 and (argv0.exists() or argv0.suffix.lower() == ".exe") else Path(sys.executable).resolve().parent
    elif getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
    else:
        return Path(__file__).resolve().parents[2]

    for candidate in (exe_dir, exe_dir.parent):
        if (candidate / "runtime").is_dir() and (
            (candidate / "web" / "index.html").is_file()
            or (candidate / "web" / "dist" / "index.html").is_file()
        ):
            return candidate
    for candidate in (exe_dir, exe_dir.parent):
        if (candidate / "runtime").is_dir() or (candidate / "web").is_dir():
            return candidate
    return exe_dir


def resolve_default_frontend(root: Path) -> Path:
    """Prefer `web/dist` when running in repo, or `web/` when deployed flat next to the exe."""
    for candidate in (root / "web" / "dist", root / "web"):
        if (candidate / "index.html").is_file():
            return candidate
    return root / "web" / "dist"


ROOT = resolve_root()
CHANNEL = "playground"
APP_SIGNATURE = "jadeview-next-playground"
APP_TITLE = "JadeView Playground"
LOGO = ROOT / "assets/playground.png"
MAIN_WINDOW_BACKGROUND = "#202020"
LIGHT_WINDOW_BACKGROUND = "#f3f3f3"
MAIN_TITLEBAR_HEIGHT = 48
DWMSBT_MIN_BUILD = 22621
VER_NT_WORKSTATION = 1
MATERIALS = {"default", "mica", "micaAlt", "jademica", "acrylic", "mica_keepActive", "micaAlt_keepActive", "jademica_keepActive", "acrylic_keepActive"}


def windows_system_dark() -> bool:
    if os.name != "nt":
        return True
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(value) == 0
    except OSError:
        return True

def decode_splash_logo(encoded):
    """Validate the small PNG produced by the page before passing it to JadeView."""
    if not isinstance(encoded, str) or len(encoded) > 1_500_000:
        raise ValueError("启动画面 LOGO 数据无效或过大")
    try:
        data = b64decode(encoded, validate=True)
    except ValueError as error:
        raise ValueError("启动画面 LOGO 数据无效") from error
    if len(data) < 24 or data[:16] != bytes.fromhex("89504e470d0a1a0a0000000d49484452"):
        raise ValueError("启动画面 LOGO 必须为 PNG")
    width, height = unpack_from(">II", data, 16)
    if width != height or not 1 <= width <= 512:
        raise ValueError("启动画面 LOGO 必须是正方形，且最大为 512 × 512")
    return data


def splash_color(value, default):
    if value is None:
        return default
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("启动画面的颜色应为 #RRGGBB")
    # The picker supplies RGB, while JadeSplashOptions packs colors as 0xAARRGGBB.
    return 0xFF000000 | int(value[1:], 16)


class Playground:
    def __init__(self, library: Path, frontend: Path, data: Path, example=None, *, dev_origin=None):
        # jadeui 用自己的下载器/查找器定位运行库，这里把 --dll / 默认路径交给它。
        os.environ["JADEVIEW_LIBRARY"] = str(library)
        self.app = JadeUIApp()
        self.frontend, self.data, self.example = frontend, data, example
        self.dev_origin = dev_origin
        self.ready, self.stopped = threading.Event(), threading.Event()
        self.lock = threading.RLock()
        self.commands = ThreadPoolExecutor(max_workers=1, thread_name_prefix="playground")
        self.events = deque(maxlen=400)
        self.serial = 0
        self.windows, self.panes, self.trusted = {}, {}, set()
        self.window_objects = {}
        self.controllers = {}
        self.menu_selections = {}
        self.custom_popup_state = None
        self.context = threading.local()
        # url -> 拥有该资源的 WebView ID
        self.resources = {}
        self.ipc = self.subscription = self.entry = None
        self.main_window = self.controller = 0
        self.main_window_object = None
        self.tray = None
        self.next_profile = 0
        self.permission_policies = {}
        self.tray_topmost = False
        self.initialized = False
        self.trace_enabled = os.environ.get("JADEVIEW_PLAYGROUND_TRACE") == "1"
        self.open_started = {}
        self.theme = "System"
        self.is_windows = os.name == "nt"
        self.is_win11 = False
        self.keep_active_backdrop = False

    def record(self, event):
        with self.lock:
            self.serial += 1
            # Large IPC bodies and personal file contents never enter the event log.
            body = json.dumps(event, ensure_ascii=False, default=str)
            if len(body) > 4096:
                event = {**event, "data": body[:4000] + "…"}
            self.events.append({"index": self.serial, "timeNs": str(time.perf_counter_ns()), **event})

    def trace(self, name, started, **fields):
        if self.trace_enabled:
            print("PLAYGROUND_TIMING " + json.dumps({"stage": name,
                "elapsedNs": str(time.perf_counter_ns() - started), **fields}), flush=True)

    @staticmethod
    def localize_event(payload):
        """jadeui 事件字典 -> 前端依赖的事件记录（camelCase 字段保持不变）"""
        return {"name": payload.get("name", ""),
            "sourceKind": payload.get("source_kind", 0),
            "sourceId": str(payload.get("source_id", 0)),
            "windowId": payload.get("window_id", 0),
            "webviewId": payload.get("webview_id", 0),
            "sequence": str(payload.get("sequence", 0)),
            "requestId": str(payload.get("request_id", 0)),
            "state": payload.get("state", 0),
            "error": payload.get("error", 0),
            "replayed": bool(payload.get("replayed", False)),
            "data": payload.get("data")}

    def on_event(self, payload):
        event = self.localize_event(payload)
        self.record(event)
        if event["name"] == "app-ready":
            if isinstance(event["data"], dict) and event["data"].get("ok"):
                self.ready.set()
        if event["name"] == "window-created":
            started = self.open_started.get(event["windowId"])
            if started is not None:
                self.trace("window-ready", started, windowId=event["windowId"])
        if event["name"] == "window-closed":
            with self.lock:
                self.windows.pop(event["windowId"], None)
                self.window_objects.pop(event["windowId"], None)
                self.controllers.pop(event["windowId"], None)
                self.menu_selections.pop(event["windowId"], None)
            if event["windowId"] == self.main_window:
                self.stopped.set()
        if event["name"] == "webview-destroyed":
            view = event["webviewId"]
            self.panes.pop(view, None)
            self.trusted.discard(view)
            self.permission_policies.pop(view, None)
            for url, owner in list(self.resources.items()):
                if owner == view:
                    self.resources.pop(url, None)
        if event["name"] == "window-all-closed":
            self.stopped.set()
        if event["name"] == "tray-event" and isinstance(event["data"], dict):
            print("TRAY_EVENT " + str(event["data"].get("event")), flush=True)
            if event["data"].get("event") == "right-click":
                self.show_tray_menu()
        if event["name"] in ("menu-command", "context-menu-click") and isinstance(event.get("data"), dict):
            data = event["data"]
            item = str(data.get("item_id", ""))
            if event["name"] == "menu-command" and item.startswith("tray."):
                self.tray_command(item.removeprefix("tray."))
            identity = data.get("window_id") or event.get("windowId")
            if identity and item.startswith(("sample.", "context.", "popup.")):
                with self.lock:
                    window = self.windows.get(identity)
                    if window is None:
                        return
                    selection = {"name": event["name"], **data}
                    if item.startswith("popup."):
                        self.apply_custom_menu_command(item)
                        selection["state"] = dict(self.popup_menu_state())
                    if event["name"] == "menu-command" and item == "sample.checked" and window.get("customMenubar"):
                        checked = not window["menuChecked"]
                        try:
                            self.set_example_menu(identity, checked)
                        except (JadeUIError, RuntimeError) as error:
                            self.record({"name": "menu-update-error", "windowId": identity, "data": str(error)})
                        else:
                            selection["checked"] = checked
                    self.menu_selections[identity] = selection

    def set_example_menu(self, identity, checked):
        items = [{"label": "示例", "children": [
            {"id": "sample.hello", "label": "发送事件", "icon_path": LOGO},
            {"type": "separator"},
            {"id": "sample.checked", "label": "复选示例", "type": "checkbox", "checked": checked},
        ]}]
        if not Menu.set_window_menu(identity, items):
            raise RuntimeError("window menu rejected")
        self.windows[identity].update({"customMenubar": True, "menuChecked": checked})

    def popup_menu_state(self):
        """自定义菜单的单选/多选状态，仅在宿主内存中保存。"""
        if self.custom_popup_state is None:
            self.custom_popup_state = {
                "theme": "system",
                "icons": True,
                "shortcuts": True,
                "wrap": True,
            }
        return self.custom_popup_state

    def custom_menu_items(self, variant):
        """按示例页的四个入口生成菜单模板：基本、多级、单选与多选、右键。"""
        state = self.popup_menu_state()
        icon = {"icon_path": LOGO} if state["icons"] else {}

        def command(item_id, label, accelerator=""):
            row = {"id": item_id, "label": label}
            if accelerator and state["shortcuts"]:
                row["accelerator"] = accelerator
            return row

        if variant == "context":
            return self.custom_context_items()

        if variant == "selection":
            items = [
                {"id": f"popup.theme.{value}", "label": label, "type": "radio",
                 "checked": state["theme"] == value}
                for value, label in (("light", "浅色"), ("dark", "深色"), ("system", "跟随系统"))
            ]
            items.extend([
                {"type": "separator"},
                {"id": "popup.toggle.icons", "label": "显示图标", "type": "checkbox",
                 "checked": state["icons"]},
                {"id": "popup.toggle.shortcuts", "label": "显示快捷键", "type": "checkbox",
                 "checked": state["shortcuts"]},
                {"type": "separator"},
                {"id": "popup.reset", "label": "恢复默认设置", "danger": True},
            ])
            return items

        if variant == "cascade":
            return [
                {"label": "文件", "children": [
                    {**command("popup.new", "新建文件", "Ctrl+N"), **icon},
                    command("popup.open", "打开…", "Ctrl+O"),
                    {"label": "最近打开", "children": [
                        {"id": "popup.recent.design", "label": "设计稿.japk"},
                        {"id": "popup.recent.notes", "label": "说明文档.md"},
                        {"label": "更多历史", "children": [
                            {"id": "popup.recent.old", "label": "上周的备份.japk"},
                        ]},
                    ]},
                ]},
                {"label": "编辑", "children": [
                    {"id": "popup.wrap", "label": "自动换行", "type": "checkbox",
                     "checked": state["wrap"]},
                ]},
                {"type": "separator"},
                {"id": "popup.danger", "label": "删除全部文件", "danger": True},
            ]

        return [
            {**command("popup.new", "新建文件", "Ctrl+N"), **icon},
            command("popup.open", "打开…", "Ctrl+O"),
            {"label": "最近打开", "children": [
                {"id": "popup.recent.design", "label": "设计稿.japk"},
                {"id": "popup.recent.notes", "label": "说明文档.md"},
            ]},
            {"type": "separator"},
            {"id": "popup.toggle.icons", "label": "显示图标", "type": "checkbox",
             "checked": state["icons"]},
            {"id": "popup.wrap", "label": "自动换行", "type": "checkbox",
             "checked": state["wrap"]},
            {"type": "separator"},
            {"id": "popup.danger", "label": "删除全部文件", "danger": True},
        ]

    def custom_context_items(self):
        """右键区域弹出的菜单：与下拉菜单共用同一份单选/多选状态。"""
        state = self.popup_menu_state()
        return [
            {"id": "popup.new", "label": "新建文件"},
            {"id": "popup.open", "label": "打开…"},
            {"label": "最近打开", "children": [
                {"id": "popup.recent.design", "label": "设计稿.japk"},
                {"id": "popup.recent.notes", "label": "说明文档.md"},
            ]},
            {"type": "separator"},
            {"id": "popup.theme.light", "label": "浅色主题", "type": "radio",
             "checked": state["theme"] == "light"},
            {"id": "popup.theme.dark", "label": "深色主题", "type": "radio",
             "checked": state["theme"] == "dark"},
            {"id": "popup.theme.system", "label": "跟随系统", "type": "radio",
             "checked": state["theme"] == "system"},
            {"type": "separator"},
            {"id": "popup.wrap", "label": "自动换行", "type": "checkbox",
             "checked": state["wrap"]},
            {"type": "separator"},
            {"id": "popup.danger", "label": "删除全部文件", "danger": True},
        ]

    def apply_custom_menu_command(self, item):
        state = self.popup_menu_state()
        if item.startswith("popup.theme."):
            state["theme"] = item.removeprefix("popup.theme.")
        elif item == "popup.toggle.icons":
            state["icons"] = not state["icons"]
        elif item == "popup.toggle.shortcuts":
            state["shortcuts"] = not state["shortcuts"]
        elif item == "popup.wrap":
            state["wrap"] = not state["wrap"]
        elif item == "popup.reset":
            self.custom_popup_state = None

    def show_custom_popup(self, variant="basic", position=None):
        """完全自定义的弹出菜单：直接弹在调用窗口上，不创建示例窗口。"""
        identity = self.owned_window(None)
        items = self.custom_menu_items(variant)
        if position:
            return Menu.popup(items, identity, x=position[0], y=position[1])
        return Menu.popup(items, identity)

    def notify(self, text, title=APP_TITLE):
        return Notification.show(title, text)

    def window_for(self, identity):
        """取回创建时保存的 Window 对象（jadeui 的窗口对象与 ID 一一对应）"""
        window = self.window_objects.get(identity) or Window.get_window_by_id(identity)
        if window is None or window.id is None:
            raise ValueError("Unknown playground Window ID")
        return window

    def view_for(self, identity):
        return WebView(identity)

    def tray_command(self, item):
        """托盘菜单动作。菜单项见 show_tray_menu。"""
        window = self.main_window_object
        if item == "quit":
            self.stopped.set()
        elif item == "show" and window is not None:
            window.set_visible(True)
            window.focus()
        elif item == "minimize" and window is not None:
            window.minimize()
        elif item == "topmost" and window is not None:
            self.tray_topmost = not self.tray_topmost
            window.set_always_on_top(self.tray_topmost)
            self.notify(f"窗口置顶已{'开启' if self.tray_topmost else '关闭'}")
        elif item == "reset" and window is not None:
            window.set_size(1380, 880)
            window.set_position(120, 120)
            self.notify("窗口位置与大小已重置")
        elif item == "devtools" and self.controller:
            WebView(self.controller).open_devtools()
        elif item == "about":
            self.notify(f"{APP_TITLE} · 托盘菜单演示", "关于 Playground")

    def show_tray_menu(self):
        # 3.x 不再提供托盘菜单，右键时按鼠标位置弹出独立菜单。
        Menu.popup([
            {"id": "tray.show", "label": "显示主窗口", "icon_path": LOGO},
            {"label": "窗口", "children": [
                {"id": "tray.topmost", "label": "窗口置顶", "type": "checkbox",
                 "checked": self.tray_topmost},
                {"id": "tray.reset", "label": "重置位置与大小"},
                {"id": "tray.minimize", "label": "最小化到任务栏"},
            ]},
            {"id": "tray.devtools", "label": "开发者工具"},
            {"id": "tray.about", "label": "关于 Playground"},
            {"type": "separator"},
            {"id": "tray.quit", "label": "退出 Playground"},
        ])

    def configure_context_menu(self, source, payload):
        webview = WebView(source)
        mode = payload["mode"]
        if mode == "default":
            webview.set_context_menu([])
            return True
        if mode != "sample":
            raise ValueError("未知菜单模式")
        candidates = (
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts/seguisym.ttf",
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        )
        font = next((path for path in candidates if path.is_file()), None)
        # 3.x 模板用 item_id/children 表达 id 与子菜单；role 项写成 type="native"。
        items = [
            {"item_id": "context.image", "label": "PNG 图标", "icon_path": LOGO},
        ]
        if font:
            items.append({"item_id": "context.glyph", "label": "字体图标", "icon_path": font,
                          "icon_codepoint": 0x2605})
        items.extend([
            {"type": "separator"},
            {"type": "native", "label": "copy"},
            {"type": "native", "label": "selectAll"},
            {"item_id": "context.more", "label": "更多", "children": [
                {"item_id": "context.action", "label": "发送自定义事件"},
            ]},
        ])
        if not webview.set_context_menu(items):
            raise RuntimeError("context menu rejected")
        return True

    def bind_callbacks(self):
        @self.ipc.on(CHANNEL)
        def receive(source, raw):
            started = time.perf_counter_ns()
            try:
                payload = json.loads(raw) if raw else {}
                if not isinstance(payload, dict):
                    raise ValueError("Expected an object")
                result = self.commands.submit(self.dispatch, source, payload).result()
                self.trace("command", started, action=payload.get("action", "hello"), source=source)
                response = {"ok": True, "result": result,
                    "hostProcessingNs": str(time.perf_counter_ns() - started)}
            except Exception as error:
                response = {"ok": False, "error": str(error)}
                self.record({"name": "command-error", "webviewId": source,
                    "data": str(error)})
            return json.dumps(response, ensure_ascii=False)
        self.receive = receive

    def permission(self, webview_id, request):
        """3.x 权限决策：jadeui 的公共回调只接受 True/False（True=允许，False=默认）。"""
        try:
            event = json.loads(request) if request else {}
            decision = self.permission_policies.get(webview_id, 0)
            self.record({"name": "permission", "webviewId": webview_id,
                "data": event, "decision": decision})
            return decision == 1
        except Exception:
            return False

    def settings(self, values=None, *, dedicated=False):
        self.next_profile += 1
        allowed = {"autoplay", "allow_right_click", "incognito", "devtools",
            "zoom_factor", "background_color", "background_throttling",
            "password_autofill", "form_autofill", "user_agent", "preload_js"}
        values = {key: value for key, value in (values or {}).items() if key in allowed}
        values.setdefault("devtools", 1)
        values.setdefault("background_color", "#151a22")
        # Ordinary Windows views reuse the live environment. Local Linux views,
        # native file resources and explicit privacy/session tests need isolation.
        isolated = (dedicated or not self.is_windows or values.get("incognito")
            or values.get("background_throttling"))
        profile = "playground-" + str(self.next_profile) if isolated else None
        return WebViewSettings(
            autoplay=bool(values.get("autoplay", False)),
            background_throttling=int(values.get("background_throttling") or 0),
            allow_right_click=bool(values.get("allow_right_click", True)),
            ua=utf8(values.get("user_agent")),
            preload_js=utf8(values.get("preload_js")),
            autofill=bool(values.get("password_autofill", False)),
            general_autofill_enabled=bool(values.get("form_autofill", False)),
            incognito=bool(values.get("incognito", False)),
            devtools=int(values.get("devtools") or 0),
            zoom_factor=float(values.get("zoom_factor") or 0),
            background_color=utf8(values.get("background_color")),
            profile_name=utf8(profile),
            cors_whitelist=utf8(self.dev_origin))

    def detach_menu(self, identity):
        try:
            window = self.window_objects.get(identity)
            if window is None:
                return
            window.wait_ready()
            with self.lock:
                if self.windows.get(identity, {}).get("menuBarVisible"):
                    return
                ok = Menu.set_window_menu(identity, [])
            print(f"MENU_DETACHED {identity} ok={ok}", flush=True)
        except Exception as error:
            print(f"MENU_DETACH_FAILED {identity} {error!r}", flush=True)

    def subscribe_window(self, identity, kind):
        self.windows[identity] = {"id": identity, "kind": kind,
            "theme": self.theme, "material": "default", "frameless": False,
            "style": "default", "topmost": False, "resizable": True,
            "protected": False, "fullscreen": False,
            "components": {name: True for name in ("back", "refresh", "icon", "minimize", "maximize")}}
        # 只有「菜单栏演示」窗口保留菜单栏；主窗口与其它示例窗口一律移除。
        # 窗口要在注册表里就绪后菜单接口才接受调用，放到线程里等。
        if kind != "menubar":
            threading.Thread(target=self.detach_menu, args=(identity,), daemon=True).start()
        on_window_event(identity, 0, self.on_event)

    def subscribe_view(self, identity, trusted=True):
        if trusted:
            self.trusted.add(identity)
        on_webview_event(identity, 0, self.on_event)

    def resolve_theme_name(self, theme: str) -> str:
        if theme in ("Dark", "Light"):
            return theme
        return "Dark" if windows_system_dark() else "Light"

    def window_background_for_theme(self, theme: str) -> str:
        return LIGHT_WINDOW_BACKGROUND if self.resolve_theme_name(theme) == "Light" else MAIN_WINDOW_BACKGROUND

    def overlay_colors_for_theme(self, theme: str):
        if self.resolve_theme_name(theme) == "Light":
            return b"#1b1b1b", b"#00000008", b"#00000014"
        return b"#f4f6fb", b"#ffffff10", b"#ffffff20"

    def notify_window_theme(self, window_id: int, theme: str):
        payload = json.dumps({"windowId": window_id, "theme": theme}, ensure_ascii=False)
        targets = []
        controller = self.controllers.get(window_id)
        if controller and controller in self.trusted:
            targets.append(controller)
        for pane_id, pane in list(self.panes.items()):
            if pane.get("windowId") == window_id and pane_id in self.trusted:
                targets.append(pane_id)
        for view_id in targets:
            try:
                self.ipc.send_to_view(view_id, "playground.theme", payload)
            except Exception:
                pass

    def apply_window_theme(self, identity: int, value: str, *, follow_main: bool | None = None):
        window = self.window_for(identity)
        window.set_theme(value)
        record = self.windows[identity]
        record["theme"] = value
        if follow_main is not None:
            record["followMainTheme"] = follow_main
        if record.get("material", "default") == "default" and not record.get("transparentView"):
            window.set_background_color(self.window_background_for_theme(value) + "ff")
        if record.get("kind") == "overlay" and self.is_windows and not record.get("customOverlayStyle"):
            fg, _button_bg, hover_bg = self.overlay_colors_for_theme(value)
            window.set_titlebar_overlay(40, fg.decode("utf-8"), hover_bg.decode("utf-8"))
        self.notify_window_theme(identity, value)

    def start(self):
        started = time.perf_counter_ns()
        timings = {}
        phase = started
        def mark(name):
            nonlocal phase
            now = time.perf_counter_ns()
            timings[name] = now - phase
            self.trace("startup." + name, phase)
            phase = now
        self.data.mkdir(parents=True, exist_ok=True)
        self.app.initialize(enable_dev_tools=True, log_file=None,
            data_directory=str(self.data), app_name=APP_TITLE,
            app_signature=APP_SIGNATURE, single_instance=False)
        self.initialized = True
        mark("initCall")
        deadline = time.monotonic() + 30
        while not self.app.is_app_ready():
            if time.monotonic() >= deadline:
                raise RuntimeError("JadeView did not report app-ready")
            time.sleep(.01)
        mark("guiReady")
        self.is_win11 = System.is_windows_11() if self.is_windows else False
        self.keep_active_backdrop = (self.is_win11
            and sys.getwindowsversion().build >= DWMSBT_MIN_BUILD)
        stored = Storage.get("playground.yaml", "appearance.theme", "System")
        self.theme = stored if stored in ("Light", "Dark") else "System"
        self.subscription = on_app_event(0, self.on_event)
        self.ipc = IPCManager()
        self.bind_callbacks()
        self.app.set_permission_handler(self.permission)
        if self.dev_origin:
            self.entry = self.dev_origin
        else:
            self.entry = LocalServer().start("app", str(self.frontend))
        mark("handlersAndResources")
        # The page owns the title and drag region. JadeView supplies the window controls.
        overlay = self.is_windows or platform.system() == "Linux"
        style = "BarOverlay" if overlay else "default"
        windows_version = sys.getwindowsversion() if self.is_win11 else None
        # DWM's system backdrop attribute is available starting with Windows 11 22H2.
        mica = (windows_version is not None and windows_version.build >= DWMSBT_MIN_BUILD
                and windows_version.product_type == VER_NT_WORKSTATION)
        background = "#00000000" if mica else self.window_background_for_theme(self.theme)
        url = self.entry + "/index.html?theme=" + self.theme.lower()
        if mica:
            url += "&surface=material"
        # 先建空窗口，再用 add_webview 带完整 WebViewSettings 挂载默认视图；
        # jadeui 的 Window 创建入口不透传 devtools/profile/视图底色。
        window = Window(title=APP_TITLE, width=1380, height=880,
            min_width=1000, min_height=640, frame_style=frame_style_for(style, False),
            theme=self.theme, transparent=mica, background_color=background,
            backdrop="mica" if mica else None, with_webview=False)
        # jadeui 的 Window 在 show() 时才真正建窗并分配 ID。
        window.show()
        self.main_window = window.id
        self.main_window_object = window
        self.window_objects[window.id] = window
        self.open_started[window.id] = started
        self.subscribe_window(window.id, "main")
        main = self.windows[window.id]
        main["style"] = style
        main["material"] = "mica" if mica else "default"
        if overlay:
            main["components"].update(back=False, refresh=False)
            window.set_titlebar_components(False, False, True, True, True)
        view = window.add_webview(url,
            settings=self.settings({"background_color": background}))
        window.set_default_webview(view)
        # 运行库用 0 表示 set_default_webview 成功，这里按实际默认视图复核。
        if window.default_webview is None:
            raise RuntimeError("Failed to set the default WebView")
        self.controller = view.id
        self.subscribe_view(self.controller)
        self.controllers[window.id] = self.controller
        if self.is_windows:
            # Keep this in sync with --pg-titlebar-height in window-chrome.css.
            window.set_titlebar_overlay(MAIN_TITLEBAR_HEIGHT)
        mark("windowSubmitted")
        window.wait_ready()
        mark("windowReady")
        view.wait_ready()
        mark("webviewReady")
        print("PLAYGROUND_READY " + json.dumps({"windowId": self.main_window,
            "webviewId": self.controller, "version": System.jadeview_version() or "",
            "pointerBits": calcsize("P") * 8,
            "startupNs": time.perf_counter_ns() - started, "timingsNs": timings}, ensure_ascii=False), flush=True)
        target = self.example or os.environ.get("PLAYGROUND_OPEN")
        if target:
            def open_example():
                try:
                    time.sleep(0.8)
                    self.commands.submit(self.spawn, {"kind": target}).result()
                    print("EXAMPLE_OPENED " + target, flush=True)
                except Exception as error:
                    print("EXAMPLE_OPEN_FAILED " + repr(error), flush=True)
            threading.Thread(target=open_example, daemon=True).start()

    def authorize(self, source, action):
        if source not in self.trusted:
            raise PermissionError("This WebView does not have access to playground controls")
        # Navigating a trusted local view to a remote site must remove host authority.
        url = WebView(source).get_url() or ""
        parsed = urlsplit(url)
        origin = (parsed.scheme, parsed.netloc.lower())
        entry = urlsplit(self.entry)
        if self.dev_origin:
            local = origin == (entry.scheme, entry.netloc) and parsed.path in ("/index.html", "/pane.html")
        else:
            authority = entry.netloc.lower()
            local = origin in (("jade", authority), ("https", "jade." + authority))
        if not local:
            raise PermissionError("Only the local demonstration pages can call host controls")
        if source not in self.controllers.values() and action not in (
            "hello", "echo", "message", "child.action", "media.report"):
            raise PermissionError("Use the main window for this operation")

    def owned_window(self, identity):
        own = getattr(self.context, "window_id", self.main_window)
        identity = int(identity or own)
        if identity not in self.windows:
            raise ValueError("Unknown playground Window ID")
        if getattr(self.context, "source_id", self.controller) != self.controller and identity != own:
            raise PermissionError("This example controls only its own window")
        return identity

    def owned_view(self, identity):
        identity = int(identity)
        if identity in self.controllers.values():
            raise ValueError("The controller WebView is reserved")
        if identity not in self.panes and identity not in self.trusted:
            raise ValueError("Unknown playground WebView ID")
        if WebView(identity).parent_window_id != self.owned_window(None):
            raise PermissionError("This WebView belongs to a different example window")
        return identity

    def state(self, identity, kind):
        state = (self.window_for(identity).state() if kind == "window"
            else WebView(identity).state())
        return {"kind": state.kind, "state": state.state,
            "parent_window_id": state.parent_window_id,
            "default_webview_id": state.default_webview_id, "error_code": state.error_code}

    def snapshot(self):
        current = getattr(self.context, "window_id", self.main_window)
        inspect_all = current == self.main_window or self.windows.get(current, {}).get("kind") == "events"
        windows = []
        for identity, record in list(self.windows.items()):
            if not inspect_all and identity != current:
                continue
            window = self.window_objects.get(identity)
            if window is None or window.id is None:
                continue
            state = self.state(identity, "window")
            if state["state"] == 7:
                continue
            children = [view.id for view in window.webviews]
            windows.append({**record, "state": state["state"], "webviewIds": children})
        panes = []
        for identity, pane in list(self.panes.items()):
            if not inspect_all and pane["windowId"] != current:
                continue
            state = self.state(identity, "webview")
            if state["state"] == 7:
                continue
            panes.append({**pane, "id": identity, "state": state["state"],
                "parentId": state["parent_window_id"]})
        return {"windows": windows, "panes": panes,
            "controllerId": self.controllers.get(current, 0),
            "windowId": current, "appWindowId": self.main_window, "theme": self.theme}

    def create_pane(self, payload):
        window_id = self.owned_window(None)
        if len([pane for pane in self.panes.values() if pane["windowId"] == window_id]) >= 6:
            raise ValueError("This example supports up to six layout WebViews")
        parent_theme = self.windows.get(window_id, {}).get("theme", self.theme)
        settings_payload = {"background_color": self.window_background_for_theme(parent_theme), **(payload.get("settings") or {})}
        settings = self.settings(settings_payload, dedicated=bool(payload.get("isolatedProfile")))
        url = self.entry + "/pane.html?pane=" + str(self.next_profile) + "&theme=" + parent_theme.lower()
        # jadeui 只有 add_webview 一步创建；原来的「先建视图再挂载」两步流程等价于这里的调用。
        view = self.window_for(window_id).add_webview(url,
            bounds={"x": "0", "y": "0", "width": "1px", "height": "1px"}, settings=settings)
        identity = view.id
        self.subscribe_view(identity)
        self.panes[identity] = {"label": "WebView " + str(identity), "windowId": window_id, "visible": True,
            "profile": settings.profile_name.decode("utf-8") if settings.profile_name else "Default",
            "bounds": ["0", "0", "1px", "1px"]}
        try:
            view.wait_ready()
        except Exception:
            self.panes.pop(identity, None)
            self.trusted.discard(identity)
            raise
        return self.snapshot()

    def layout(self, payload):
        own = self.owned_window(None)
        panes = [identity for identity, pane in self.panes.items() if pane["windowId"] == own]
        if not panes:
            return []
        cells = layout_bounds(payload["mode"], len(panes), payload["rect"], payload.get("ratio", .5))
        for identity, cell in zip(panes, cells):
            WebView(identity).set_bounds(cell).wait()
            self.panes[identity]["bounds"] = cell
        return cells

    def validate_material(self, value):
        if not isinstance(value, str) or value not in MATERIALS:
            raise ValueError("未知的背景材料")
        if value in ("jademica", "jademica_keepActive"):
            if not self.is_windows or sys.getwindowsversion().build < 17134:
                raise ValueError("jademica 需要 Windows 10 1803 或更新版本")
        elif value != "default" and not self.keep_active_backdrop:
            raise ValueError("此背景材料需要 Windows 11 22H2 或更新版本")
        return value

    def validate_titlebar_style(self, style):
        if not self.is_windows:
            raise ValueError("标题栏样式设置仅支持 Windows")
        if not isinstance(style, dict):
            raise ValueError("标题栏样式配置无效")
        height = style.get("height")
        if type(height) is not int or (height != 0 and not 20 <= height <= 100):
            raise ValueError("标题栏高度须为 20–100 的整数，或 0（恢复默认）")
        requested = style.get("colors")
        if not isinstance(requested, dict):
            raise ValueError("标题栏颜色配置无效")
        # 空字符串恢复主题默认色，非空颜色可以带 Alpha 通道。
        colors = {key: requested.get(key, "") for key in (
            "background_color", "foreground_color", "button_background_color",
            "button_hover_background_color", "button_hover_foreground_color")}
        if any(not isinstance(color, str) or color and not re.fullmatch(
                r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", color) for color in colors.values()):
            raise ValueError("标题栏颜色须为 #RRGGBB 或 #RRGGBBAA")
        return height, colors

    def apply_titlebar_style(self, identity, height, colors):
        # jadeui 的公共入口只透传高度、前景色与悬浮背景色；
        # 标题栏底色、按钮底色、按钮悬浮前景色没有对应参数。
        self.window_for(identity).set_titlebar_overlay(height,
            colors["foreground_color"], colors["button_hover_background_color"])
        self.windows[identity].update(titlebarHeight=height, titlebarColors=colors)

    def spawn(self, payload):
        started = time.perf_counter_ns()
        kind = payload["kind"]
        titles = {
            "layout": "多 WebView 工作区", "bounds": "坐标表达式", "navscript": "导航与脚本",
            "dwm": "标题栏组件", "overlay": "覆盖层标题栏", "hidden": "无标题栏窗口",
            "frameless": "无边框窗口",
            "theme": "主题与背景材料", "flags": "窗口标志与尺寸", "empty": "独立 Window",
            "resources": "资源注册与预览", "ipc": "IPC 请求与响应", "messages": "视图间消息",
            "events": "事件查看器", "dialogs": "原生对话框", "tray": "通知与托盘",
            "clipboard": "剪贴板", "storage": "YAML 持久化", "runtime": "运行环境",
            "permissions": "权限决策", "profiles": "独立 Profile",
            "menubar": "原生菜单栏",
            "splash": "窗口启动画面", "contextmenu": "网页右键菜单", "webpopup": "网页弹窗",
            "corners": "窗口圆角",
        }
        if kind not in titles:
            raise ValueError("Unknown window type")
        if kind == "splash" and not self.is_windows:
            raise ValueError("窗口启动画面需要 Windows")
        if kind == "webpopup" and not self.is_windows:
            raise ValueError("自绘网页弹窗需要 Windows")
        if kind == "corners" and not self.is_windows:
            raise ValueError("窗口圆角示例目前需要 Windows")
        frameless = bool(payload.get("frameless", kind == "frameless"))

        # 前端二级页面传来的启动参数。缺省时与原行为一致（尺寸、样式、材料都不变），
        # 但每一格都校验：越界或类型不对就报错，不猜也不静默夹取。
        launch = payload.get("launch") or {}
        if not isinstance(launch, dict):
            raise ValueError("Launch options must be an object")
        titlebar_style = None
        if self.is_windows and kind == "dwm" and launch.get("titlebarStyle") is not None:
            height_dip, colors = self.validate_titlebar_style(launch["titlebarStyle"])
            if height_dip or any(colors.values()):
                titlebar_style = (height_dip, colors)

        def integer(name, fallback, low, high):
            value = launch.get(name, fallback)
            if value is None:
                return fallback
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("Window " + name + " must be a number")
            value = int(value)
            if not low <= value <= high:
                raise ValueError("Window " + name + " is out of range")
            return value

        def position(name):
            value = launch.get(name)
            if value is None:
                return -1
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("Window position must be a number")
            value = int(value)
            if not -20000 <= value <= 20000:
                raise ValueError("Window position is out of range")
            return value

        def flag(name, fallback):
            value = launch.get(name, fallback)
            if not isinstance(value, bool):
                raise ValueError("Window " + name + " must be a boolean")
            return value

        frameless = flag("frameless", frameless)

        width = integer("width", 1280 if kind == "layout" else 1060, 480, 3840)
        height = integer("height", 820, 360, 2160)
        x, y = position("x"), position("y")
        style = launch.get("style", "default")
        if style not in ("default", "BarOverlay", "BarOverlay_Rounded", "hidden"):
            raise ValueError("Unknown title bar style")
        # 覆盖层示例的标题栏就是它要演示的东西，允许前端改会让页面与窗口对不上。
        style = {"dwm": "default", "overlay": "BarOverlay",
                 "hidden": "hidden", "frameless": "hidden"}.get(kind, style)
        if kind == "corners" and frameless:
            style = "hidden"
        title = launch.get("title", "")
        if not isinstance(title, str):
            raise ValueError("Window title must be a string")
        title = title.strip()[:120] or "NEXT · " + titles[kind]
        supports_launch_theme = kind in ("theme", "overlay", "splash", "corners")
        requested_theme = launch.get("theme") if supports_launch_theme else None
        explicit_theme = requested_theme is not None
        theme = requested_theme or self.theme
        if theme not in ("System", "Dark", "Light"):
            raise ValueError("Unknown theme")
        follow_main_theme = (not supports_launch_theme) or (not explicit_theme) or theme == self.theme
        resizable = flag("resizable", True)
        topmost = flag("topmost", False)
        maximized = flag("maximized", False)
        protected = flag("contentProtection", False)
        splash = None
        if kind == "splash":
            show_logo = flag("splashLogo", True)
            encoded_logo = launch.get("splashLogoData")
            logo_data = decode_splash_logo(encoded_logo) if show_logo and encoded_logo is not None else None
            light = self.resolve_theme_name(theme) == "Light"
            splash = JadeSplashOptions(
                logo_path=utf8(LOGO) if show_logo and logo_data is None else None,
                logo_data=logo_data,
                background_color=splash_color(
                    launch.get("splashBackground"), 0xFFF5F7F6 if light else 0xFF172622),
                accent_color=splash_color(
                    launch.get("splashForeground"), 0xFF237B61 if light else 0xFF66D6AE),
                minimum_ms=integer("splashDuration", 1400, 0, 5000),
            )
        corner_presets = ("default", "small", "medium", "large", "extraLarge")
        corner = launch.get("cornerRadius", "default") if kind == "corners" else "default"
        if corner not in corner_presets:
            raise ValueError("无效的窗口圆角挡位")

        material = self.validate_material(launch.get(
            "material", "mica" if kind == "overlay" and self.keep_active_backdrop else "default"))
        # 背景材料示例在运行时才切换 Mica / Acrylic，set_window_backdrop 只改 DWM 属性，
        # 不会回填窗口底色。窗口与 WebView 必须从创建起就是透明底，否则会盖住材质。
        transparent_view = kind == "theme" or material != "default"
        window_background = "#00000000" if transparent_view else self.window_background_for_theme(theme)
        # jadeui 的 Window 创建入口不透传 background_material / titlebar_* 开关，
        # 材质在创建后立即用 set_backdrop 应用，导航按钮开关用 set_titlebar_components。
        window = Window(title=title, width=width, height=height, x=x, y=y,
            # 最小尺寸不能大过自己：否则选了 600 宽也会被系统顶回去。
            min_width=min(1000 if kind == "layout" else 800, width),
            min_height=min(600, height),
            resizable=resizable, maximized=maximized,
            always_on_top=topmost,
            hide_window=titlebar_style is not None,
            frame_style=frame_style_for(style, frameless),
            transparent=transparent_view,
            background_color=window_background,
            backdrop=material if material != "default" else None,
            theme=theme,
            content_protection=protected,
            auto_save_state=flag("autoSaveState", False),
            splash=splash,
            corner_radius=corner_presets.index(corner),
            maximizable=not protected, minimizable=not protected,
            with_webview=False)
        window.show()
        identity = window.id
        self.window_objects[identity] = window
        view_id = 0
        if kind != "empty":
            settings = self.settings({"background_color": window_background},
                dedicated=kind in ("theme", "resources", "permissions", "profiles") or not follow_main_theme)
            # 带材质的窗口从创建起就是透明的，页面这一帧就要知道别铺不透明底色。
            url = self.entry + "/index.html?example=" + kind + "&theme=" + theme.lower()
            if transparent_view:
                url += "&surface=material"
            view = window.add_webview(url, settings=settings)
            window.set_default_webview(view)
            view_id = view.id
        self.subscribe_window(identity, kind)
        self.open_started[identity] = started
        self.windows[identity].update({"material": material, "frameless": frameless,
            "style": style, "theme": theme, "title": title,
            **({"cornerRadius": "default" if frameless else corner} if kind == "corners" else {}),
            "width": width, "height": height, "x": x, "y": y,
            "topmost": topmost, "resizable": resizable,
            "protected": protected, "maximized": maximized,
            "transparentView": transparent_view,
            "followMainTheme": follow_main_theme,
            "customOverlayStyle": False,
            "splashDuration": splash.minimum_ms if splash is not None else None})
        if view_id:
            self.subscribe_view(view_id)
            self.controllers[identity] = view_id
        if titlebar_style is not None:
            # 建窗、调整样式、显示依次提交，避免出现默认配色的一帧。
            self.apply_titlebar_style(identity, *titlebar_style)
            window.focus()
        elif kind == "overlay" and self.is_windows:
            fg, _button_bg, hover_bg = self.overlay_colors_for_theme(theme)
            window.set_titlebar_overlay(40, fg.decode("utf-8"), hover_bg.decode("utf-8"))
        if kind == "corners" and not frameless and launch.get("borderColor") is not None:
            window.wait_ready()
            self.set_border_color(identity, launch["borderColor"])
        self.trace("window-submitted", started, windowId=identity, kind=kind)
        return self.snapshot()

    def set_border_color(self, identity, color):
        if color is not None and (not isinstance(color, str) or
                (color != "" and not re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", color))):
            raise ValueError("Invalid border color")
        self.window_for(identity).set_border_color(color or "")
        self.windows[identity]["borderColor"] = color or None

    def dispatch(self, source, payload):
        action = payload.get("action", "hello")
        self.authorize(source, action)
        self.context.source_id = source
        self.context.window_id = WebView(source).parent_window_id
        if action == "hello":
            return {"sourceId": source, "windowId": self.context.window_id,
                "version": System.jadeview_version() or "", "engine": System.webview_version() or "",
                "platform": platform.system(), "win11": self.is_win11,
                "keepActiveBackdrop": self.keep_active_backdrop,
                "windowBorderColor": self.is_windows,
                "pointerBits": calcsize("P") * 8, "snapshot": self.snapshot(),
                "host": {
                    "language": "python",
                    "name": f"Python {platform.python_version()}",
                    "version": "0.2.0",
                    "launchCommand": "npm ci\npython hosts/python/run.py --dev",
                    "repository": "https://github.com/tuyangJs/jadeview-playground",
                }}
        if action == "frontend.ready":
            identity = self.context.window_id
            started = self.open_started.pop(identity, None)
            if started is not None:
                self.trace("frontend-ready", started, windowId=identity,
                    frontendNs=payload.get("elapsedNs"))
            return True
        if action == "frontend.background":
            if source != self.controller:
                raise PermissionError("只有主窗口可以同步页面底色")
            color = payload.get("color")
            if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                raise ValueError("无效的页面底色")
            if self.windows[self.main_window]["material"] != "default":
                return True
            # JadeView updates the window and its child WebView backgrounds together.
            self.window_for(self.main_window).set_background_color(color + "ff")
            return True
        if action == "example.open":
            return self.spawn({"kind": payload["example"], "launch": payload.get("options") or {}})
        if action == "snapshot":
            return self.snapshot()
        if action == "events":
            with self.lock:
                return [item for item in self.events if item["index"] > int(payload.get("after", 0))]
        if action == "pane.add":
            return self.create_pane(payload)
        if action == "layout":
            return self.layout(payload)
        if action == "layout.custom":
            identity = self.owned_view(payload["id"])
            values = payload["bounds"]
            if not isinstance(values, list) or len(values) != 4 or any(
                not isinstance(value, str) or len(value) > 160 for value in values):
                raise ValueError("Use four bounds expressions")
            WebView(identity).set_bounds(values).wait()
            self.panes[identity]["bounds"] = values
            return self.snapshot()
        if action == "panes.visible":
            own = self.owned_window(None)
            for identity, pane in self.panes.items():
                if pane["windowId"] == own:
                    WebView(identity).set_visible(bool(payload["visible"] and pane["visible"]))
            return True
        if action == "pane.action":
            identity = self.owned_view(payload["id"])
            view = WebView(identity)
            operation = payload["operation"]
            if operation == "destroy":
                view.destroy().wait()
                self.panes.pop(identity, None)
                self.trusted.discard(identity)
            elif operation == "visible":
                visible = not self.panes[identity]["visible"]
                view.set_visible(visible)
                self.panes[identity]["visible"] = visible
            elif operation == "focus":
                view.focus()
            elif operation == "recreate":
                view.recreate(self.entry + "/pane.html?recreated=1", self.settings()).wait()
            elif operation == "devtools":
                view.open_devtools()
            elif operation in ("reload", "back", "forward"):
                {"reload": view.reload, "back": view.go_back,
                 "forward": view.go_forward}[operation]()
            elif operation == "navigate":
                target = str(payload["url"])
                if urlsplit(target).scheme.lower() not in ("https", "http", "jade"):
                    raise ValueError("Use an HTTPS, HTTP or jade URL")
                view.navigate(target).wait()
            elif operation == "zoom":
                zoom = float(payload["zoom"])
                if not .25 <= zoom <= 5:
                    raise ValueError("Zoom must be between 0.25 and 5")
                view.set_zoom(zoom)
            elif operation == "script":
                return view.evaluate(str(payload["script"])).wait()
            else:
                raise ValueError("Unknown WebView operation")
            return self.snapshot()
        if action == "window.attach":
            identity = self.owned_window(payload["id"])
            window = self.window_for(identity)
            if window.default_webview:
                raise ValueError("This window already has a WebView")
            parent_theme = self.windows.get(identity, {}).get("theme", self.theme)
            settings = self.settings({"background_color": self.window_background_for_theme(parent_theme)})
            view = window.add_webview(self.entry + "/pane.html?window=attached&theme=" + parent_theme.lower(),
                settings=settings)
            self.subscribe_view(view.id)
            window.set_default_webview(view)
            if window.default_webview is None:
                view.destroy().wait()
                raise RuntimeError("Failed to set the default WebView")
            return self.snapshot()
        if action == "window.components":
            flags = [payload[name] for name in ("back", "refresh", "icon", "minimize", "maximize")]
            if any(type(flag) is not bool for flag in flags):
                raise ValueError("Component flags must be booleans")
            identity = self.owned_window(payload.get("id"))
            self.window_for(identity).set_titlebar_components(*flags)
            self.windows[identity]["components"] = dict(zip(
                ("back", "refresh", "icon", "minimize", "maximize"), flags))
            return True
        if action == "window.style":
            identity = self.owned_window(payload.get("id"))
            window = self.window_for(identity)
            operation = payload["operation"]
            if operation == "theme":
                value = payload["value"]
                if value not in ("System", "Dark", "Light"):
                    raise ValueError("Unknown theme")
                if identity == self.main_window:
                    window.set_theme(value)
                    self.windows[identity]["theme"] = value
                    self.theme = value
                    self.notify_window_theme(identity, value)
                    for wid, record in list(self.windows.items()):
                        if wid != self.main_window and record.get("followMainTheme", True):
                            self.apply_window_theme(wid, value)
                    if not Storage.set("playground.yaml", "appearance.theme", json.dumps(value)):
                        raise RuntimeError("窗口主题已切换，保存失败")
                else:
                    self.apply_window_theme(identity, value, follow_main=False)
            elif operation == "material":
                value = self.validate_material(payload["value"])
                window.set_backdrop(value)
                self.windows[identity]["material"] = value
            elif operation == "border-color":
                self.set_border_color(identity, payload.get("value"))
            elif operation == "menubar":
                record = self.windows[identity]
                if record["kind"] != "theme":
                    raise PermissionError("请在主题与背景材料示例中切换菜单栏")
                enabled = payload["value"]
                if type(enabled) is not bool:
                    raise ValueError("菜单栏开关必须是布尔值")
                with self.lock:
                    if enabled:
                        self.set_example_menu(identity, record.get("menuChecked", True))
                    else:
                        Menu.set_window_menu(identity, [])
                        record["customMenubar"] = False
                    record["menuBarVisible"] = enabled
            elif operation == "titlebar-style":
                self.apply_titlebar_style(identity, *self.validate_titlebar_style(payload))
            elif operation == "overlay":
                # jadeui 只接受 height / foreground / hover-background；
                # button_bg 与 button_hover_foreground 没有对应参数。
                window.set_titlebar_overlay(int(payload["height"]), payload["color"],
                    payload["hover"])
                self.windows[identity]["customOverlayStyle"] = True
            elif operation == "frame":
                window.set_frame_style(payload["style"])
                self.windows[identity]["style"] = payload["style"]
            elif operation == "size":
                width, height = int(payload["width"]), int(payload["height"])
                if not 320 <= width <= 7680 or not 240 <= height <= 4320:
                    raise ValueError("Window size is out of range")
                window.set_size(width, height)
            elif operation in ("topmost", "resizable", "protected", "fullscreen"):
                {"topmost": window.set_always_on_top, "resizable": window.set_resizable,
                 "protected": window.set_content_protection,
                 "fullscreen": window.set_fullscreen}[operation](bool(payload["value"]))
                self.windows[identity][operation] = bool(payload["value"])
            else:
                raise ValueError("Unknown window operation")
            return True
        if action in ("window.close", "child.action"):
            identity = WebView(source).parent_window_id if action == "child.action" else self.owned_window(payload["id"])
            operation = payload.get("operation", "close")
            if action == "child.action" and operation == "back":
                return WebView(source).go_back()
            names = {"close": "close", "minimize": "minimize", "maximize": "maximize"}
            if operation not in names or (action == "child.action" and identity == self.main_window):
                raise ValueError("Invalid child window operation")
            getattr(self.window_for(identity), names[operation])()
            return 1
        if action == "window.focus":
            identity = self.owned_window(payload["id"])
            window = self.window_for(identity)
            window.set_visible(True)
            window.focus()
            return 1
        if action == "echo":
            value = payload.get("value", "")
            if len(json.dumps(value).encode("utf-8")) > 8 * 1024 * 1024:
                raise ValueError("The example limits a message to 8 MiB")
            return {"value": value, "utf8Bytes": len(json.dumps(value, ensure_ascii=False).encode("utf-8")),
                "webviewId": source, "receivedNs": str(time.perf_counter_ns())}
        if action == "message":
            message = json.dumps({"from": source, "text": str(payload.get("text", ""))[:4096]}, ensure_ascii=False)
            targets = [int(payload["target"])] if payload.get("target") else list(self.trusted)
            for identity in targets:
                if identity not in self.trusted:
                    raise ValueError("Unknown message target")
                self.ipc.send_to_view(identity, "playground.message", message)
            return {"targets": targets}
        if action == "resource.open":
            path = Path(payload["path"]).expanduser().resolve(strict=True)
            if not path.is_file():
                raise ValueError("Choose a file")
            # 3.x 的 register_resource 第二个参数是 WebView ID；永不过期沿用 0xffffffff 语义。
            url = System.register_resource(str(path), window_id=source, ttl_seconds=-1)
            if not url:
                raise RuntimeError("resource registration rejected")
            if self.dev_origin and self.is_windows and url.startswith("/"):
                # WebView2 将 JADE://<签名>.v 映射到此 HTTPS origin。Vite 只负责页面。
                url = f"https://jade.{APP_SIGNATURE}.v{url}"
            self.resources[url] = source
            return {"url": url, "name": path.name, "bytes": path.stat().st_size,
                "delivery": System.get_resource_delivery_info(url, source),
                "capabilities": System.get_resource_capabilities(source)}
        if action == "resource.close":
            url = payload["url"]
            if self.resources.get(url) != source:
                raise PermissionError("This resource belongs to another example")
            if not System.unregister_resource(url):
                raise RuntimeError("resource unregister rejected")
            del self.resources[url]
            return True
        if action == "media.report":
            self.record({"name": "media", "webviewId": source, "data": payload.get("value")})
            return True
        if action == "permission":
            value = int(payload["value"])
            if value not in (-1, 0, 1):
                raise ValueError("Invalid permission policy")
            self.permission_policies[source] = value
            return True
        if action == "menu.selection":
            with self.lock:
                return self.menu_selections.get(self.context.window_id)
        if action == "menu.install":
            identity = self.owned_window(None)
            if self.windows[identity]["kind"] != "menubar":
                raise PermissionError("请在菜单栏示例中调用")
            with self.lock:
                self.set_example_menu(identity, self.windows[identity].get("menuChecked", True))
            return True
        if action == "menu.popup":
            x, y = payload.get("x"), payload.get("y")
            position = (int(x), int(y)) if isinstance(x, int) and isinstance(y, int) else None
            return self.show_custom_popup(str(payload.get("variant", "basic")), position)
        if action == "context.configure":
            identity = self.owned_window(None)
            if self.windows[identity]["kind"] != "contextmenu":
                raise PermissionError("请在右键菜单示例中调用")
            self.configure_context_menu(source, payload)
            self.windows[identity]["customContextMenu"] = payload["mode"] != "default"
            return True
        if action == "clipboard.read":
            text = Clipboard.read_text()
            if text is None:
                raise RuntimeError("clipboard_read_text failed")
            return text
        if action == "clipboard.write":
            if not Clipboard.write_text(str(payload["text"])):
                raise RuntimeError("clipboard_write_text failed")
            return 1
        if action == "notification":
            if not Notification.show(APP_TITLE,
                    str(payload.get("text", "来自 Python 宿主的系统通知"))):
                raise RuntimeError("show_notification rejected")
            return 1
        if action == "tray":
            if payload["enabled"] and not (self.tray and self.tray.id):
                self.tray = Tray()
                self.tray.set_tooltip(APP_TITLE)
            elif not payload["enabled"] and self.tray:
                self.tray.destroy()
                self.tray = None
            return bool(self.tray and self.tray.id)
        if action == "system":
            return {"displays": System.displays(), "locale": System.locale() or "",
                "paths": {name: System.get_path(name) or "" for name in ("app", "userData", "temp")},
                "mount": Japk.mount_capabilities()}
        if action == "external.open":
            url = str(payload.get("url", "")).strip()
            parsed = urlsplit(url)
            if parsed.scheme.lower() not in ("https", "http") or not parsed.netloc:
                raise ValueError("Only HTTP/HTTPS URLs can be opened externally")
            return bool(webbrowser.open(url))
        if action == "nav.state":
            view = WebView(source)
            return {
                "canGoBack": view.can_go_back(),
                "canGoForward": view.can_go_forward(),
            }
        if action == "nav.go":
            direction = payload.get("direction")
            if direction == "back":
                return bool(WebView(source).go_back())
            if direction == "forward":
                return bool(WebView(source).go_forward())
            raise ValueError("Unknown navigation direction")
        if action == "storage.save":
            # 与旧的 yaml_set 调用保持一致：先序列化成 JSON 文本再交给运行库解析。
            if not Storage.set("playground.yaml", "example.value",
                    json.dumps(payload["value"], ensure_ascii=False)):
                raise RuntimeError("YAML write failed")
            return True
        if action == "storage.read":
            return Storage.get("playground.yaml", "example.value")
        raise ValueError("Unknown action: " + str(action))

    def bind_quick_reopen(self, reopen):
        # jadeui 的 window-closing 回调返回 True/1 即阻止关闭；
        # 但 3.x 的事件参数不再包含 {"source": "system"}，无法区分系统关机。
        @self.window_for(self.main_window).on_closing
        def on_close():
            if self.stopped.is_set():
                return None
            try:
                if len(self.windows) != 1:
                    return None
                if not reopen.park():
                    return None
                self.main_window_object.set_visible(False)
                self.stopped.set()
                return True
            except Exception:
                reopen.close()
                return None

    def close(self):
        # Finish accepted jobs before asking the runtime to drain callbacks.
        self.commands.shutdown(wait=True, cancel_futures=True)
        for url in list(self.resources):
            try:
                System.unregister_resource(url)
            except Exception as error:
                print("Resource cleanup:", error, flush=True)
        if self.initialized:
            try:
                self.app.quit()
            except Exception as error:
                print("Application cleanup:", error, flush=True)

def fail_startup(parser: argparse.ArgumentParser, message: str):
    if os.name == "nt" and sys.stderr is None:
        try:
            C.windll.user32.MessageBoxW(None, message, APP_TITLE, 0x10)
        except Exception:
            pass
        raise SystemExit(2)
    parser.error(message)


def main():
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument("--dll", type=Path, help="JadeView.dll or libJadeView.so")
    frontend = parser.add_mutually_exclusive_group()
    frontend.add_argument("--frontend", type=Path, default=resolve_default_frontend(ROOT))
    frontend.add_argument("--dev", nargs="?", const="", metavar="URL",
        help="启动 Vite 并加载其地址，也可连接已运行的本机 Vite 地址")
    parser.add_argument("--data", type=Path)
    parser.add_argument("--quick-reopen", action="store_true",
        help="Windows: keep the main window hidden for up to five seconds for a quick reopen")
    parser.add_argument("--example", help="启动后打开指定示例，例如 splash、contextmenu 或 menubar")
    args = parser.parse_args()
    library = args.dll or Path(os.environ.get("JADEVIEW_LIBRARY",
        str(ROOT / "runtime" / ("JadeView.dll" if os.name == "nt" else "libJadeView.so"))))
    if not library.is_file():
        fail_startup(parser, f"未找到运行库: {library}\n请将 JadeView.dll 放入 runtime/ 或通过 --dll 指定路径。")
    if args.dev is None and not ((args.frontend / "index.html").is_file() or
            (args.frontend.is_file() and args.frontend.suffix.lower() in (".asar", ".japk"))):
        fail_startup(parser, f"未找到前端产物: {args.frontend}\n请先执行 npm run build 生成 web/dist，或使用 --dev。")
    data = args.data or ROOT / (".data" if args.dev is None else ".data/dev")
    reopen = None
    if args.quick_reopen:
        if os.name != "nt" or args.example:
            parser.error("--quick-reopen only supports the Windows main window")
        from .quick_reopen import QuickReopen, reopen_key
        reopen = QuickReopen(reopen_key(data, library, args.frontend, args.dev))
        if reopen.activate_existing():
            print("PLAYGROUND_REOPENED", flush=True)
            return 0
    server = nullcontext((None, None)) if args.dev is None else vite_frontend(ROOT, args.dev)
    try:
        with server as (origin, process):
            app = Playground(library.resolve(), args.frontend.resolve(), data.resolve(), args.example,
                dev_origin=origin)
            try:
                app.start()
                if reopen:
                    app.bind_quick_reopen(reopen)
                while True:
                    if app.stopped.wait(.5):
                        if reopen is None or not reopen.wait():
                            break
                        app.stopped.clear()
                        if app.main_window_object is not None:
                            app.main_window_object.set_visible(True)
                            app.main_window_object.focus()
                        reopen.confirm()
                        reopen.close()
                    if process is not None and process.poll() is not None:
                        raise RuntimeError(f"Vite 已退出，退出码 {process.returncode}")
            finally:
                if reopen:
                    reopen.close()
                app.close()
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, ValueError, JadeUIError) as error:
        if getattr(error, "winerror", None) == 193:
            bits = calcsize("P") * 8
            fail_startup(parser, f"当前可执行程序是 {bits} 位，请使用与当前 JadeView.dll 相同位数的编译产物。")
        fail_startup(parser, str(error))
    return 0
