import os
import sys
import json
import signal
import database
import cloud_sync
from platform_utils import check_single_instance, get_config_path
from tracker import WindowTracker
from tray import SystemTrayApp, run_tray_helper
from ui import TrackerDashboard

def load_db_folder():
    """Load the saved database folder or default to Documents/LocalTimeTracker."""
    config_path = get_config_path()
    default_folder = os.path.join(os.path.expanduser("~"), "Documents", "LocalTimeTracker")
    
    if os.path.exists(config_path):
        try:
            with open(config_path, "r") as f:
                data = json.load(f)
                folder = data.get("db_folder", default_folder)
                if folder:
                    return folder
        except Exception:
            pass
            
    return default_folder

def main():
    if "--tray-helper" in sys.argv:
        run_tray_helper()
        sys.exit(0)

    if not check_single_instance():
        sys.exit(0)

    db_folder = load_db_folder()
    os.makedirs(db_folder, exist_ok=True)
    db_path = os.path.join(db_folder, "tracker.db")
    
    print(f"[Main] Initializing database at: {db_path}")
    database.init_db(db_path)
    
    # Initialize components
    tracker = WindowTracker(db_path)
    
    # Define notification callback (resolves tray dynamically via mutable holder)
    tray_holder = [None]

    def notify_user(message, title="WofstudioZ Time Tracker"):
        try:
            tray_obj = tray_holder[0]
            if tray_obj and tray_obj.icon:
                tray_obj.icon.notify(message, title)
            else:
                print(f"[Notification] {title}: {message}")
        except Exception as e:
            print(f"[Main] Notification error: {e}")

    # Initialize the dashboard UI (running on the main thread)
    app = TrackerDashboard(db_path, tracker=tracker, on_notify=notify_user)
    
    # Withdraw the window immediately so that the app starts quietly in the system tray
    app.withdraw()

    # Define thread-safe tray callbacks
    def show_dashboard():
        print("[Main] Showing dashboard window.")
        app.after(0, app.show_window)

    _quitting = False

    def quit_application(skip_cloud_sync=False):
        nonlocal _quitting
        if _quitting:
            return
        _quitting = True
        print("[Main] Initiating application shutdown...")
        # 1. Stop the tracker (flushes remaining data and joins thread)
        tracker.stop()
        # 2. Final cloud sync if connected (skip during OS shutdown/SIGTERM so macOS shuts down fast)
        if not skip_cloud_sync and cloud_sync.is_connected():
            ok, msg = cloud_sync.sync_now(db_path)
            print(f"[Main] Final Google Drive sync: {ok} ({msg})")
        # 3. Stop the tray icon
        tray.stop()
        # 4. Destroy Tkinter window to terminate mainloop
        try:
            app.after(0, app.destroy)
        except Exception:
            pass

    if sys.platform == "darwin":
        try:
            app.createcommand("::tk::mac::Quit", lambda: quit_application(skip_cloud_sync=True))
        except Exception:
            pass

    def _handle_signal(signum, frame):
        print(f"[Main] Received signal {signum}. Shutting down...")
        quit_application(skip_cloud_sync=True)

    signal.signal(signal.SIGTERM, _handle_signal)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, _handle_signal)

    # Initialize and start system tray
    tray = SystemTrayApp(on_open_dashboard=show_dashboard, on_quit=quit_application)
    tray_holder[0] = tray
    tray.start()
    
    # Start background tracker
    tracker.start()
    
    # Start the Tkinter main loop (blocking main thread)
    try:
        app.mainloop()
    except KeyboardInterrupt:
        # Handle ctrl+c in terminal during testing
        print("[Main] Ctrl+C detected. Cleaning up...")
        quit_application()
        sys.exit(0)

if __name__ == "__main__":
    main()
