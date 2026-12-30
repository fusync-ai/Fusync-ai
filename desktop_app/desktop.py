"""Fusync AI desktop shell (PyWebView + system tray + Alt+Space hotkey).

Starts both local services:
  - Fusync ID Gateway on 127.0.0.1:5138
  - Fusync AI Desktop API on 127.0.0.1:5137
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from dotenv import load_dotenv  # noqa: E402
load_dotenv(BASE_DIR / ".env")

HOST = "127.0.0.1"
DESKTOP_PORT = int(os.getenv("FUSYNC_PORT", "5137"))
GATEWAY_PORT = int(os.getenv("FUSYNC_GATEWAY_PORT", "5138"))
URL = f"http://{HOST}:{DESKTOP_PORT}"


def _excepthook(exc_type, exc_value, exc_tb):
    import traceback
    try:
        log_dir = BASE_DIR / "data"
        log_dir.mkdir(parents=True, exist_ok=True)
        with open(log_dir / "fusync_error.log", "w", encoding="utf-8") as f:
            traceback.print_exception(exc_type, exc_value, exc_tb, file=f)
    except Exception:
        pass


sys.excepthook = _excepthook


def _port_open(port, host=HOST):
    s = socket.socket()
    s.settimeout(0.25)
    try:
        s.connect((host, port))
        s.close()
        return True
    except Exception:
        return False


def _start_service(name, port, factory):
    if _port_open(port):
        return
    def _run():
        try:
            factory().run(host=HOST, port=port, debug=False, threaded=True, use_reloader=False)
        except Exception:
            _excepthook(*sys.exc_info())
    threading.Thread(target=_run, name=name, daemon=True).start()
    for _ in range(100):
        if _port_open(port):
            return
        time.sleep(0.1)


def start_services():
    from backend.app import app as desktop_app_flask
    from gateway_server.app import app as gateway_flask
    _start_service("fusync-gateway", GATEWAY_PORT, lambda: gateway_flask)
    _start_service("fusync-desktop", DESKTOP_PORT, lambda: desktop_app_flask)


class FusyncDesktop:
    def __init__(self):
        self.window = None
        self.tray_icon = None
        self.is_full = False
        self.visible = True
        self._hotkey_listener = None

    def _screen_size(self):
        try:
            import ctypes
            u = ctypes.windll.user32
            return u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        except Exception:
            return 1920, 1080

    def create_window(self, dock=True):
        import webview
        sw, sh = self._screen_size()
        if dock:
            width, height = 540, max(720, sh - 80)
            x, y = sw - width - 20, 40
        else:
            width, height = min(1440, sw - 120), min(920, sh - 120)
            x, y = (sw - width) // 2, (sh - height) // 2
        self.window = webview.create_window(
            title="Fusync AI",
            url=URL,
            width=width,
            height=height,
            x=x,
            y=y,
            resizable=True,
            background_color="#0B0D12",
            text_select=True,
            on_top=dock,
        )
        self.is_full = not dock
        return self.window

    def show(self):
        if self.window:
            try:
                self.window.restore()
            except Exception:
                pass
            try:
                self.window.show()
            except Exception:
                pass
            self.visible = True

    def hide(self):
        if self.window:
            try:
                self.window.hide()
            except Exception:
                pass
            self.visible = False

    def toggle(self):
        if not self.window:
            return
        if self.visible:
            self.hide()
        else:
            self.show()
            try:
                self.window.on_top = True
                time.sleep(0.04)
                self.window.on_top = not self.is_full
            except Exception:
                pass

    def switch_full(self):
        if not self.window:
            return
        sw, sh = self._screen_size()
        try:
            if self.is_full:
                width, height = 540, max(720, sh - 80)
                x, y = sw - width - 20, 40
                self.window.resize(width, height)
                self.window.move(x, y)
                self.window.on_top = True
                self.is_full = False
            else:
                width, height = min(1440, sw - 120), min(920, sh - 120)
                x, y = (sw - width) // 2, (sh - height) // 2
                self.window.resize(width, height)
                self.window.move(x, y)
                self.window.on_top = False
                self.is_full = True
            self.show()
        except Exception:
            webbrowser.open(URL)

    def quit(self):
        try:
            if self.tray_icon:
                self.tray_icon.stop()
        except Exception:
            pass
        try:
            import webview
            webview.destroy_window()
        except Exception:
            pass
        os._exit(0)

    def setup_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
        except Exception as e:
            print("Tray unavailable:", e)
            return
        icon_path = BASE_DIR / "assets" / "fusync-ai.ico"
        try:
            img = Image.open(icon_path).convert("RGBA")
        except Exception:
            img = Image.new("RGBA", (64, 64), (20, 19, 18, 255))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle([4, 4, 60, 60], radius=16, fill=(26, 24, 22, 255), outline=(229, 193, 88, 255), width=2)
            d.rectangle([20, 18, 44, 23], fill=(229, 193, 88, 255))
            d.rectangle([20, 18, 25, 48], fill=(229, 193, 88, 255))
            d.rectangle([20, 31, 40, 36], fill=(229, 193, 88, 255))
        menu = pystray.Menu(
            pystray.MenuItem("Show / Hide (Alt+Space)", lambda i, m: self.toggle(), default=True),
            pystray.MenuItem("Full Window Mode", lambda i, m: self.switch_full()),
            pystray.MenuItem("Open in Browser", lambda i, m: webbrowser.open(URL)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Fusync AI", lambda i, m: self.quit()),
        )
        self.tray_icon = pystray.Icon("FusyncAI", img, "Fusync AI", menu)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def setup_hotkey(self):
        try:
            from pynput import keyboard
        except Exception as e:
            print("Hotkey unavailable:", e)
            return
        pressed = set()

        def on_press(key):
            try:
                if key in (keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt):
                    pressed.add("alt")
                if "alt" in pressed and (key == keyboard.Key.space or getattr(key, "vk", None) == 32):
                    self.toggle()
            except Exception:
                pass

        def on_release(key):
            try:
                if key in (keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt):
                    pressed.discard("alt")
            except Exception:
                pass

        self._hotkey_listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        self._hotkey_listener.daemon = True
        self._hotkey_listener.start()


def main():
    start_services()
    try:
        import webview
    except Exception:
        print("pywebview unavailable; opening browser.")
        webbrowser.open(URL)
        while True:
            time.sleep(1)
    shell = FusyncDesktop()
    window = shell.create_window(dock=True)

    def on_start():
        shell.setup_tray()
        shell.setup_hotkey()
        time.sleep(0.2)
        try:
            window.show()
        except Exception:
            pass

    def on_closing():
        if shell.tray_icon:
            shell.hide()
            return False
        return True

    window.events.closing += on_closing
    webview.start(on_start, debug=False)


if __name__ == "__main__":
    main()
