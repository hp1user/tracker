import sqlite3
import os
import re
import sys

def _get_local_platform():
    if sys.platform == "darwin":
        return "macos"
    if sys.platform == "win32":
        return "windows"
    return "linux"

def canonical_app_name(exe_name, normalize_cross_platform=False):
    """Normalize executable/app names across Windows (.exe) and macOS."""
    if not exe_name:
        return ""
    name = exe_name.strip()
    if normalize_cross_platform and name.lower().endswith(".exe"):
        return name[:-4]
    return name

def get_db_connection(db_path):
    """Establish and return a connection to the SQLite database."""
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn

def init_db(db_path):
    """Initialize the database and create tables if they do not exist."""
    # Ensure parent directories exist
    db_dir = os.path.dirname(db_path)
    if db_dir and not os.path.exists(db_dir):
        os.makedirs(db_dir, exist_ok=True)
        
    conn = get_db_connection(db_path)
    try:
        with conn:
            # Main app usage table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS app_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT NOT NULL,
                    exe_name TEXT NOT NULL,
                    window_title TEXT NOT NULL,
                    duration_seconds INTEGER NOT NULL,
                    UNIQUE(date, exe_name, window_title)
                )
            """)
            # Index for fast date queries
            conn.execute("CREATE INDEX IF NOT EXISTS idx_app_usage_date ON app_usage(date)")
            
            # Persistent settings table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            
            # App category mapping table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS app_categories (
                    exe_name TEXT PRIMARY KEY,
                    category TEXT NOT NULL
                )
            """)
            
            # Check if track_details column exists in app_categories, and add if missing
            cursor = conn.execute("PRAGMA table_info(app_categories)")
            columns = [info[1] for info in cursor.fetchall()]
            if "track_details" not in columns:
                conn.execute("ALTER TABLE app_categories ADD COLUMN track_details INTEGER DEFAULT 0")

            # Remote device usage cache (populated by Google Drive sync)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS remote_usage (
                    device_id TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    device_name TEXT NOT NULL,
                    date TEXT NOT NULL,
                    exe_name TEXT NOT NULL,
                    window_title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    track_details INTEGER DEFAULT 0,
                    duration_seconds INTEGER NOT NULL,
                    PRIMARY KEY (device_id, date, exe_name, window_title)
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_remote_usage_date ON remote_usage(date)")
                
            # Migrate any existing "Unsaved" window titles to ""
            migrate_unsaved_records(conn)
            
            # Clean up any past corrupted / multi-day jump records exceeding 24h
            cleanup_anomalous_durations(conn)
    finally:
        conn.close()

def save_usage(db_path, records):
    """
    Save or aggregate window usage records.
    records is a list of tuples: (date, exe_name, window_title, duration_seconds)
    """
    if not records:
        return
        
    # Clean records: if the project name extracts to "Unsaved", save with empty window_title
    cleaned_records = []
    for date, exe, title, dur in records:
        if dur <= 0 or not exe:
            continue
        # Hard cap for a single batch record: cannot exceed 24 hours (86,400s)
        safe_dur = min(dur, 86400)
        project = extract_project_name(exe, title)
        if project == "Unsaved":
            cleaned_records.append((date, exe, "", safe_dur))
        else:
            cleaned_records.append((date, exe, title, safe_dur))
            
    if not cleaned_records:
        return

    conn = get_db_connection(db_path)
    try:
        with conn:
            conn.executemany("""
                INSERT INTO app_usage (date, exe_name, window_title, duration_seconds)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(date, exe_name, window_title)
                DO UPDATE SET duration_seconds = MIN(86400, duration_seconds + excluded.duration_seconds)
            """, cleaned_records)
    finally:
        conn.close()

def _has_remote_usage(conn):
    row = conn.execute("SELECT 1 FROM remote_usage LIMIT 1").fetchone()
    return row is not None

def has_remote_data(db_path):
    """Return True if any synced remote device usage exists in the database."""
    conn = get_db_connection(db_path)
    try:
        return _has_remote_usage(conn)
    finally:
        conn.close()

def get_remote_devices(db_path):
    """Return a list of distinct synced remote devices: [{'device_id', 'device_name', 'platform'}]."""
    conn = get_db_connection(db_path)
    try:
        rows = conn.execute("""
            SELECT DISTINCT device_id, device_name, platform
            FROM remote_usage
            ORDER BY device_name ASC
        """).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

def _fetch_merged_usage_rows(conn, device_filter="all", date_str=None, min_date=None, date_like=None):
    """Fetch combined local + remote usage rows filtered by device ('all', 'local', platform, or device_id)."""
    local_plat = _get_local_platform()
    if device_filter == "all":
        include_local = True
        include_remote = True
    elif device_filter == "local":
        include_local = True
        include_remote = False
    elif device_filter in ("windows", "macos"):
        include_local = (local_plat == device_filter)
        include_remote = True
    else:
        # Specific remote device_id
        include_local = False
        include_remote = True

    where_parts = ["c.category IN ('Productivity', 'Entertainment', 'Distraction')"]
    params = []
    if date_str:
        where_parts.append("u.date = ?")
        params.append(date_str)
    if min_date:
        where_parts.append("u.date >= ?")
        params.append(min_date)
    if date_like:
        where_parts.append("u.date LIKE ?")
        params.append(date_like)

    rows = []
    if include_local:
        local_sql = f"""
            SELECT u.date, u.exe_name, u.window_title, c.category,
                   COALESCE(c.track_details, 0) as track_details, u.duration_seconds
            FROM app_usage u
            JOIN app_categories c ON LOWER(u.exe_name) = LOWER(c.exe_name)
            WHERE {' AND '.join(where_parts)}
        """
        rows.extend(conn.execute(local_sql, params).fetchall())

    if include_remote:
        r_where = ["r.category IN ('Productivity', 'Entertainment', 'Distraction')"]
        r_params = []
        if device_filter in ("windows", "macos"):
            r_where.append("r.platform = ?")
            r_params.append(device_filter)
        elif device_filter not in ("all", "local"):
            r_where.append("r.device_id = ?")
            r_params.append(device_filter)
        if date_str:
            r_where.append("r.date = ?")
            r_params.append(date_str)
        if min_date:
            r_where.append("r.date >= ?")
            r_params.append(min_date)
        if date_like:
            r_where.append("r.date LIKE ?")
            r_params.append(date_like)

        remote_sql = f"""
            SELECT r.date, r.exe_name, r.window_title, r.category,
                   COALESCE(r.track_details, 0) as track_details, r.duration_seconds
            FROM remote_usage r
            WHERE {' AND '.join(r_where)}
        """
        rows.extend(conn.execute(remote_sql, r_params).fetchall())

    return rows

def _aggregate_by_app(rows, normalize_cross_platform=False):
    """Aggregate usage rows by app name, preserving display casing."""
    totals = {}
    display_names = {}
    for row in rows:
        norm = canonical_app_name(row['exe_name'], normalize_cross_platform)
        key = norm.lower() if normalize_cross_platform else norm
        if key not in display_names:
            display_names[key] = norm
        totals[key] = totals.get(key, 0) + row['duration_seconds']
    result = [{'exe_name': display_names[k], 'duration': d} for k, d in totals.items()]
    result.sort(key=lambda x: x['duration'], reverse=True)
    return result

def get_today_total_time(db_path, date_str, device_filter="all"):
    """Return total time spent on date_str in seconds."""
    conn = get_db_connection(db_path)
    try:
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter, date_str=date_str)
        return sum(r['duration_seconds'] for r in rows)
    finally:
        conn.close()

def get_today_app_breakdown(db_path, date_str, device_filter="all"):
    """Return a list of dicts for app usage breakdown."""
    conn = get_db_connection(db_path)
    try:
        normalize = _has_remote_usage(conn)
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter, date_str=date_str)
        return _aggregate_by_app(rows, normalize_cross_platform=normalize)
    finally:
        conn.close()

def get_daily_average(db_path, device_filter="all"):
    """Return the daily average usage in seconds across all logged days."""
    conn = get_db_connection(db_path)
    try:
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter)
        if not rows:
            return 0
        by_day = {}
        for r in rows:
            by_day[r['date']] = by_day.get(r['date'], 0) + r['duration_seconds']
        return round(sum(by_day.values()) / len(by_day))
    finally:
        conn.close()

def get_browser_highlights(db_path, date_str, device_filter="all"):
    """
    Return platform-specific highlights for browser usage.
    Looks for major platforms (YouTube, GitHub, etc.) inside browser window titles.
    """
    browser_exes = {
        'chrome.exe', 'msedge.exe', 'firefox.exe', 'brave.exe',
        'opera.exe', 'operagx.exe', 'opera gx.exe', 'vivaldi.exe', 'arc.exe',
        'google chrome', 'safari', 'microsoft edge', 'firefox',
        'brave browser', 'opera', 'opera gx', 'vivaldi', 'arc',
    }
    conn = get_db_connection(db_path)
    try:
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter, date_str=date_str)

        platforms = {
            'YouTube': 0,
            'GitHub': 0,
            'Stack Overflow': 0,
            'Reddit': 0,
            'ChatGPT': 0,
            'Google Search': 0,
            'Gmail': 0
        }

        for row in rows:
            if row['exe_name'].lower() not in browser_exes:
                continue
            title = row['window_title']
            dur = row['duration_seconds']
            title_lower = title.lower()

            matched = False
            for platform in platforms:
                keyword = platform.lower()
                if keyword in title_lower:
                    platforms[platform] += dur
                    matched = True
                    break

            if not matched and 'google' in title_lower and 'search' in title_lower:
                platforms['Google Search'] += dur
                
        highlights = [{'platform': p, 'duration': d} for p, d in platforms.items() if d > 0]
        highlights.sort(key=lambda x: x['duration'], reverse=True)
        return highlights
    finally:
        conn.close()

# --- Settings & App Categories Persistence Functions ---

def get_setting(db_path, key, default):
    """Retrieve a setting value from the database."""
    conn = get_db_connection(db_path)
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row['value'] if row else default
    finally:
        conn.close()

def set_setting(db_path, key, value):
    """Save or update a setting value in the database."""
    conn = get_db_connection(db_path)
    try:
        with conn:
            conn.execute("""
                INSERT INTO settings (key, value) 
                VALUES (?, ?) 
                ON CONFLICT(key) 
                DO UPDATE SET value = excluded.value
            """, (key, str(value)))
    finally:
        conn.close()

def get_app_categories(db_path):
    """Retrieve all categorized apps as a dictionary: {exe_name: category}."""
    conn = get_db_connection(db_path)
    try:
        rows = conn.execute("SELECT exe_name, category FROM app_categories").fetchall()
        return {row['exe_name']: row['category'] for row in rows}
    finally:
        conn.close()

def set_app_category(db_path, exe_name, category):
    """Assign or update a category for a specific executable name. If 'Uncategorized', deletes it."""
    conn = get_db_connection(db_path)
    try:
        with conn:
            if category == "Uncategorized":
                conn.execute("DELETE FROM app_categories WHERE LOWER(exe_name) = LOWER(?)", (exe_name,))
            else:
                conn.execute("""
                    INSERT INTO app_categories (exe_name, category) 
                    VALUES (?, ?) 
                    ON CONFLICT(exe_name) 
                    DO UPDATE SET category = excluded.category
                """, (exe_name.lower(), category))
    finally:
        conn.close()

def get_category_durations(db_path, date_str, device_filter="all"):
    """Get the total tracking duration spent on date_str per category."""
    conn = get_db_connection(db_path)
    try:
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter, date_str=date_str)
        result = {
            'Productivity': 0,
            'Entertainment': 0,
            'Distraction': 0,
            'Uncategorized': 0
        }
        for row in rows:
            cat = row['category']
            if cat in result:
                result[cat] += row['duration_seconds']
        return result
    finally:
        conn.close()

def get_all_tracked_apps(db_path):
    """Retrieve all unique executable names recorded in the database."""
    conn = get_db_connection(db_path)
    try:
        rows = conn.execute("SELECT DISTINCT exe_name FROM app_usage ORDER BY exe_name ASC").fetchall()
        return [row['exe_name'] for row in rows]
    finally:
        conn.close()

def get_weekly_average(db_path, device_filter="all"):
    """Return the average daily screen time over the last 7 days."""
    import datetime
    cutoff = (datetime.date.today() - datetime.timedelta(days=7)).isoformat()
    conn = get_db_connection(db_path)
    try:
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter, min_date=cutoff)
        if not rows:
            return 0
        by_day = {}
        for r in rows:
            by_day[r['date']] = by_day.get(r['date'], 0) + r['duration_seconds']
        return round(sum(by_day.values()) / len(by_day))
    finally:
        conn.close()

def get_all_time_total(db_path, device_filter="all"):
    """Return the total screen time in seconds across all recorded data for tracked categories."""
    conn = get_db_connection(db_path)
    try:
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter)
        return sum(r['duration_seconds'] for r in rows)
    finally:
        conn.close()


def get_all_time_breakdown(db_path, device_filter="all"):
    """Return all tracked applications and their cumulative usage totals across all recorded dates."""
    conn = get_db_connection(db_path)
    try:
        normalize = _has_remote_usage(conn)
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter)
        return _aggregate_by_app(rows, normalize_cross_platform=normalize)
    finally:
        conn.close()


def get_monthly_total(db_path, device_filter="all"):
    """Return the total screen time in seconds spent in the current month."""
    import datetime
    month_start = datetime.date.today().replace(day=1).isoformat()
    conn = get_db_connection(db_path)
    try:
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter, min_date=month_start)
        return sum(r['duration_seconds'] for r in rows)
    finally:
        conn.close()

def get_monthly_breakdown(db_path, device_filter="all"):
    """Return the top 5 applications spent in the current month."""
    import datetime
    month_start = datetime.date.today().replace(day=1).isoformat()
    conn = get_db_connection(db_path)
    try:
        normalize = _has_remote_usage(conn)
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter, min_date=month_start)
        return _aggregate_by_app(rows, normalize_cross_platform=normalize)[:5]
    finally:
        conn.close()

def get_daily_totals_for_month(db_path, year, month, device_filter="all"):
    """Retrieve daily screen time sums for a given calendar month."""
    conn = get_db_connection(db_path)
    prefix = f"{year:04d}-{month:02d}-%"
    try:
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter, date_like=prefix)
        totals = {}
        for r in rows:
            totals[r['date']] = totals.get(r['date'], 0) + r['duration_seconds']
        return totals
    finally:
        conn.close()

def get_last_7_days_totals(db_path, device_filter="all"):
    """Retrieve daily screen time sums for the last 7 calendar days."""
    import datetime
    cutoff = (datetime.date.today() - datetime.timedelta(days=7)).isoformat()
    conn = get_db_connection(db_path)
    try:
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter, min_date=cutoff)
        totals = {}
        for r in rows:
            totals[r['date']] = totals.get(r['date'], 0) + r['duration_seconds']
        return [{'date': d, 'duration': totals[d]} for d in sorted(totals.keys())]
    finally:
        conn.close()

def get_category_goal(db_path, category):
    """Retrieve the daily goal limit for a category in seconds. Returns 0 if no goal is set."""
    val = get_setting(db_path, f"goal_{category}", "0")
    try:
        return int(val)
    except ValueError:
        return 0

def set_category_goal(db_path, category, seconds):
    """Save the daily goal limit for a category in seconds."""
    set_setting(db_path, f"goal_{category}", str(seconds))

def clear_all_data(db_path):
    """Truncate/clear all records from app_usage, settings, and app_categories tables."""
    conn = get_db_connection(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM app_usage")
            conn.execute("DELETE FROM remote_usage")
            conn.execute("DELETE FROM settings")
            conn.execute("DELETE FROM app_categories")
            conn.execute("VACUUM")
    finally:
        conn.close()

def get_track_details_map(db_path):
    """Retrieve a dictionary mapping lowercase exe name to track_details (0 or 1)."""
    conn = get_db_connection(db_path)
    try:
        rows = conn.execute("SELECT exe_name, track_details FROM app_categories").fetchall()
        return {row['exe_name'].lower(): bool(row['track_details']) for row in rows}
    except Exception as e:
        print(f"[Database] Error in get_track_details_map: {e}")
        return {}
    finally:
        conn.close()

def set_app_track_details(db_path, exe_name, track_details):
    """Enable or disable detailed project tracking for an executable."""
    conn = get_db_connection(db_path)
    try:
        with conn:
            conn.execute("""
                UPDATE app_categories
                SET track_details = ?
                WHERE LOWER(exe_name) = LOWER(?)
            """, (int(track_details), exe_name))
    finally:
        conn.close()

def extract_unity_project(title):
    if not title or title.strip() == "System/Background Process":
        return "Unknown Project"
    parts = [p.strip() for p in title.split(" - ") if p.strip()]
    if len(parts) >= 2:
        if "unity" in parts[0].lower():
            return parts[1]
        for part in parts:
            if "unity" in part.lower():
                return parts[0]
        return parts[0]
    return "Unknown Project"

def extract_blender_project(title):
    if not title or title.strip() == "System/Background Process":
        return "New Project"
    match = re.search(r'\[([^\]]+)\]', title)
    if match:
        path = match.group(1).strip()
        filename = os.path.basename(path)
        filename = filename.rstrip('*').strip()
        if filename:
            return filename
    if " - Blender" in title:
        parts = title.split(" - Blender")
        if parts[0]:
            return parts[0].rstrip('*').strip()
    if title.strip().startswith("Blender"):
        return "New Project"
    return title.strip()

def _clean_maya_path_part(path_part):
    """Extract the Maya scene filename, stripping any '--- <selection>' suffix."""
    scene_part = path_part.split("---")[0].rstrip('*').strip()
    if not scene_part or scene_part.lower() == "untitled":
        return "Untitled Scene"
    filename = os.path.basename(scene_part).rstrip('*').strip()
    return filename or "Untitled Scene"


def extract_maya_project(title):
    if not title or title.strip() == "System/Background Process":
        return "Untitled Scene"
    
    # 1. Check for suffix pattern: E.g., "C:\path\to\scene.mb* --- pCube1 - Autodesk Maya 2024"
    if " - Autodesk Maya" in title:
        path_part = title.split(" - Autodesk Maya")[0].strip()
        return _clean_maya_path_part(path_part)
            
    # 2. Check for prefix pattern: E.g., "Autodesk Maya 2024: C:\path\to\scene.mb --- Orphan_Plane"
    if "autodesk maya" in title.lower():
        parts = title.split(":")
        if len(parts) >= 2:
            path_part = ":".join(parts[1:]).strip()
            return _clean_maya_path_part(path_part)
                
    return "Untitled Scene"

def extract_substance_project(title):
    if not title or title.strip() == "System/Background Process":
        return "Untitled Project"
    parts = title.split(" - ")
    if len(parts) >= 2:
        for part in parts:
            p = part.strip()
            if p.lower().endswith(".spp") or p.lower().endswith(".sbs") or p.lower().endswith(".sbsar") or p.lower().endswith(".spp*") or p.lower().endswith(".sbs*") or p.startswith("*"):
                project = p.lstrip('*').strip()
                if project:
                    return project
        project = parts[0].lstrip('*').strip()
        if project:
            return project
    return "Untitled Project"

def extract_general_project(title):
    if not title or title.strip() == "System/Background Process":
        return "General/Idle"
    match = re.search(r'([a-zA-Z]:[\\/][^:*?"<>|\r\n]+)', title)
    if match:
        path = match.group(1).strip()
        filename = os.path.basename(path)
        filename = filename.split(" - ")[0].split(" : ")[0].strip()
        filename = filename.rstrip('*').strip()
        if filename:
            return filename
    parts = title.split(" - ")
    if len(parts) >= 2:
        return parts[0].strip()
    return title.strip()

def extract_project_name(exe_name, window_title):
    exe_lower = exe_name.lower()
    if 'unity' in exe_lower:
        project = extract_unity_project(window_title)
    elif 'blender' in exe_lower:
        project = extract_blender_project(window_title)
    elif 'maya' in exe_lower:
        project = extract_maya_project(window_title)
    elif 'substance' in exe_lower:
        project = extract_substance_project(window_title)
    else:
        project = extract_general_project(window_title)
        
    # Clean up project name (strip leading/trailing asterisks, brackets, and whitespace)
    project = project.strip('* \t\r\n[]()')
    
    # Consolidate unsaved/untitled documents into a single unified label
    proj_lower = project.lower()
    if not project or any(word in proj_lower for word in ("unsaved", "untitled", "new project", "unknown project", "general/idle")):
        return "Unsaved"
        
    return project

def migrate_unsaved_records(conn):
    """Migrate any existing database records where the project name parses to 'Unsaved' to have an empty window_title."""
    cursor = conn.execute("SELECT id, date, exe_name, window_title, duration_seconds FROM app_usage")
    rows = cursor.fetchall()
    
    needs_migration = False
    for row in rows:
        exe = row['exe_name']
        title = row['window_title']
        if title != "":
            if extract_project_name(exe, title) == "Unsaved":
                needs_migration = True
                break
                
    if not needs_migration:
        return
        
    print("[Database] Migrating existing 'Unsaved' window titles to empty strings...")
    aggregated = {}
    for row in rows:
        date = row['date']
        exe = row['exe_name']
        title = row['window_title']
        dur = row['duration_seconds']
        
        if extract_project_name(exe, title) == "Unsaved":
            new_title = ""
        else:
            new_title = title
            
        key = (date, exe.lower(), new_title)
        if key in aggregated:
            aggregated[key]['duration'] += dur
        else:
            aggregated[key] = {
                'date': date,
                'exe_name': exe,
                'window_title': new_title,
                'duration': dur
            }
            
    conn.execute("DELETE FROM app_usage")
    conn.executemany("""
        INSERT INTO app_usage (date, exe_name, window_title, duration_seconds)
        VALUES (?, ?, ?, ?)
    """, [(item['date'], item['exe_name'], item['window_title'], item['duration']) for item in aggregated.values()])
    print(f"[Database] Migration complete. Consolidated into {len(aggregated)} rows.")

def cleanup_anomalous_durations(conn):
    """
    Clean up any corrupt / multi-day jump records where a single row or day exceeded 24 hours (86,400s).
    Replaces sleep/unattended time jumps with a baseline sample (30s) so screen time resets properly.
    """
    try:
        # 1. Check for individual rows exceeding 24 hours
        rows = conn.execute("SELECT id, date, exe_name, duration_seconds FROM app_usage WHERE duration_seconds > 86400").fetchall()
        if rows:
            print(f"[Database] Found {len(rows)} anomalous records exceeding 24 hours. Repairing...")
            for r in rows:
                conn.execute("UPDATE app_usage SET duration_seconds = 30 WHERE id = ?", (r['id'],))
            print("[Database] Anomalous records successfully repaired.")
            
        # 2. Check for dates where the daily sum exceeds 24 hours (86,400s)
        date_sums = conn.execute("""
            SELECT date, SUM(duration_seconds) as total 
            FROM app_usage 
            GROUP BY date 
            HAVING total > 86400
        """).fetchall()
        
        if date_sums:
            for d in date_sums:
                date_val = d['date']
                total_val = d['total']
                ratio = 86400.0 / total_val
                print(f"[Database] Day {date_val} sum {total_val}s exceeds 24h. Scaling rows to fit within 24h...")
                conn.execute("""
                    UPDATE app_usage 
                    SET duration_seconds = MAX(1, CAST(duration_seconds * ? AS INTEGER))
                    WHERE date = ?
                """, (ratio, date_val))
    except Exception as e:
        print(f"[Database] Error running cleanup_anomalous_durations: {e}")

def get_project_breakdown_for_app(db_path, date_str, exe_name, device_filter="all"):
    """Retrieve durations grouped by parsed project/file names for a specific app."""
    conn = get_db_connection(db_path)
    try:
        normalize = _has_remote_usage(conn)
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter, date_str=date_str)
        target_key = canonical_app_name(exe_name, normalize).lower()

        project_durations = {}
        for row in rows:
            row_key = canonical_app_name(row['exe_name'], normalize).lower()
            if row_key != target_key:
                continue
            title = row['window_title']
            dur = row['duration_seconds']
            project = extract_project_name(row['exe_name'], title)
            if project == "Unsaved":
                continue
            project_durations[project] = project_durations.get(project, 0) + dur

        result = [{'project_name': p, 'duration': d} for p, d in project_durations.items()]
        result.sort(key=lambda x: x['duration'], reverse=True)
        return result
    finally:
        conn.close()

def get_merged_app_categories(db_path, device_filter="all"):
    """Return {lowercase_app_name: category} combining local and synced remote apps."""
    conn = get_db_connection(db_path)
    try:
        normalize = _has_remote_usage(conn)
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter)
        merged = {}
        for row in rows:
            key = canonical_app_name(row['exe_name'], normalize).lower()
            if key not in merged:
                merged[key] = row['category']
        # Also include local categories with no usage yet
        for r in conn.execute("SELECT exe_name, category FROM app_categories").fetchall():
            key = canonical_app_name(r['exe_name'], normalize).lower()
            merged.setdefault(key, r['category'])
        return merged
    finally:
        conn.close()

def get_merged_track_details_map(db_path, device_filter="all"):
    """Return {lowercase_app_name: bool} combining local and synced remote track_details flags."""
    conn = get_db_connection(db_path)
    try:
        normalize = _has_remote_usage(conn)
        rows = _fetch_merged_usage_rows(conn, device_filter=device_filter)
        merged = {}
        for row in rows:
            key = canonical_app_name(row['exe_name'], normalize).lower()
            if row['track_details']:
                merged[key] = True
            else:
                merged.setdefault(key, False)
        for r in conn.execute("SELECT exe_name, track_details FROM app_categories").fetchall():
            key = canonical_app_name(r['exe_name'], normalize).lower()
            if r['track_details']:
                merged[key] = True
            else:
                merged.setdefault(key, False)
        return merged
    finally:
        conn.close()

def export_local_snapshot(db_path, device_info):
    """Export local categorized usage records into a JSON-serializable snapshot dict."""
    import datetime
    conn = get_db_connection(db_path)
    try:
        rows = conn.execute("""
            SELECT u.date, u.exe_name, u.window_title, c.category,
                   COALESCE(c.track_details, 0) as track_details, u.duration_seconds
            FROM app_usage u
            JOIN app_categories c ON LOWER(u.exe_name) = LOWER(c.exe_name)
            WHERE c.category IN ('Productivity', 'Entertainment', 'Distraction')
        """).fetchall()
        return {
            "schema_version": 1,
            "device_id": device_info["device_id"],
            "device_name": device_info["device_name"],
            "platform": device_info["platform"],
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "usage": [dict(r) for r in rows],
        }
    finally:
        conn.close()

def import_remote_snapshots(db_path, snapshots):
    """Replace remote_usage cache with downloaded snapshots from other devices."""
    conn = get_db_connection(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM remote_usage")
            records = []
            for snap in snapshots:
                dev_id = snap.get("device_id")
                plat = snap.get("platform", "unknown")
                dev_name = snap.get("device_name", dev_id or "remote")
                if not dev_id:
                    continue
                for item in snap.get("usage", []):
                    dur = int(item.get("duration_seconds", 0))
                    if dur <= 0:
                        continue
                    records.append((
                        dev_id,
                        plat,
                        dev_name,
                        item["date"],
                        item["exe_name"],
                        item.get("window_title", ""),
                        item.get("category", "Uncategorized"),
                        int(bool(item.get("track_details", 0))),
                        dur,
                    ))
            if records:
                conn.executemany("""
                    INSERT INTO remote_usage
                        (device_id, platform, device_name, date, exe_name, window_title, category, track_details, duration_seconds)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(device_id, date, exe_name, window_title)
                    DO UPDATE SET
                        duration_seconds = excluded.duration_seconds,
                        category = excluded.category,
                        track_details = excluded.track_details
                """, records)
    finally:
        conn.close()
