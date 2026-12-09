import time
import datetime
import threading
import os
import sys
import sqlite3
import psutil

from database import save_usage, get_setting
from platform_utils import (
    get_idle_duration as platform_get_idle_duration,
    get_foreground_window_info as platform_get_foreground_window_info,
)

def split_time_interval_by_days(start_ts, end_ts):
    """
    Split a timestamp interval [start_ts, end_ts] into a list of (date_str, duration_seconds)
    aligned with local calendar day boundaries (midnight 00:00:00).
    """
    if not start_ts or not end_ts or end_ts <= start_ts:
        return []
    
    slices = []
    current_start = start_ts
    
    while current_start < end_ts:
        dt_start = datetime.datetime.fromtimestamp(current_start)
        # Calculate timestamp for next midnight (start of next day)
        next_midnight_dt = datetime.datetime.combine(
            dt_start.date() + datetime.timedelta(days=1),
            datetime.time.min
        )
        next_midnight_ts = next_midnight_dt.timestamp()
        
        current_end = min(end_ts, next_midnight_ts)
        dur = int(round(current_end - current_start))
        if dur > 0:
            date_str = dt_start.date().isoformat()
            slices.append((date_str, dur))
            
        current_start = current_end
        
    return slices

class WindowTracker:
    def __init__(self, db_path, idle_threshold_seconds=300):
        self.db_path = db_path
        self.idle_threshold = idle_threshold_seconds
        
        # Load initial interval from settings database, default to 30
        try:
            saved_interval = int(get_setting(db_path, "poll_interval", 30))
        except Exception:
            saved_interval = 30
        self.poll_interval = saved_interval
        
        self.stop_event = threading.Event()
        self.tracker_thread = None
        
        # Dictionary of apps marked for manual tracking: {exe_name: category} (lowercase keys)
        self.tracked_apps_categories = {}
        self.load_tracked_apps()
        
        # State variables
        self.current_exe = None
        self.current_title = None
        self.current_start_time = None
        
        # Buffer for database commits: {(date, exe_name, window_title): duration_seconds}
        self.buffer = {}
        self.buffer_lock = threading.Lock()
        self.last_db_commit = time.time()
        self.is_idle = False
        
        # Process name cache to minimize psutil lookups
        self.process_cache = {}
        
        # Last time the polling loop executed
        self.last_poll_time = time.time()

    def load_tracked_apps(self):
        """Load the list of executables and categories manually assigned from the database."""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT exe_name, category FROM app_categories 
                WHERE category IN ('Productivity', 'Entertainment', 'Distraction')
            """).fetchall()
            self.tracked_apps_categories = {row['exe_name'].lower(): row['category'] for row in rows}
            conn.close()
            print(f"[Tracker] Loaded {len(self.tracked_apps_categories)} manually tracked applications.")
        except Exception as e:
            print(f"[Tracker] Error loading tracked apps: {e}")
            self.tracked_apps_categories = {}

    def get_idle_duration(self):
        """Return the idle duration in seconds since last user input."""
        return platform_get_idle_duration()

    def get_active_window_info(self):
        """Get the executable/app name and window title of the foreground window."""
        pid, exe_name, title = platform_get_foreground_window_info(self.process_cache)
        if not pid or not exe_name:
            return None, None

        exe_lower = exe_name.lower()
        if exe_lower not in self.tracked_apps_categories:
            # Compatibility: if an app was previously saved with ".exe" on macOS, match it too
            if sys.platform == "darwin" and f"{exe_lower}.exe" in self.tracked_apps_categories:
                exe_name = f"{exe_lower}.exe"
                exe_lower = exe_name
            else:
                default_excluded = {
                    "explorer.exe", "timetracker.exe", "python.exe", "pythonw.exe",
                    "lockapp.exe", "logonui.exe",
                    "timetracker", "python", "python3", "loginwindow", "screensaverengine",
                }
                if exe_lower in default_excluded:
                    return None, None

                ancestor_name = self.find_tracked_ancestor(pid)
                if ancestor_name:
                    category = self.tracked_apps_categories[ancestor_name]
                    try:
                        import database
                        database.set_app_category(self.db_path, exe_lower, category)
                        self.tracked_apps_categories[exe_lower] = category
                        print(f"[Tracker] Automatically added child app: {exe_name} -> {category} (launched by {ancestor_name})")
                    except Exception as e:
                        print(f"[Tracker] Error auto-categorizing child app {exe_name}: {e}")
                else:
                    return None, None

        return exe_name, title

    def find_tracked_ancestor(self, pid):
        """Walk up the process tree to find if any ancestor is in the manually tracked list."""
        try:
            current_pid = pid
            for _ in range(3): # Walk up at most 3 levels
                proc = psutil.Process(current_pid)
                ppid = proc.ppid()
                if ppid <= 0:
                    break
                parent = psutil.Process(ppid)
                parent_name = parent.name().lower()
                
                # Ignore common system/host shells as launcher ancestors
                if parent_name in {
                    "explorer.exe", "services.exe", "svchost.exe", "cmd.exe", "powershell.exe",
                    "launchd", "zsh", "bash", "sh", "loginwindow",
                }:
                    break
                    
                if parent_name in self.tracked_apps_categories:
                    return parent_name
                current_pid = ppid
        except Exception:
            pass
        return None

    def flush_to_buffer(self, date_str, exe_name, window_title, duration):
        """Add duration to the in-memory buffer for a specific date."""
        if duration <= 0 or not exe_name:
            return
            
        key = (date_str, exe_name, window_title)
        with self.buffer_lock:
            self.buffer[key] = self.buffer.get(key, 0) + duration

    def flush_time_interval(self, start_ts, end_ts, exe_name, window_title):
        """Split and record elapsed time between start_ts and end_ts across calendar midnight boundaries."""
        if not exe_name or not start_ts or not end_ts or end_ts <= start_ts:
            return
            
        slices = split_time_interval_by_days(start_ts, end_ts)
        with self.buffer_lock:
            for date_str, dur in slices:
                if dur > 0:
                    key = (date_str, exe_name, window_title)
                    self.buffer[key] = self.buffer.get(key, 0) + dur

    def commit_buffer_to_db(self):
        """Flush all aggregated buffer data to the SQLite database."""
        with self.buffer_lock:
            if not self.buffer:
                return
            records = [(k[0], k[1], k[2], v) for k, v in self.buffer.items()]
            self.buffer.clear()
            self.last_db_commit = time.time()
            
        try:
            save_usage(self.db_path, records)
        except Exception as e:
            print(f"[Tracker] Error committing to database: {e}")
            with self.buffer_lock:
                for date, exe, title, dur in records:
                    key = (date, exe, title)
                    self.buffer[key] = self.buffer.get(key, 0) + dur

    def start(self):
        """Start the background tracking thread."""
        self.load_tracked_apps() # Reload list on startup
        self.stop_event.clear()
        self.tracker_thread = threading.Thread(target=self._run_loop, name="TrackerThread", daemon=True)
        self.tracker_thread.start()
        print("[Tracker] Background engine started.")

    def stop(self):
        """Stop the background tracking thread and commit any remaining usage."""
        self.stop_event.set()
        if self.tracker_thread:
            self.tracker_thread.join(timeout=3)
            
        # Final flush of active window interval
        if self.current_exe and self.current_start_time:
            self.flush_time_interval(self.current_start_time, time.time(), self.current_exe, self.current_title)
            
        self.commit_buffer_to_db()
        print("[Tracker] Background engine stopped cleanly.")

    def _run_loop(self):
        """Main tracking loop running on background thread."""
        self.current_start_time = time.time()
        self.last_poll_time = time.time()
        self.current_exe, self.current_title = self.get_active_window_info()
        
        while not self.stop_event.is_set():
            current_interval = self.poll_interval
            time.sleep(current_interval)
            
            now = time.time()
            elapsed_since_last_poll = now - self.last_poll_time
            
            # Check for system sleep/hibernation time jump
            threshold = max(45.0, current_interval * 1.5 + 10.0)
            if elapsed_since_last_poll > threshold:
                print(f"[Tracker] Time jump detected ({elapsed_since_last_poll:.2f}s). System woke up from sleep/hibernation.")
                
                # Flush only active time before sleep (up to last_poll_time)
                # Sleep period itself is not active screen time and is not tracked
                if self.current_exe and self.current_start_time:
                    pre_sleep_end = min(self.last_poll_time, now)
                    if pre_sleep_end > self.current_start_time:
                        self.flush_time_interval(self.current_start_time, pre_sleep_end, self.current_exe, self.current_title)
                        print(f"[Tracker] Flushed pre-sleep usage for {self.current_exe} ({int(pre_sleep_end - self.current_start_time)}s)")
                
                self.commit_buffer_to_db()
                
                # Reset tracking to start from now (the wake-up time)
                self.last_poll_time = now
                idle_sec = self.get_idle_duration()
                if idle_sec >= self.idle_threshold:
                    self.is_idle = True
                    self.current_exe = None
                    self.current_title = None
                    self.current_start_time = None
                    print("[Tracker] System woke up in idle state. Tracking paused.")
                else:
                    self.is_idle = False
                    self.current_start_time = now
                    self.current_exe, self.current_title = self.get_active_window_info()
                    print(f"[Tracker] System woke up active. Tracking resumed with {self.current_exe}.")
                continue
                
            self.last_poll_time = now
            
            # Check idle state
            idle_sec = self.get_idle_duration()
            if idle_sec >= self.idle_threshold:
                if not self.is_idle:
                    # Transitioned to idle: flush only the period user was active before becoming idle
                    if self.current_exe and self.current_start_time:
                        last_active_time = max(self.current_start_time, now - idle_sec)
                        if last_active_time > self.current_start_time:
                            self.flush_time_interval(self.current_start_time, last_active_time, self.current_exe, self.current_title)
                    self.commit_buffer_to_db()
                    self.is_idle = True
                    self.current_exe = None
                    self.current_title = None
                    self.current_start_time = None
                    print("[Tracker] Idle detected. Tracking paused.")
                continue
            
            # User is active
            if self.is_idle:
                self.is_idle = False
                self.current_start_time = time.time()
                self.current_exe, self.current_title = self.get_active_window_info()
                print("[Tracker] User active. Tracking resumed.")
                continue

            # Poll active window
            exe, title = self.get_active_window_info()
            
            # If active window/title changed
            if exe != self.current_exe or title != self.current_title:
                # Log duration of the previous app across day boundaries
                if self.current_exe and self.current_start_time:
                    self.flush_time_interval(self.current_start_time, now, self.current_exe, self.current_title)
                    self.commit_buffer_to_db()
                
                # Switch to new app
                self.current_exe = exe
                self.current_title = title
                self.current_start_time = now if exe else None
            else:
                # Periodic database commits if same app remains open
                now = time.time()
                commit_interval = max(30.0, float(self.poll_interval))
                if now - self.last_db_commit >= commit_interval:
                    if self.current_exe and self.current_start_time:
                        self.flush_time_interval(self.current_start_time, now, self.current_exe, self.current_title)
                        self.current_start_time = now
                        
                    self.commit_buffer_to_db()
