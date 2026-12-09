import os
import sys
import json
import plistlib
import psutil

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes
    import winreg
    import win32gui
    import win32process
elif IS_MACOS:
    import fcntl
    import AppKit
    import Quartz
else:
    import fcntl

_lock_handle = None

MACOS_LAUNCH_AGENT_LABEL = "com.wofstudioz.timetracker"


def get_config_dir():
    """Return the platform-appropriate configuration directory."""
    if IS_WINDOWS:
        base_dir = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
    elif IS_MACOS:
        base_dir = os.path.expanduser("~/Library/Application Support")
    else:
        base_dir = os.path.expanduser("~/.config")

    config_dir = os.path.join(base_dir, "LocalTimeTracker")
    os.makedirs(config_dir, exist_ok=True)
    return config_dir


def get_config_path():
    """Return the path to config.json."""
    return os.path.join(get_config_dir(), "config.json")


def check_single_instance():
    """Ensure only one instance of the application runs at a time."""
    global _lock_handle

    if IS_WINDOWS:
        try:
            CreateMutexW = ctypes.windll.kernel32.CreateMutexW
            CreateMutexW.argtypes = [wintypes.LPCVOID, wintypes.BOOL, wintypes.LPCWSTR]
            CreateMutexW.restype = wintypes.HANDLE

            GetLastError = ctypes.windll.kernel32.GetLastError
            GetLastError.argtypes = []
            GetLastError.restype = wintypes.DWORD

            mutex_name = "Local\\WofstudioZTimeTrackerMutex"
            _lock_handle = CreateMutexW(None, True, mutex_name)
            last_error = GetLastError()

            ERROR_ALREADY_EXISTS = 183
            if last_error == ERROR_ALREADY_EXISTS:
                ctypes.windll.user32.MessageBoxW(
                    0,
                    "Time Tracker is already running.",
                    "Time Tracker",
                    0x40 | 0x0,
                )
                return False
        except Exception as e:
            print(f"[Main] Error checking single instance: {e}")
        return True

    # macOS / POSIX file lock
    lock_path = os.path.join(get_config_dir(), "app.lock")
    try:
        fp = open(lock_path, "w")
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fp.write(str(os.getpid()))
        fp.flush()
        _lock_handle = fp
        return True
    except BlockingIOError:
        try:
            import tkinter as tk
            from tkinter import messagebox

            root = tk.Tk()
            root.withdraw()
            messagebox.showinfo("Time Tracker", "Time Tracker is already running.")
            root.destroy()
        except Exception:
            print("[Main] Time Tracker is already running.")
        return False
    except Exception as e:
        print(f"[Main] Error checking single instance: {e}")
        return True


def get_idle_duration():
    """Return the idle duration in seconds since last user input."""
    if IS_WINDOWS:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            try:
                tick32 = ctypes.windll.kernel32.GetTickCount()
                diff_millis = ctypes.c_uint(tick32 - lii.dwTime).value
                return diff_millis / 1000.0
            except Exception:
                return 0.0
        return 0.0

    if IS_MACOS:
        try:
            seconds = Quartz.CGEventSourceSecondsSinceLastEventType(
                Quartz.kCGEventSourceStateCombinedSessionState,
                Quartz.kCGAnyInputEventType,
            )
            return max(0.0, float(seconds))
        except Exception:
            return 0.0

    return 0.0


def get_foreground_window_info(process_cache=None):
    """
    Return (pid, exe_name, window_title) for the active foreground window,
    or (None, None, None) if unavailable/minimized.
    """
    if IS_WINDOWS:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd or win32gui.IsIconic(hwnd):
            return None, None, None

        title = win32gui.GetWindowText(hwnd) or "System/Background Process"
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid == 0:
            return None, None, None

        exe_name = _resolve_process_name(pid, process_cache)
        return pid, exe_name, title

    if IS_MACOS:
        try:
            front_app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
            if not front_app:
                return None, None, None

            pid = int(front_app.processIdentifier())
            if pid <= 0:
                return None, None, None

            app_name = front_app.localizedName() or _resolve_process_name(pid, process_cache)
            title = _get_macos_window_title(pid) or "System/Background Process"
            return pid, app_name, title
        except Exception:
            return None, None, None

    return None, None, None


def _resolve_process_name(pid, process_cache=None):
    """Look up a process name by PID, optionally using a cache dict."""
    if process_cache is not None and pid in process_cache:
        return process_cache[pid]

    try:
        exe_name = psutil.Process(pid).name()
        if process_cache is not None:
            process_cache[pid] = exe_name
            if len(process_cache) > 200:
                process_cache.clear()
        return exe_name
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return "System Process"


def _get_macos_window_title(pid):
    """Return the frontmost normal-layer window title for a macOS PID."""
    try:
        opts = (
            Quartz.kCGWindowListOptionOnScreenOnly
            | Quartz.kCGWindowListExcludeDesktopElements
        )
        windows = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID)
        if not windows:
            return None
        for win in windows:
            if win.get("kCGWindowOwnerPID") == pid and win.get("kCGWindowLayer", 0) == 0:
                name = win.get("kCGWindowName")
                if name:
                    return str(name)
    except Exception:
        pass
    return None


def get_open_window_exes():
    """Return a sorted list of lowercase names of currently open user-visible apps."""
    exes = set()

    if IS_WINDOWS:
        def enum_cb(hwnd, extra):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if title and title != "System/Background Process":
                    _, pid = win32process.GetWindowThreadProcessId(hwnd)
                    if pid > 0:
                        try:
                            name = psutil.Process(pid).name()
                            if name:
                                exes.add(name.lower())
                        except Exception:
                            pass
            return True

        try:
            win32gui.EnumWindows(enum_cb, None)
        except Exception as e:
            print(f"[UI] Error enumerating windows: {e}")

        excluded = {"explorer.exe", "timetracker.exe", "python.exe", "pythonw.exe"}
        return sorted(name for name in exes if name not in excluded)

    if IS_MACOS:
        try:
            running_apps = AppKit.NSWorkspace.sharedWorkspace().runningApplications()
            for app in running_apps:
                if app.activationPolicy() == AppKit.NSApplicationActivationPolicyRegular:
                    name = app.localizedName()
                    if name:
                        exes.add(name.lower())
        except Exception as e:
            print(f"[UI] Error enumerating macOS apps: {e}")

        excluded = {"timetracker", "python", "python3"}
        return sorted(name for name in exes if name not in excluded)

    return []


def _get_macos_launch_agent_path():
    return os.path.expanduser(
        f"~/Library/LaunchAgents/{MACOS_LAUNCH_AGENT_LABEL}.plist"
    )


def get_startup_label():
    """Return the OS-appropriate label for the auto-start toggle."""
    if IS_MACOS:
        return "Run at macOS Login"
    return "Run at Windows Startup"


def is_startup_enabled():
    """Check whether auto-start on login/boot is currently enabled."""
    if IS_WINDOWS:
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_READ,
            )
            try:
                winreg.QueryValueEx(key, "LocalTimeTracker")
                return True
            except FileNotFoundError:
                return False
            finally:
                winreg.CloseKey(key)
        except Exception:
            return False

    if IS_MACOS:
        return os.path.exists(_get_macos_launch_agent_path())

    return False


def set_startup_enabled(enabled):
    """Enable or disable auto-start on login/boot."""
    if IS_WINDOWS:
        REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
        REG_NAME = "LocalTimeTracker"
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY, 0, winreg.KEY_WRITE)
            if enabled:
                if getattr(sys, "frozen", False):
                    exe_path = sys.executable
                else:
                    python_exe = sys.executable.replace("python.exe", "pythonw.exe")
                    script_path = os.path.abspath(sys.argv[0])
                    exe_path = f'"{python_exe}" "{script_path}"'
                winreg.SetValueEx(key, REG_NAME, 0, winreg.REG_SZ, exe_path)
                print(f"[UI] Enabled run at startup in registry pointing to: {exe_path}")
            else:
                try:
                    winreg.DeleteValue(key, REG_NAME)
                    print("[UI] Disabled run at startup in registry.")
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)
        except Exception as e:
            print(f"[UI] Error toggling startup registry key: {e}")
        return

    if IS_MACOS:
        plist_path = _get_macos_launch_agent_path()
        try:
            if enabled:
                os.makedirs(os.path.dirname(plist_path), exist_ok=True)
                if getattr(sys, "frozen", False):
                    program_args = [sys.executable]
                    working_dir = os.path.dirname(sys.executable)
                else:
                    script_path = os.path.abspath(sys.argv[0])
                    program_args = [sys.executable, script_path]
                    working_dir = os.path.dirname(script_path)

                plist_data = {
                    "Label": MACOS_LAUNCH_AGENT_LABEL,
                    "ProgramArguments": program_args,
                    "WorkingDirectory": working_dir,
                    "RunAtLoad": True,
                }
                with open(plist_path, "wb") as f:
                    plistlib.dump(plist_data, f)
                print(f"[UI] Enabled macOS LaunchAgent at: {plist_path}")
            else:
                if os.path.exists(plist_path):
                    os.remove(plist_path)
                    print(f"[UI] Removed macOS LaunchAgent: {plist_path}")
        except Exception as e:
            print(f"[UI] Error toggling macOS LaunchAgent: {e}")
