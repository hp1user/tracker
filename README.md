# ⏱️ Time Tracker (v1.0.7)

A premium, local-only, and privacy-first time tracking application for **Windows** and **macOS**. It runs quietly in the system tray / menu bar, monitors active applications, filters out system idle time, and presents detailed productivity metrics in a sleek, lag-free dark mode dashboard.

---

## ✨ Key Features

* **🤫 Quiet System Tray Startup**: Launches directly to the system tray on boot, running silently in the background without stealing window focus.
* **⚡ Lag-Free CustomTkinter UI**: Uses hybrid native `tkinter` components to ensure buttery-smooth window resizing without layout lag.
* **📁 Detail Project Tracking**: Deep window-title parsing for creative/dev software (**Unity**, **Blender**, **Maya**, **Substance Painter/Designer**). Click to expand apps in the dashboard to see your exact file/project name breakdowns in a nested tree view.
* **📊 Integrated Analytics & Trends**: Includes a category donut chart (Productivity, Entertainment, Distraction, and Uncategorized) and a weekly screen time bar chart directly in the merged History dashboard.
* **🌐 Browser Highlights**: Automatically parses browser tabs to extract active durations on key platforms like **GitHub**, **YouTube**, **Stack Overflow**, **Reddit**, **ChatGPT**, **Google Search**, and **Gmail**.
* **🚀 Run on Startup / Login**: Toggle automatic startup on boot directly in settings (uses Windows user registry hooks via `winreg` with no Administrator privileges, or a macOS `LaunchAgent` plist).
* **📦 Database Relocation & Migration**: Change your tracking database location at any time. The app safely pauses background tracking, copies the SQLite file to preservation, updates app settings, and resumes automatically.
* **☁️ Optional Google Drive Cloud Sync**: Connect your own Google account in **Settings** to sync usage hourly (plus on **Sync & Refresh** and **Quit**) into your personal `LocalTimeTracker/` Drive folder and combine Windows + macOS time in one dashboard.
* **🔒 Privacy-First**: Zero tracking telemetry. All local metrics stay in SQLite (`tracker.db`), and optional cloud sync goes only to your own Google Drive using `drive.file` scope.

### v1.0.7 Updates

* **macOS Support & App Bundle**: Full macOS tracking (`AppKit`/`Quartz`), menu bar helper subprocess, `LaunchAgent` auto-start, and standalone `TimeTracker.app` bundle (`build_mac.sh`).
* **Google Drive Cloud Sync**: Per-user OAuth2 PKCE login with a first-time browser setup guide, custom device naming, hourly background sync, and a sidebar **All Devices / per-device** filter that merges cross-platform apps (e.g., `blender.exe` + `blender`).

### v1.0.6 Updates

* **Preserved Scroll Position**: Automatic 5-second dashboard refreshes no longer return users to the top of History & Reports, App Breakdown, or Browser Highlights.
* **Improved Weekly Chart Labels**: Compact, staggered duration labels reduce overlap on narrow screens.
* **Matching Application Icon**: The executable, taskbar, window, and system tray now use the same app icon.

---

## 📂 Project Structure

```text
tracker/
├── requirements.txt   # Pip package dependencies (Windows & macOS markers)
├── main.py            # Application coordinator & system tray / menu bar launcher
├── platform_utils.py  # Cross-platform OS hooks (Windows Win32 & macOS AppKit/Quartz)
├── ui.py              # CTk Dashboard & Pop-up Calendar Modals
├── tracker.py         # Active foreground window and idle monitoring engine
├── tray.py            # System tray (Windows) & menu bar helper (macOS)
├── database.py        # SQLite schema, migrations, and aggregation queries
├── cloud_sync.py      # Google Drive OAuth2 PKCE + hourly multi-device sync
├── TimeTracker.spec   # PyInstaller spec for TimeTracker.exe & TimeTracker.app
├── run_mac.sh         # macOS development launcher
└── build_mac.sh       # macOS standalone .app builder
```

---

## 🚀 Setup & Installation

### 1. Prerequisites
Ensure you have [Python 3.10+](https://www.python.org/downloads/) (or Python 3.9+ on macOS) installed.

### 2. Install Dependencies
Clone this repository, open your terminal/PowerShell in the project folder, and run:

**Windows (PowerShell):**
```powershell
python -m pip install -r requirements.txt
```

**macOS (Terminal):**
```zsh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

### 3. Run the Application
**Windows:**
```powershell
python main.py
```
*(To run it silently without leaving a command prompt open, run `pythonw main.py` instead).*

**macOS:**
```zsh
./run_mac.sh
```
*(Or `.venv/bin/python main.py` directly. Note: macOS builds require Python with **Tcl/Tk 8.6+** or **9.0+**—avoid Apple's deprecated system Tk 8.5.9).*

---

## 🍎 How to Use on macOS

1. **Launch & Menu Bar**: Open `TimeTracker.app` (from **Applications** or Spotlight). The app runs quietly in the top-right **macOS Menu Bar**—click the icon and choose **Open Dashboard**.
2. **Add Apps to Track**: Open the apps you want to track (e.g., `blender`, `unity`, `opera gx`), go to the **Add Apps** tab, select them from the dropdown, and assign a category (**Productivity**, **Entertainment**, or **Distraction**).
3. **Track Project Names**: In **Add Apps**, scroll down to **App Categories Settings** and check **Track Details** on apps like Blender or Unity.
4. **Enable Window Titles & Browser Highlights**: Go to **System Settings → Privacy & Security → Screen Recording** and enable **TimeTracker**. Without this permission, macOS still records total app time, but hides window titles (so project names and Browser Highlights won't populate).
5. **Run at Login**: Toggle **Run at macOS Login** in **Settings** to create a `LaunchAgent` at `~/Library/LaunchAgents/com.wofstudioz.timetracker.plist`.

---

## 💻 Standalone Compilation

### Windows (`.exe`)
1. Install PyInstaller:
   ```powershell
   python -m pip install pyinstaller
   ```
2. Build the executable:
   ```powershell
   python -m PyInstaller TimeTracker.spec
   ```
3. Locate the output file in:
   📁 `dist/TimeTracker.exe`

### macOS (`.app`)
1. Build the standalone macOS app bundle:
   ```zsh
   ./build_mac.sh
   ```
2. Locate the output bundle in:
   📁 `dist/TimeTracker.app` (drag it to `/Applications` to install).
3. **For GitHub Releases**: A `.app` on macOS is a folder bundle, so zip it before uploading as a release asset:
   ```zsh
   ditto -c -k --sequesterRsrc --keepParent dist/TimeTracker.app TimeTracker-macOS.zip
   ```
   Then upload `TimeTracker-macOS.zip` alongside `TimeTracker.exe` on GitHub Releases.

---

## 📖 Developer Documentation

For the complete technical manual, including full code architecture details and code copies for each file, check out:
📄 **[project_info.md](project_info.md)**

---

## 🛡️ License

This project is open-source and free to use. Built by **WofstudioZ**.
