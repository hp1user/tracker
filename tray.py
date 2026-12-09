import sys
import threading
import subprocess
import os
from PIL import Image, ImageDraw
import pystray


def create_tray_icon_image(width=64, height=64):
    """Load the user-provided Assets/icon.png or fall back to programmatic generation."""
    if getattr(sys, 'frozen', False):
        base_dir = sys._MEIPASS
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))

    icon_path = os.path.join(base_dir, "Assets", "icon.png")

    try:
        if os.path.exists(icon_path):
            img = Image.open(icon_path)
            if img.mode != "RGBA":
                img = img.convert("RGBA")
            return img.resize((width, height), Image.Resampling.LANCZOS)
    except Exception as e:
        print(f"[Tray] Error loading user icon.png: {e}")

    render_size = 512
    image = Image.new("RGBA", (render_size, render_size), (0, 0, 0, 0))
    dc = ImageDraw.Draw(image)

    bg_color = (24, 24, 27, 255)
    border_color = (39, 39, 42, 255)
    dc.rounded_rectangle([16, 16, 496, 496], radius=110, fill=bg_color, outline=border_color, width=12)

    mask = Image.new("L", (render_size, render_size), 0)
    dc_mask = ImageDraw.Draw(mask)

    for start_angle in range(195, 346, 15):
        dc_mask.arc([96, 96, 416, 416], start=start_angle, end=start_angle + 8, fill=255, width=16)

    dc_mask.rectangle([256 - 14, 140, 256 + 14, 280], fill=255)
    dc_mask.polygon([(256 - 45, 290), (256 + 45, 290), (256, 350)], fill=255)
    dc_mask.arc([96, 200, 416, 420], start=0, end=180, fill=255, width=44)

    gradient_1d = Image.new("RGB", (render_size, 1))
    r1, g1, b1 = 34, 211, 238
    r2, g2, b2 = 121, 99, 210
    pixels = []
    for x in range(render_size):
        t = x / (render_size - 1)
        r = int(r1 + (r2 - r1) * t)
        g = int(g1 + (g2 - g1) * t)
        b = int(b1 + (b2 - b1) * t)
        pixels.append((r, g, b))
    gradient_1d.putdata(pixels)
    gradient = gradient_1d.resize((render_size, render_size))

    image.paste(gradient, (0, 0), mask=mask)
    return image.resize((width, height), Image.Resampling.LANCZOS)


def run_tray_helper():
    """
    Standalone macOS menu bar helper process.
    Runs pystray on its own main thread to avoid Cocoa/GIL conflicts with Tkinter.
    """
    def send_cmd(cmd):
        try:
            sys.stdout.write(cmd + "\n")
            sys.stdout.flush()
        except Exception:
            pass

    def on_open(icon, item):
        send_cmd("OPEN")

    def on_quit(icon, item):
        send_cmd("QUIT")
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Open Dashboard", on_open, default=True),
        pystray.MenuItem("Quit", on_quit),
    )

    icon = pystray.Icon(
        "TimeTrackerIcon",
        create_tray_icon_image(),
        "WofstudioZ Time Tracker",
        menu=menu,
    )

    def watch_stdin():
        try:
            for line in sys.stdin:
                if line.strip() == "STOP":
                    break
        except Exception:
            pass
        try:
            icon.stop()
        except Exception:
            pass

    threading.Thread(target=watch_stdin, daemon=True).start()
    icon.run()


class SystemTrayApp:
    def __init__(self, on_open_dashboard, on_quit):
        self.on_open_dashboard = on_open_dashboard
        self.on_quit = on_quit
        self.icon = None
        self.tray_thread = None
        self.helper_proc = None

    def start(self):
        """Start the system tray icon."""
        if sys.platform == "darwin":
            if getattr(sys, "frozen", False):
                cmd = [sys.executable, "--tray-helper"]
            else:
                script_path = os.path.abspath(sys.argv[0])
                cmd = [sys.executable, script_path, "--tray-helper"]

            self.helper_proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            self.tray_thread = threading.Thread(
                target=self._read_helper_events,
                name="TrayHelperReader",
                daemon=True,
            )
            self.tray_thread.start()
            print("[Tray] macOS menu bar helper process started.")
            return

        menu = pystray.Menu(
            pystray.MenuItem("Open Dashboard", self._handle_open, default=True),
            pystray.MenuItem("Quit", self._handle_quit),
        )

        self.icon = pystray.Icon(
            "TimeTrackerIcon",
            create_tray_icon_image(),
            "WofstudioZ Time Tracker",
            menu=menu,
        )

        self.tray_thread = threading.Thread(
            target=self.icon.run,
            name="TrayIconThread",
            daemon=True,
        )
        self.tray_thread.start()
        print("[Tray] System tray icon thread started.")

    def _read_helper_events(self):
        """Read OPEN / QUIT commands from the macOS tray helper subprocess."""
        proc = self.helper_proc
        if not proc or not proc.stdout:
            return
        try:
            for line in proc.stdout:
                cmd = line.strip()
                if cmd == "OPEN" and self.on_open_dashboard:
                    self.on_open_dashboard()
                elif cmd == "QUIT" and self.on_quit:
                    self.on_quit()
                    break
        except Exception as e:
            print(f"[Tray] Helper reader error: {e}")

    def stop(self):
        """Stop the system tray icon."""
        if self.helper_proc:
            try:
                if self.helper_proc.stdin:
                    self.helper_proc.stdin.write("STOP\n")
                    self.helper_proc.stdin.flush()
                    self.helper_proc.stdin.close()
            except Exception:
                pass
            try:
                self.helper_proc.terminate()
                self.helper_proc.wait(timeout=2)
            except Exception:
                try:
                    self.helper_proc.kill()
                except Exception:
                    pass
            self.helper_proc = None
            print("[Tray] macOS menu bar helper stopped.")

        if self.icon:
            self.icon.stop()
            print("[Tray] System tray icon stopped.")

    def _handle_open(self, icon, item):
        """Trigger open dashboard callback."""
        if self.on_open_dashboard:
            self.on_open_dashboard()

    def _handle_quit(self, icon, item):
        """Trigger quit callback."""
        if self.on_quit:
            self.on_quit()
