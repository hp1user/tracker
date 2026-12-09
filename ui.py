import datetime
import os
import shutil
import json
import threading
import tkinter as tk
import calendar
import sys
import customtkinter as ctk
import database
import cloud_sync
import psutil
from PIL import ImageTk
from tray import create_tray_icon_image
from platform_utils import (
    get_open_window_exes,
    get_startup_label,
    is_startup_enabled,
    set_startup_enabled,
    get_config_path,
)

# Configure customtkinter colors and themes
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# Tcl/Tk 9.0 returns "" instead of "none" for an empty Menu's "end" index,
# which breaks CTkOptionMenu/DropdownMenu initialization in tkinter.Menu.index().
if tk.TkVersion >= 9.0:
    def _tk9_menu_index(self, index):
        i = self.tk.call(self._w, "index", index)
        if i in ("none", ""):
            return None
        return self.tk.getint(i)

    tk.Menu.index = _tk9_menu_index

# Modern Premium Theme Color Palette (Zinc & Violet Theme)
THEME = {
    'bg_main': '#121214',        # Dark neutral grey (Zinc-950)
    'bg_sidebar': '#18181b',     # Slightly lighter dark grey (Zinc-900)
    'bg_card': '#1c1c1e',        # Card/Panel background (Zinc-850)
    'border_subtle': '#27272a',  # Zinc-800 borders
    'accent': '#7963d2',         # Softer desaturated Violet accent
    'accent_hover': '#634eb7',   # Softer desaturated Violet hover
    'text_primary': '#f4f4f5',   # Zinc-100 high-contrast text
    'text_secondary': '#a1a1aa', # Zinc-400 muted text
    'text_muted': '#71717a',     # Zinc-500 dark muted text
    
    # Dropdown / OptionMenu / Button colors
    'btn_bg': '#27272a',
    'btn_hover': '#3f3f46',
    'btn_border': '#3f3f46'
}

# Category Colors & Emoticons for UI headers (Modern flat shades)
CATEGORY_COLORS = {
    'Productivity': '#10b981',    # Emerald Green
    'Entertainment': '#3b82f6',   # Sky Blue
    'Distraction': '#f43f5e',     # Rose/Red
    'Untracked': '#52525b',       # Muted Zinc-600
    'Uncategorized': '#71717a'    # Zinc-500
}

CATEGORY_ICONS = {
    'Productivity': '🟢',
    'Entertainment': '🔵',
    'Distraction': '🔴',
    'Untracked': '🚫',
    'Uncategorized': '⚫'
}

def format_duration(seconds):
    """Format duration in seconds to a human-readable string (e.g., 2h 15m or 45s)."""
    if seconds <= 0:
        return "0s"
    
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    
    parts = []
    if hours > 0:
        parts.append(f"{hours}h")
    if minutes > 0:
        parts.append(f"{minutes}m")
    if secs > 0 or not parts:
        parts.append(f"{secs}s")
        
    return " ".join(parts)

# get_open_window_exes is imported from platform_utils

class ProjectSubRow(tk.Frame):
    """Custom compact row displaying a nested project's duration. Inherits from tk.Frame for speed."""
    def __init__(self, master, project_name, duration, parent_duration, category, is_last=False, bg_color=None):
        bg_color = bg_color or THEME['bg_card']
        super().__init__(master, bg=bg_color)
        
        percentage_parent = (duration / parent_duration) * 100 if parent_duration > 0 else 0
        bar_value = duration / parent_duration if parent_duration > 0 else 0
        
        # Indent icon or symbol
        indent_char = " └─" if is_last else " ├─"
        self.arrow_label = ctk.CTkLabel(
            self,
            text=indent_char,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            fg_color=bg_color,
            text_color=THEME['text_muted'],
            width=20
        )
        self.arrow_label.pack(side="left", padx=(5, 2))
        
        self.name_label = ctk.CTkLabel(
            self, 
            text=project_name, 
            font=ctk.CTkFont(family="Segoe UI", size=11),
            anchor="w",
            fg_color=bg_color,
            text_color=THEME['text_primary']
        )
        self.name_label.pack(side="left", padx=2, fill="x", expand=True)
        
        bar_color = CATEGORY_COLORS.get(category, '#71717a')
        self.progress_bar = ctk.CTkProgressBar(
            self, 
            orientation="horizontal", 
            width=80, 
            height=4, 
            fg_color=THEME['bg_main'], 
            progress_color=bar_color
        )
        self.progress_bar.set(bar_value)
        self.progress_bar.pack(side="left", padx=5)
        
        info_text = f"{percentage_parent:.0f}% ({format_duration(duration)})"
        self.info_label = ctk.CTkLabel(
            self, 
            text=info_text, 
            font=ctk.CTkFont(family="Segoe UI", size=10),
            anchor="e",
            width=80,
            fg_color=bg_color,
            text_color=THEME['text_secondary']
        )
        self.info_label.pack(side="right", padx=(5, 5))

class AppRow(tk.Frame):
    """Custom compact row displaying application usage. Inherits from tk.Frame for maximum resize performance."""
    def __init__(self, master, exe_name, duration, total_duration, max_duration, category, db_path=None, date_str=None, bg_color=None, dashboard=None, is_expandable=False):
        bg_color = bg_color or THEME['bg_card']
        super().__init__(master, bg=bg_color)
        
        self.exe_name = exe_name
        self.duration = duration
        self.category = category
        self.db_path = db_path
        self.date_str = date_str
        self.bg_color = bg_color
        self.dashboard = dashboard
        self.is_expandable = is_expandable
        self.is_expanded = False
        
        percentage_total = (duration / total_duration) * 100 if total_duration > 0 else 0
        bar_value = duration / max_duration if max_duration > 0 else 0
        bar_color = CATEGORY_COLORS.get(category, '#71717a')
        
        # Display name prepended with chevron arrow if expandable
        display_name = f"▶  {exe_name}" if self.is_expandable else exe_name
        
        # Create a container frame for header to separate it from the sub-frame grid
        self.main_row = tk.Frame(self, bg=bg_color)
        self.main_row.pack(fill="x", expand=True)
        
        # Name label - takes remaining space, allows resizing
        self.name_label = ctk.CTkLabel(
            self.main_row, 
            text=display_name, 
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            anchor="w",
            fg_color=bg_color,
            text_color=THEME['text_primary']
        )
        self.name_label.pack(side="left", padx=(5, 5), fill="x", expand=True)
        
        # Progress Bar - Set to fixed width to avoid Tkinter canvas redrawing lag during window resizes
        self.progress_bar = ctk.CTkProgressBar(
            self.main_row, 
            orientation="horizontal", 
            width=110, 
            height=8, 
            fg_color=THEME['bg_main'], 
            progress_color=bar_color
        )
        self.progress_bar.set(bar_value)
        self.progress_bar.pack(side="left", padx=5)
        
        # Info Label (compact percentage + duration)
        info_text = f"{percentage_total:.0f}% ({format_duration(duration)})"
        self.info_label = ctk.CTkLabel(
            self.main_row, 
            text=info_text, 
            font=ctk.CTkFont(family="Segoe UI", size=10),
            anchor="e",
            width=70,
            fg_color=bg_color,
            text_color=THEME['text_secondary']
        )
        self.info_label.pack(side="right", padx=(5, 5))
        
        # Sub-frame container for project details list
        self.sub_frame = tk.Frame(self, bg=bg_color)
        
        if self.is_expandable:
            # Bind hover and click events
            self.main_row.configure(cursor="hand2")
            self.name_label.configure(cursor="hand2")
            
            self.main_row.bind("<Button-1>", lambda e: self.toggle_expand())
            self.name_label.bind("<Button-1>", lambda e: self.toggle_expand())
            
            def on_enter(e):
                self.main_row.configure(bg=THEME['btn_hover'])
                self.name_label.configure(fg_color=THEME['btn_hover'])
                self.info_label.configure(fg_color=THEME['btn_hover'])
            def on_leave(e):
                self.main_row.configure(bg=bg_color)
                self.name_label.configure(fg_color=bg_color)
                self.info_label.configure(fg_color=bg_color)
                
            self.main_row.bind("<Enter>", on_enter)
            self.main_row.bind("<Leave>", on_leave)
            self.name_label.bind("<Enter>", on_enter)
            self.name_label.bind("<Leave>", on_leave)

    def toggle_expand(self):
        """Toggle project details expansion and update arrow indicator."""
        self.is_expanded = not self.is_expanded
        
        if self.dashboard:
            if self.is_expanded:
                self.dashboard.expanded_apps.add(self.exe_name.lower())
            else:
                self.dashboard.expanded_apps.discard(self.exe_name.lower())
                
        if self.is_expanded:
            self.name_label.configure(text=f"▼  {self.exe_name}")
            self.load_sub_projects()
        else:
            self.name_label.configure(text=f"▶  {self.exe_name}")
            self.sub_frame.pack_forget()

    def load_sub_projects(self):
        """Query and populate sub-project rows dynamically."""
        for widget in self.sub_frame.winfo_children():
            widget.destroy()
            
        device_filter = getattr(self.dashboard, "device_filter", "all") if self.dashboard else "all"
        projects = database.get_project_breakdown_for_app(self.db_path, self.date_str, self.exe_name, device_filter=device_filter)
        if projects:
            for idx, proj in enumerate(projects):
                is_last = (idx == len(projects) - 1)
                sub_row = ProjectSubRow(
                    self.sub_frame,
                    project_name=proj['project_name'],
                    duration=proj['duration'],
                    parent_duration=self.duration,
                    category=self.category,
                    is_last=is_last,
                    bg_color=self.bg_color
                )
                sub_row.pack(fill="x", padx=(15, 0), pady=2)
                
            self.sub_frame.pack(fill="x", padx=0, pady=(2, 4))
        else:
            lbl = ctk.CTkLabel(
                self.sub_frame,
                text="   No project details found",
                font=ctk.CTkFont(family="Segoe UI", size=10, italic=True),
                text_color=THEME['text_muted'],
                anchor="w"
            )
            lbl.pack(fill="x", padx=20, pady=2)
            self.sub_frame.pack(fill="x", padx=0, pady=(2, 4))

class CategorySettingsRow(tk.Frame):
    """Compact card in Settings for mapping an executable name to a category and toggling details tracking. Uses tk.Frame for speed."""
    def __init__(self, master, exe_name, current_category, track_details_enabled, on_change_callback, on_toggle_details_callback):
        super().__init__(master, bg=THEME['bg_card'])
        
        self.exe_name = exe_name
        self.on_change_callback = on_change_callback
        self.on_toggle_details_callback = on_toggle_details_callback
        
        # Application name
        self.name_label = ctk.CTkLabel(
            self, 
            text=exe_name, 
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            anchor="w",
            fg_color=THEME['bg_card'],
            text_color=THEME['text_primary']
        )
        self.name_label.pack(side="left", padx=10, fill="x", expand=True)
        
        # Remove button
        self.remove_btn = ctk.CTkButton(
            self,
            text="Remove",
            command=self._on_remove_click,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            width=65,
            height=28,
            fg_color="#7f1d1d",
            hover_color="#991b1b",
            text_color="#fca5a5"
        )
        self.remove_btn.pack(side="right", padx=10, pady=8)
        
        # Category Selector Dropdown (excludes Uncategorized option as we have dedicated Remove button)
        self.cat_menu = ctk.CTkOptionMenu(
            self,
            values=["Productivity", "Entertainment", "Distraction", "Untracked"],
            command=self._on_changed,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            width=110,
            fg_color=THEME['btn_bg'],
            button_color=THEME['btn_hover'],
            button_hover_color=THEME['text_muted'],
            text_color=THEME['text_primary'],
            dropdown_fg_color=THEME['bg_sidebar'],
            dropdown_text_color=THEME['text_primary'],
            dropdown_hover_color=THEME['btn_hover']
        )
        self.cat_menu.set(current_category)
        self.cat_menu.pack(side="right", padx=5, pady=8)

        # Track Details Checkbox
        self.details_check = ctk.CTkCheckBox(
            self,
            text="Track Details",
            command=self._on_details_toggled,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            checkbox_width=18,
            checkbox_height=18,
            border_width=1,
            fg_color=THEME['accent'],
            hover_color=THEME['accent_hover'],
            text_color=THEME['text_primary']
        )
        if track_details_enabled:
            self.details_check.select()
        else:
            self.details_check.deselect()
        self.details_check.pack(side="right", padx=10, pady=8)

    def _on_changed(self, choice):
        self.on_change_callback(self.exe_name, choice)

    def _on_details_toggled(self):
        enabled = self.details_check.get() == 1
        self.on_toggle_details_callback(self.exe_name, enabled)

    def _on_remove_click(self):
        from tkinter import messagebox
        confirm = messagebox.askyesno(
            "Remove Application",
            f"Are you sure you want to remove '{self.exe_name}' from the tracked applications list?\n\n"
            "This will stop tracking the application and remove it from the dashboard, but all past recorded time will remain in the database.",
            icon="warning"
        )
        if confirm:
            self.on_change_callback(self.exe_name, "Uncategorized")

class WeeklyCalendarWindow(ctk.CTkToplevel):
    """Popup window showing daily totals for the last 7 calendar days."""
    def __init__(self, parent, db_path):
        super().__init__(parent)
        self.db_path = db_path
        
        self.title("Weekly Screen Time Breakdown")
        self.geometry("520x420")
        self.minsize(450, 350)
        self.configure(fg_color=THEME['bg_main'])
        self.after(10, self.lift) # Make sure it focuses on Windows
        
        # Header
        header_lbl = ctk.CTkLabel(
            self,
            text="📅 Weekly Screen Time History",
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
            text_color=THEME['accent'],
            anchor="w"
        )
        header_lbl.pack(fill="x", padx=20, pady=(20, 5))
        
        desc_lbl = ctk.CTkLabel(
            self,
            text="Total active time logged for each of the last 7 days.",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=THEME['text_secondary'],
            anchor="w"
        )
        desc_lbl.pack(fill="x", padx=20, pady=(0, 15))
        
        # Scrollable area
        scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=10, pady=10)
        
        data = database.get_last_7_days_totals(self.db_path)
        
        if data:
            max_duration = max(day['duration'] for day in data)
            total_duration = sum(day['duration'] for day in data)
            
            summary_lbl = ctk.CTkLabel(
                scroll,
                text=f"Total Screen Time (Past 7 Days): {format_duration(total_duration)}",
                font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
                text_color=THEME['text_primary'],
                anchor="w"
            )
            summary_lbl.pack(fill="x", padx=10, pady=(0, 10))
            
            for item in data:
                date_str = item['date']
                dur = item['duration']
                
                dt = datetime.date.fromisoformat(date_str)
                formatted_date = dt.strftime("%A, %b %d")
                
                # Row Container using standard Frame
                row = tk.Frame(scroll, bg=THEME['bg_card'])
                row.pack(fill="x", pady=4, padx=5)
                
                # Date label
                lbl = ctk.CTkLabel(
                    row,
                    text=formatted_date,
                    font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                    anchor="w",
                    width=150,
                    fg_color=THEME['bg_card'],
                    text_color=THEME['text_primary']
                )
                lbl.pack(side="left", padx=10, pady=8)
                
                # Simple relative progress bar
                bar_value = dur / max_duration if max_duration > 0 else 0
                bar = ctk.CTkProgressBar(
                    row,
                    orientation="horizontal",
                    height=8,
                    fg_color=THEME['bg_main'],
                    progress_color=THEME['accent']
                )
                bar.set(bar_value)
                bar.pack(side="left", fill="x", expand=True, padx=10)
                
                # Duration text
                val = ctk.CTkLabel(
                    row,
                    text=format_duration(dur),
                    font=ctk.CTkFont(family="Segoe UI", size=12),
                    anchor="e",
                    width=80,
                    fg_color=THEME['bg_card'],
                    text_color=THEME['text_primary']
                )
                val.pack(side="right", padx=10)
        else:
            no_data = ctk.CTkLabel(
                scroll,
                text="No active tracking records found for the past 7 days.",
                font=ctk.CTkFont(family="Segoe UI", size=13),
                text_color=THEME['text_muted']
            )
            no_data.pack(pady=40)

class LifetimeSummaryWindow(ctk.CTkToplevel):
    """Popup window showing the cumulative all-time app usage totals."""
    def __init__(self, parent, db_path):
        super().__init__(parent)
        self.db_path = db_path

        self.title("All-Time Screen Time Report")
        self.geometry("520x520")
        self.minsize(460, 360)
        self.configure(fg_color=THEME['bg_main'])
        self.after(10, self.lift)

        header_lbl = ctk.CTkLabel(
            self,
            text="📊 All-Time Screen Time Report",
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
            text_color=THEME['accent'],
            anchor="w"
        )
        header_lbl.pack(fill="x", padx=20, pady=(20, 5))

        total_seconds = database.get_all_time_total(self.db_path)
        total_lbl = ctk.CTkLabel(
            self,
            text=f"Total Recorded Time: {format_duration(total_seconds)}",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            text_color=THEME['text_primary'],
            anchor="w"
        )
        total_lbl.pack(fill="x", padx=20, pady=(0, 15))

        scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=10, pady=10)

        apps = database.get_all_time_breakdown(self.db_path)
        if apps:
            max_duration = apps[0]['duration']
            for app in apps:
                row = tk.Frame(scroll, bg=THEME['bg_card'])
                row.pack(fill="x", padx=5, pady=4)

                name_lbl = ctk.CTkLabel(
                    row,
                    text=app['exe_name'],
                    font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                    anchor="w",
                    width=180,
                    fg_color=THEME['bg_card'],
                    text_color=THEME['text_primary']
                )
                name_lbl.pack(side="left", padx=10, pady=8)

                bar_value = app['duration'] / max_duration if max_duration > 0 else 0
                bar = ctk.CTkProgressBar(
                    row,
                    orientation="horizontal",
                    height=8,
                    fg_color=THEME['bg_main'],
                    progress_color=THEME['accent']
                )
                bar.set(bar_value)
                bar.pack(side="left", fill="x", expand=True, padx=10)

                val = ctk.CTkLabel(
                    row,
                    text=format_duration(app['duration']),
                    font=ctk.CTkFont(family="Segoe UI", size=11),
                    anchor="e",
                    width=100,
                    fg_color=THEME['bg_card'],
                    text_color=THEME['text_primary']
                )
                val.pack(side="right", padx=10)
        else:
            no_data = ctk.CTkLabel(
                scroll,
                text="No recorded application activity found yet.",
                font=ctk.CTkFont(family="Segoe UI", size=13),
                text_color=THEME['text_muted']
            )
            no_data.pack(pady=40)

class MonthlyCalendarWindow(ctk.CTkToplevel):
    """Popup window showing an interactive monthly grid of logged screen times."""
    def __init__(self, parent, db_path):
        super().__init__(parent)
        self.db_path = db_path
        
        # Load current month
        today = datetime.date.today()
        self.year = today.year
        self.month = today.month
        
        self.title("Monthly Screen Time Calendar")
        self.geometry("680x560")
        self.minsize(600, 480)
        self.configure(fg_color=THEME['bg_main'])
        self.after(10, self.lift)
        
        # Header Controls Frame
        self.header_frame = tk.Frame(self, bg=THEME['bg_main'])
        self.header_frame.pack(fill="x", padx=20, pady=(20, 5))
        
        # Month Navigation Title
        self.month_title_label = ctk.CTkLabel(
            self.header_frame,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
            text_color=THEME['accent'],
            anchor="w"
        )
        self.month_title_label.pack(side="left", fill="x", expand=True)
        
        # Next month button
        btn_next = ctk.CTkButton(
            self.header_frame,
            text=">",
            command=self._next_month,
            width=32,
            height=32,
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            fg_color=THEME['btn_bg'],
            hover_color=THEME['btn_hover'],
            text_color=THEME['text_primary']
        )
        btn_next.pack(side="right", padx=3)
        
        # Back month button
        btn_prev = ctk.CTkButton(
            self.header_frame,
            text="<",
            command=self._prev_month,
            width=32,
            height=32,
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            fg_color=THEME['btn_bg'],
            hover_color=THEME['btn_hover'],
            text_color=THEME['text_primary']
        )
        btn_prev.pack(side="right", padx=3)
        
        desc_lbl = ctk.CTkLabel(
            self,
            text="Color highlights represent daily active time (Dark Purple for light, Bright Violet for heavy usage).",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=THEME['text_secondary'],
            anchor="w"
        )
        desc_lbl.pack(fill="x", padx=20, pady=(0, 15))
        
        # Main Calendar Grid Container Frame
        self.grid_container = tk.Frame(self, bg=THEME['bg_main'])
        self.grid_container.pack(fill="both", expand=True, padx=15, pady=5)
        
        self.draw_calendar()

    def _prev_month(self):
        self.month -= 1
        if self.month < 1:
            self.month = 12
            self.year -= 1
        self.draw_calendar()

    def _next_month(self):
        self.month += 1
        if self.month > 12:
            self.month = 1
            self.year += 1
        self.draw_calendar()

    def draw_calendar(self):
        """Draw the actual monthly grid cells and query screen times."""
        month_name = calendar.month_name[self.month]
        self.month_title_label.configure(text=f"📅 {month_name} {self.year}")
        
        for widget in self.grid_container.winfo_children():
            widget.destroy()
            
        for col in range(7):
            self.grid_container.grid_columnconfigure(col, weight=1)
            
        days_of_week = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        for col, day_name in enumerate(days_of_week):
            lbl = ctk.CTkLabel(
                self.grid_container, 
                text=day_name, 
                font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), 
                text_color=THEME['text_secondary']
            )
            lbl.grid(row=0, column=col, padx=4, pady=6, sticky="ew")
            
        totals = database.get_daily_totals_for_month(self.db_path, self.year, self.month)
        cal_matrix = calendar.monthcalendar(self.year, self.month)
        
        for r in range(len(cal_matrix) + 1):
            self.grid_container.grid_rowconfigure(r, weight=1)
            
        for r_idx, week in enumerate(cal_matrix):
            for c_idx, day in enumerate(week):
                if day == 0:
                    cell = tk.Frame(self.grid_container, bg=THEME['bg_main'])
                    cell.grid(row=r_idx+1, column=c_idx, padx=4, pady=4, sticky="nsew")
                    continue
                    
                date_str = f"{self.year:04d}-{self.month:02d}-{day:02d}"
                duration = totals.get(date_str, 0)
                
                if duration == 0:
                    bg_color = THEME['bg_card']
                    text_color = THEME['text_muted']
                elif duration < 7200:
                    bg_color = "#2c1c5c"   # Dark desaturated purple
                    text_color = "#ddd6fe"  # Violet-200
                elif duration < 18000:
                    bg_color = "#5b49b0"   # Medium desaturated purple
                    text_color = "#f5f3ff"  # Violet-50
                else:
                    bg_color = THEME['accent']   # Softer desaturated Violet accent (#7963d2)
                    text_color = "#ffffff"  # Pure white
                    
                cell = tk.Frame(self.grid_container, bg=bg_color, borderwidth=1, relief="flat", highlightbackground=THEME['border_subtle'], highlightthickness=1)
                cell.grid(row=r_idx+1, column=c_idx, padx=4, pady=4, sticky="nsew")
                
                day_lbl = ctk.CTkLabel(
                    cell, 
                    text=str(day), 
                    font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), 
                    text_color=text_color, 
                    fg_color=bg_color
                )
                day_lbl.pack(anchor="nw", padx=6, pady=4)
                
                if duration > 0:
                    dur_lbl = ctk.CTkLabel(
                        cell, 
                        text=format_duration(duration), 
                        font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), 
                        text_color=text_color, 
                        fg_color=bg_color
                    )
                    dur_lbl.pack(anchor="se", padx=6, pady=(5, 4))

class DonutChart(tk.Canvas):
    """A native Tkinter Canvas widget that draws a premium, beautiful donut chart for categories."""
    def __init__(self, master, data, colors, **kwargs):
        # Default canvas settings to match the dark aesthetic
        kwargs.setdefault('bg', THEME['bg_card'])
        kwargs.setdefault('highlightthickness', 0)
        super().__init__(master, **kwargs)
        self.data = data # Dictionary: {category: seconds}
        self.colors = colors # Dictionary: {category: hex_color}
        self.bind("<Configure>", self.on_resize)
        
    def on_resize(self, event):
        self.draw()
        
    def draw(self):
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 10 or h < 10:
            return
            
        cx = w / 2
        cy = h / 2
        radius = min(w, h) * 0.4
        inner_radius = radius * 0.6
        
        # Calculate total duration
        total = sum(self.data.values())
        
        if total == 0:
            # Draw an empty slate grey ring if no data is tracked
            self.create_oval(cx - radius, cy - radius, cx + radius, cy + radius, fill=THEME['border_subtle'], outline="")
            self.create_oval(cx - inner_radius, cy - inner_radius, cx + inner_radius, cy + inner_radius, fill=THEME['bg_card'], outline="")
            self.create_text(cx, cy, text="No Tracking\nData", font=("Segoe UI", 12, "bold"), fill=THEME['text_secondary'], justify="center")
            return
            
        start_angle = 90
        # Draw arcs for each category
        for cat, value in self.data.items():
            if value <= 0:
                continue
            extent = (value / total) * 360
            color = self.colors.get(cat, THEME['text_muted'])
            # create_arc draws slice
            self.create_arc(cx - radius, cy - radius, cx + radius, cy + radius,
                             start=start_angle, extent=extent, fill=color, outline="", style="pieslice")
            start_angle += extent
            
        # Draw center circle to hollow out the pie chart into a donut
        self.create_oval(cx - inner_radius, cy - inner_radius, cx + inner_radius, cy + inner_radius, fill=THEME['bg_card'], outline="")
        
        # Draw center text (Total screen time)
        total_str = format_duration(total)
        self.create_text(cx, cy - 8, text="TOTAL TIME", font=("Segoe UI", 8, "bold"), fill=THEME['text_secondary'])
        self.create_text(cx, cy + 10, text=total_str, font=("Segoe UI", 14, "bold"), fill=THEME['text_primary'])

class BarChart(tk.Canvas):
    """A native Tkinter Canvas widget that draws a clean weekly bar chart."""
    def __init__(self, master, data, bar_color=None, **kwargs):
        bar_color = bar_color or THEME['accent']
        kwargs.setdefault('bg', THEME['bg_card'])
        kwargs.setdefault('highlightthickness', 0)
        super().__init__(master, **kwargs)
        self.data = data # List of dicts: [{'date': 'YYYY-MM-DD', 'duration': seconds}]
        self.bar_color = bar_color
        self.bind("<Configure>", self.on_resize)
        
    def on_resize(self, event):
        self.draw()
        
    def draw(self):
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 20 or h < 20:
            return
            
        padding_top = 52
        padding_bottom = 30
        padding_left = 22
        padding_right = 22
        
        plot_w = w - padding_left - padding_right
        plot_h = h - padding_top - padding_bottom
        
        if not self.data:
            self.create_text(w / 2, h / 2, text="No weekly data available yet.", font=("Segoe UI", 12, "bold"), fill=THEME['text_muted'])
            return
            
        max_duration = max(day['duration'] for day in self.data)
        if max_duration <= 0:
            max_duration = 3600 # Fallback 1 hour limit to avoid divide by zero
            
        num_bars = len(self.data)
        bar_gap = 8
        total_gaps_w = bar_gap * (num_bars - 1)
        bar_w = (plot_w - total_gaps_w) / num_bars
        if bar_w < 5:
            bar_w = 5
            
        for i, item in enumerate(self.data):
            date_str = item['date']
            dur = item['duration']
            
            # Format label: day name
            try:
                dt = datetime.date.fromisoformat(date_str)
                day_label = dt.strftime("%a") # e.g. "Mon"
            except Exception:
                day_label = date_str[-5:] # fallback to MM-DD
                
            # Calculate coordinates
            bx1 = padding_left + i * (bar_w + bar_gap)
            bx2 = bx1 + bar_w
            
            # Calculate height scale
            bar_h = (dur / max_duration) * plot_h
            by1 = h - padding_bottom - bar_h
            by2 = h - padding_bottom
            
            # Draw bar
            self.create_rectangle(bx1, by1, bx2, by2, fill=self.bar_color, outline="", width=0)
            
            # Top duration label: keep chart labels compact and alternate their height
            hours, remainder = divmod(dur, 3600)
            minutes = remainder // 60
            if hours:
                dur_str = f"{hours}h {minutes}m" if minutes else f"{hours}h"
            elif minutes:
                dur_str = f"{minutes}m"
            else:
                dur_str = f"{dur}s"

            label_y = by1 - 16
            if i % 2:
                label_y -= 18
            label_y = max(padding_top - 10, label_y)
            self.create_text((bx1 + bx2) / 2, label_y, text=dur_str, font=("Segoe UI", 8, "bold"), fill=THEME['text_primary'])
            
            # Bottom day label
            self.create_text((bx1 + bx2) / 2, h - 15, text=day_label, font=("Segoe UI", 10, "bold"), fill=THEME['text_secondary'])
            
        # Draw bottom baseline
        self.create_line(padding_left, h - padding_bottom, w - padding_right, h - padding_bottom, fill=THEME['border_subtle'], width=2)

class TrackerDashboard(ctk.CTk):
    def __init__(self, db_path, tracker=None, on_notify=None):
        super().__init__()
        self.db_path = db_path
        self.tracker = tracker
        self.on_notify = on_notify
        
        # Goals tracking state
        self.fired_alerts = set()
        self.last_alert_date = datetime.date.today().isoformat()
        
        # Expanded apps state for dropdown memory
        self.expanded_apps = set()

        # Cross-device filter ('all', 'local', or remote device_id) & sync state
        self.device_filter = "all"
        self.device_filter_map = {"All Devices": "all"}
        self._sync_in_progress = False
        
        # Window setup
        self.title("WofstudioZ Time Tracker")
        self.geometry("950x650")
        self.minsize(850, 550)
        self.configure(fg_color=THEME['bg_main'])
        
        # Set both taskbar and window icons from the packaged application icon
        try:
            if sys.platform == "win32":
                icon_base_dir = sys._MEIPASS if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
                icon_ico_path = os.path.join(icon_base_dir, "Assets", "icon.ico")
                if os.path.exists(icon_ico_path):
                    self.iconbitmap(icon_ico_path)

            self.logo_pil = create_tray_icon_image(256, 256)
            self.logo_tk = ImageTk.PhotoImage(self.logo_pil)
            self.iconphoto(True, self.logo_tk)
        except Exception as e:
            print(f"[UI] Error setting window icon: {e}")
        
        # Intercept closing
        self.protocol("WM_DELETE_WINDOW", self.hide_window)
        
        # Grid layout config - sidebar is fixed width (weight=0) to optimize redraw loops!
        self.grid_columnconfigure(0, weight=0)  # Sidebar: Static width
        self.grid_columnconfigure(1, weight=1)  # Main panel: Expands to fill window
        self.grid_rowconfigure(0, weight=1)
        
        self._setup_sidebar()
        self._setup_main_panel()
        
        # Run first refresh and schedule updates
        self.refresh_data()
        self.schedule_refresh()
        self.after(3000, lambda: self.run_update_check(quiet=True))
        self.after(5000, self._schedule_cloud_sync)

    def _setup_sidebar(self):
        """Create left side panel with stats cards."""
        self.sidebar_frame = ctk.CTkFrame(self, width=220, corner_radius=0, fg_color=THEME['bg_sidebar'])
        self.sidebar_frame.grid(row=0, column=0, sticky="nsew")
        self.sidebar_frame.grid_propagate(False) # Prevent grid geometry resizing from collapsing the sidebar
        self.sidebar_frame.grid_rowconfigure(5, weight=1) # Spacer row
        
        # Logo / Title
        try:
            self.sidebar_logo_pil = create_tray_icon_image(32, 32)
            self.sidebar_logo_image = ctk.CTkImage(
                light_image=self.sidebar_logo_pil,
                dark_image=self.sidebar_logo_pil,
                size=(28, 28)
            )
            self.logo_label = ctk.CTkLabel(
                self.sidebar_frame,
                text=" Tracker",
                image=self.sidebar_logo_image,
                compound="left",
                font=ctk.CTkFont(family="Segoe UI", size=22, weight="bold"),
                text_color=THEME['text_primary']
            )
        except Exception as e:
            print(f"[UI] Error creating sidebar logo: {e}")
            self.logo_label = ctk.CTkLabel(
                self.sidebar_frame, 
                text="⏱️ Tracker", 
                font=ctk.CTkFont(family="Segoe UI", size=24, weight="bold"),
                text_color=THEME['accent']
            )
        self.logo_label.grid(row=0, column=0, padx=20, pady=(30, 20), sticky="w")
        
        # Card 1: Today's Time
        self.today_card = ctk.CTkFrame(self.sidebar_frame, fg_color=THEME['bg_card'], corner_radius=8, border_width=1, border_color=THEME['border_subtle'])
        self.today_card.grid(row=1, column=0, padx=15, pady=10, sticky="ew")
        
        self.today_card_title = ctk.CTkLabel(
            self.today_card, 
            text="SCREEN TIME TODAY", 
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=THEME['text_secondary']
        )
        self.today_card_title.pack(padx=15, pady=(10, 2))
        
        self.today_time_label = ctk.CTkLabel(
            self.today_card, 
            text="0h 0m", 
            font=ctk.CTkFont(family="Segoe UI", size=20, weight="bold"),
            text_color=THEME['text_primary']
        )
        self.today_time_label.pack(padx=15, pady=(2, 10))
        
        # Card 2: Daily Average
        self.avg_card = ctk.CTkFrame(self.sidebar_frame, fg_color=THEME['bg_card'], corner_radius=8, border_width=1, border_color=THEME['border_subtle'])
        self.avg_card.grid(row=2, column=0, padx=15, pady=10, sticky="ew")
        
        self.avg_card_title = ctk.CTkLabel(
            self.avg_card, 
            text="DAILY AVERAGE", 
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=THEME['text_secondary']
        )
        self.avg_card_title.pack(padx=15, pady=(10, 2))
        
        self.avg_time_label = ctk.CTkLabel(
            self.avg_card, 
            text="0h 0m", 
            font=ctk.CTkFont(family="Segoe UI", size=20, weight="bold"),
            text_color=THEME['text_primary']
        )
        self.avg_time_label.pack(padx=15, pady=(2, 10))
 
        # Manual Refresh & Cloud Sync Button
        self.refresh_btn = ctk.CTkButton(
            self.sidebar_frame,
            text="Sync & Refresh",
            command=self._manual_sync_and_refresh,
            fg_color=THEME['accent'],
            hover_color=THEME['accent_hover'],
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            height=32
        )
        self.refresh_btn.grid(row=3, column=0, padx=15, pady=(15, 8), sticky="ew")

        # Device Scope Filter (All Devices / This Device / Synced Devices)
        self.device_filter_menu = ctk.CTkOptionMenu(
            self.sidebar_frame,
            values=["All Devices"],
            command=self._on_device_filter_change,
            fg_color=THEME['btn_bg'],
            button_color=THEME['btn_bg'],
            button_hover_color=THEME['btn_hover'],
            dropdown_fg_color=THEME['bg_card'],
            dropdown_hover_color=THEME['btn_hover'],
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            height=28
        )
        self._refresh_device_filter_options()
        self.device_filter_menu.grid(row=4, column=0, padx=15, pady=(0, 10), sticky="ew")

        # Footer
        self.footer_label = ctk.CTkLabel(
            self.sidebar_frame, 
            text="WofstudioZ Time Tracker v1.0.7",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=THEME['text_muted']
        )
        self.footer_label.grid(row=6, column=0, padx=20, pady=20, sticky="s")
 
    def _setup_main_panel(self):
        """Create right side panel with tabs and data lists. Uses tk.Frame for maximum resize performance."""
        self.main_frame = tk.Frame(self, bg=THEME['bg_main'])
        self.main_frame.grid(row=0, column=1, sticky="nsew", padx=2, pady=2)
        
        self.main_frame.grid_columnconfigure(0, weight=1)
        self.main_frame.grid_rowconfigure(1, weight=1)
        
        # View switcher
        self.view_selector = ctk.CTkSegmentedButton(
            self.main_frame,
            values=["App Breakdown", "Browser Highlights", "Add Apps", "History & Reports", "Settings"],
            command=self._switch_view,
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            selected_color=THEME['accent'],
            unselected_color=THEME['bg_card'],
            selected_hover_color=THEME['accent_hover'],
            text_color=THEME['text_primary']
        )
        self.view_selector.set("App Breakdown")
        self.view_selector.grid(row=0, column=0, padx=20, pady=(20, 10), sticky="ew")
        
        # Scrollable container for Apps Breakdown
        self.apps_scroll = ctk.CTkScrollableFrame(self.main_frame, fg_color="transparent")
        self.apps_scroll.grid(row=1, column=0, padx=20, pady=(0, 20), sticky="nsew")
        
        # Scrollable container for Add Apps
        self.add_apps_scroll = ctk.CTkScrollableFrame(self.main_frame, fg_color="transparent")
        
        # Scrollable container for Browser Highlights
        self.browser_scroll = ctk.CTkScrollableFrame(self.main_frame, fg_color="transparent")
        
        # Scrollable container for History & Reports
        self.history_scroll = ctk.CTkScrollableFrame(self.main_frame, fg_color="transparent")
        
        # Scrollable container for Settings panel
        self.settings_scroll = ctk.CTkScrollableFrame(self.main_frame, fg_color="transparent")
        
        # Lists for clean widget recreation
        self.rendered_grid_container = None
        self.rendered_browser_rows = []

    def _switch_view(self, value):
        """Toggle frame visibility based on selected tab."""
        self.apps_scroll.grid_forget()
        self.add_apps_scroll.grid_forget()
        self.browser_scroll.grid_forget()
        self.history_scroll.grid_forget()
        self.settings_scroll.grid_forget()
        
        if value == "App Breakdown":
            self.apps_scroll.grid(row=1, column=0, padx=20, pady=(0, 20), sticky="nsew")
            self.refresh_data()
        elif value == "Browser Highlights":
            self.browser_scroll.grid(row=1, column=0, padx=20, pady=(0, 20), sticky="nsew")
            self.refresh_data()
        elif value == "Add Apps":
            self.add_apps_scroll.grid(row=1, column=0, padx=20, pady=(0, 20), sticky="nsew")
            self.build_add_apps_tab()
        elif value == "History & Reports":
            self.history_scroll.grid(row=1, column=0, padx=20, pady=(0, 20), sticky="nsew")
            self.refresh_data()
        elif value == "Settings":
            self.settings_scroll.grid(row=1, column=0, padx=20, pady=(0, 20), sticky="nsew")
            self.build_settings_tab()

    def build_settings_tab(self):
        """Construct settings menu showing configs, daily goals, and operations."""
        # Clear previous settings widgets
        for widget in self.settings_scroll.winfo_children():
            widget.destroy()
            
        # Section 1: Tracker Settings Header
        title_settings = ctk.CTkLabel(
            self.settings_scroll,
            text="⚙️ Tracker Settings",
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
            anchor="w",
            text_color=THEME['accent']
        )
        title_settings.pack(fill="x", padx=10, pady=(15, 10))
        
        # Refresh Rate Setting Card
        interval_card = ctk.CTkFrame(self.settings_scroll, fg_color=THEME['bg_card'], corner_radius=8)
        interval_card.pack(fill="x", padx=10, pady=5)
        
        interval_info_frame = ctk.CTkFrame(interval_card, fg_color="transparent")
        interval_info_frame.pack(side="left", padx=15, pady=10, fill="x", expand=True)
        
        interval_label = ctk.CTkLabel(
            interval_info_frame,
            text="Refresh Rate",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            anchor="w"
        )
        interval_label.pack(fill="x")
        
        interval_desc = ctk.CTkLabel(
            interval_info_frame,
            text="How often the tracker polls the active window.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=THEME['text_secondary'],
            anchor="w"
        )
        interval_desc.pack(fill="x")
        
        current_val = database.get_setting(self.db_path, "poll_interval", "30")
        current_option = f"{current_val} seconds"
        
        self.interval_menu = ctk.CTkOptionMenu(
            interval_card,
            values=["10 seconds", "30 seconds", "60 seconds"],
            command=self._change_poll_interval,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            width=140,
            fg_color=THEME['btn_bg'],
            button_color=THEME['btn_hover'],
            button_hover_color=THEME['text_muted'],
            text_color=THEME['text_primary'],
            dropdown_fg_color=THEME['bg_sidebar'],
            dropdown_text_color=THEME['text_primary'],
            dropdown_hover_color=THEME['btn_hover']
        )
        self.interval_menu.set(current_option)
        self.interval_menu.pack(side="right", padx=15, pady=15)
        
        # Startup Settings Card (Registry on Windows / LaunchAgent on macOS)
        startup_card = ctk.CTkFrame(self.settings_scroll, fg_color=THEME['bg_card'], corner_radius=8)
        startup_card.pack(fill="x", padx=10, pady=5)
        
        is_startup = is_startup_enabled()
            
        self.startup_switch = ctk.CTkSwitch(
            startup_card,
            text=get_startup_label(),
            command=self._toggle_startup,
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            progress_color=THEME['accent'],
            fg_color=THEME['btn_bg']
        )
        if is_startup:
            self.startup_switch.select()
        else:
            self.startup_switch.deselect()
        self.startup_switch.pack(side="left", padx=15, pady=15)
        
        # Database Folder Path Settings Card
        db_card = ctk.CTkFrame(self.settings_scroll, fg_color=THEME['bg_card'], corner_radius=8)
        db_card.pack(fill="x", padx=10, pady=5)
        
        db_info_frame = ctk.CTkFrame(db_card, fg_color="transparent")
        db_info_frame.pack(side="left", padx=15, pady=10, fill="x", expand=True)
        
        db_label = ctk.CTkLabel(
            db_info_frame,
            text="Database Directory",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            anchor="w"
        )
        db_label.pack(fill="x")
        
        self.db_path_label = ctk.CTkLabel(
            db_info_frame,
            text=os.path.dirname(self.db_path),
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=THEME['text_secondary'],
            anchor="w"
        )
        self.db_path_label.pack(fill="x")
        
        self.db_status_label = ctk.CTkLabel(
            db_info_frame,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            anchor="w"
        )
        self.db_status_label.pack(fill="x")
        
        browse_btn = ctk.CTkButton(
            db_card,
            text="Change Folder",
            command=self._change_db_folder,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            width=120,
            fg_color=THEME['btn_bg'],
            hover_color=THEME['btn_hover'],
            text_color=THEME['text_primary']
        )
        browse_btn.pack(side="right", padx=15, pady=15)
        
        # Check for Updates Settings Card
        update_card = ctk.CTkFrame(self.settings_scroll, fg_color=THEME['bg_card'], corner_radius=8)
        update_card.pack(fill="x", padx=10, pady=5)
        
        update_info_frame = ctk.CTkFrame(update_card, fg_color="transparent")
        update_info_frame.pack(side="left", padx=15, pady=10, fill="x", expand=True)
        
        update_label = ctk.CTkLabel(
            update_info_frame,
            text="Application Version & Updates",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            anchor="w"
        )
        update_label.pack(fill="x")
        
        update_desc = ctk.CTkLabel(
            update_info_frame,
            text="Current version: v1.0.7. Check for new updates on GitHub.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=THEME['text_secondary'],
            anchor="w"
        )
        update_desc.pack(fill="x")
        
        check_update_btn = ctk.CTkButton(
            update_card,
            text="Check for Updates",
            command=lambda: self.run_update_check(quiet=False),
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            width=140,
            fg_color=THEME['btn_bg'],
            hover_color=THEME['btn_hover'],
            text_color=THEME['text_primary']
        )
        check_update_btn.pack(side="right", padx=15, pady=15)

        # Google Drive Cloud Sync Card
        sync_card = ctk.CTkFrame(self.settings_scroll, fg_color=THEME['bg_card'], corner_radius=8)
        sync_card.pack(fill="x", padx=10, pady=5)

        sync_top_row = ctk.CTkFrame(sync_card, fg_color="transparent")
        sync_top_row.pack(fill="x")

        sync_info_frame = ctk.CTkFrame(sync_top_row, fg_color="transparent")
        sync_info_frame.pack(side="left", padx=15, pady=10, fill="x", expand=True)

        sync_label = ctk.CTkLabel(
            sync_info_frame,
            text="Google Drive Cloud Sync (Multi-Device)",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            anchor="w"
        )
        sync_label.pack(fill="x")

        sync_status = cloud_sync.get_sync_status()
        if sync_status["connected"]:
            email_part = sync_status.get("email") or "Google Account"
            last_part = f" • Last sync: {sync_status['last_sync']}" if sync_status.get("last_sync") else ""
            status_text = f"Connected as {email_part}{last_part} (syncs hourly)"
            status_color = "#10b981"
        else:
            status_text = "Not connected. Sign in to sync & combine time across your machines."
            status_color = THEME['text_secondary']

        self.gdrive_status_label = ctk.CTkLabel(
            sync_info_frame,
            text=status_text,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=status_color,
            anchor="w"
        )
        self.gdrive_status_label.pack(fill="x")

        sync_btns_frame = ctk.CTkFrame(sync_top_row, fg_color="transparent")
        sync_btns_frame.pack(side="right", padx=15, pady=15)

        if sync_status["connected"]:
            sync_now_btn = ctk.CTkButton(
                sync_btns_frame,
                text="Sync Now",
                command=lambda: self._run_cloud_sync_async(manual=True),
                font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                width=95,
                fg_color=THEME['accent'],
                hover_color=THEME['accent_hover'],
                text_color=THEME['text_primary']
            )
            sync_now_btn.pack(side="left", padx=(0, 8))

            disconnect_btn = ctk.CTkButton(
                sync_btns_frame,
                text="Disconnect",
                command=self._disconnect_google_drive,
                font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                width=95,
                fg_color="#991b1b",
                hover_color="#7f1d1d",
                text_color=THEME['text_primary']
            )
            disconnect_btn.pack(side="left")
        else:
            connect_btn = ctk.CTkButton(
                sync_btns_frame,
                text="Connect Google Drive",
                command=self._connect_google_drive,
                font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                width=160,
                fg_color=THEME['accent'],
                hover_color=THEME['accent_hover'],
                text_color=THEME['text_primary']
            )
            connect_btn.pack(side="left")

        # Device Name Row inside Sync Card
        dev_row = ctk.CTkFrame(sync_card, fg_color="transparent")
        dev_row.pack(fill="x", padx=15, pady=(0, 12))

        dev_lbl = ctk.CTkLabel(
            dev_row,
            text="This Device Name:",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=THEME['text_secondary'],
        )
        dev_lbl.pack(side="left", padx=(0, 10))

        local_dev = cloud_sync.get_device_info()
        self.device_name_entry = ctk.CTkEntry(
            dev_row,
            width=220,
            fg_color=THEME['bg_main'],
            border_color=THEME['border_subtle'],
            font=ctk.CTkFont(family="Segoe UI", size=12),
        )
        self.device_name_entry.insert(0, local_dev["device_name"])
        self.device_name_entry.pack(side="left", padx=(0, 8))

        save_dev_btn = ctk.CTkButton(
            dev_row,
            text="Save Name",
            command=self._save_device_name,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            width=95,
            fg_color=THEME['btn_bg'],
            hover_color=THEME['btn_hover'],
            text_color=THEME['text_primary'],
        )
        save_dev_btn.pack(side="left")
        
        # Section 2: Daily Goals Card
        goals_card = ctk.CTkFrame(self.settings_scroll, fg_color=THEME['bg_card'], corner_radius=8)
        goals_card.pack(fill="x", padx=10, pady=10)
        
        goals_info_frame = ctk.CTkFrame(goals_card, fg_color="transparent")
        goals_info_frame.pack(fill="x", padx=15, pady=10)
        
        goals_title = ctk.CTkLabel(
            goals_info_frame,
            text="🎯 Daily Screen Time Targets & Limits",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            anchor="w"
        )
        goals_title.pack(fill="x", pady=(5, 2))
        
        goals_desc = ctk.CTkLabel(
            goals_info_frame,
            text="Set minimum targets (Productivity) or maximum limits (Entertainment, Distraction). Set to 0h 0m to disable.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=THEME['text_secondary'],
            anchor="w"
        )
        goals_desc.pack(fill="x", pady=(0, 15))
        
        # Grid for options
        grid_goals = tk.Frame(goals_info_frame, bg=THEME['bg_card'])
        grid_goals.pack(fill="x", pady=5)
        
        hours_values = [str(x) for x in range(13)]
        minutes_values = [str(x) for x in range(0, 60, 5)]
        
        # Helper to render a goal row
        def create_goal_row(master, row_idx, cat_name, color, label_text):
            lbl = ctk.CTkLabel(master, text=label_text, font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"), text_color=color, anchor="w", fg_color=THEME['bg_card'])
            lbl.grid(row=row_idx, column=0, padx=10, pady=6, sticky="w")
            
            goal_sec = database.get_category_goal(self.db_path, cat_name)
            curr_h = str(goal_sec // 3600)
            curr_m = str((goal_sec % 3600) // 60)
            # Ensure minutes matches the 5-min steps (round to nearest)
            curr_m_int = int(curr_m)
            curr_m_int = 5 * round(curr_m_int / 5)
            if curr_m_int >= 60:
                curr_m_int = 55
            curr_m = str(curr_m_int)
            
            h_menu = ctk.CTkOptionMenu(
                master, values=hours_values, width=80, font=ctk.CTkFont(family="Segoe UI", size=11),
                fg_color=THEME['btn_bg'], button_color=THEME['btn_hover'], button_hover_color=THEME['text_muted'],
                text_color=THEME['text_primary'], dropdown_fg_color=THEME['bg_sidebar'], dropdown_text_color=THEME['text_primary'],
                dropdown_hover_color=THEME['btn_hover']
            )
            h_menu.set(curr_h)
            h_menu.grid(row=row_idx, column=1, padx=5, pady=6)
            
            lbl_h = ctk.CTkLabel(master, text="h", font=ctk.CTkFont(family="Segoe UI", size=12), fg_color=THEME['bg_card'], text_color=THEME['text_primary'])
            lbl_h.grid(row=row_idx, column=2, padx=(0, 15), pady=6)
            
            m_menu = ctk.CTkOptionMenu(
                master, values=minutes_values, width=80, font=ctk.CTkFont(family="Segoe UI", size=11),
                fg_color=THEME['btn_bg'], button_color=THEME['btn_hover'], button_hover_color=THEME['text_muted'],
                text_color=THEME['text_primary'], dropdown_fg_color=THEME['bg_sidebar'], dropdown_text_color=THEME['text_primary'],
                dropdown_hover_color=THEME['btn_hover']
            )
            m_menu.set(curr_m)
            m_menu.grid(row=row_idx, column=3, padx=5, pady=6)
            
            lbl_m = ctk.CTkLabel(master, text="m", font=ctk.CTkFont(family="Segoe UI", size=12), fg_color=THEME['bg_card'], text_color=THEME['text_primary'])
            lbl_m.grid(row=row_idx, column=4, padx=0, pady=6)
            
            return h_menu, m_menu

        self.p_h, self.p_m = create_goal_row(grid_goals, 0, "Productivity", CATEGORY_COLORS["Productivity"], "🟢 Productivity Target:")
        self.e_h, self.e_m = create_goal_row(grid_goals, 1, "Entertainment", CATEGORY_COLORS["Entertainment"], "🔵 Entertainment Limit:")
        self.d_h, self.d_m = create_goal_row(grid_goals, 2, "Distraction", CATEGORY_COLORS["Distraction"], "🔴 Distraction Limit:")
        
        # Save Goals Button & Status
        btn_frame = ctk.CTkFrame(goals_info_frame, fg_color="transparent")
        btn_frame.pack(fill="x", pady=(15, 5))
        
        save_goals_btn = ctk.CTkButton(
            btn_frame,
            text="Save Daily Goals",
            command=self._save_goals,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            width=140,
            fg_color=THEME['accent'],
            hover_color=THEME['accent_hover']
        )
        save_goals_btn.pack(side="left")
        
        self.goals_status_lbl = ctk.CTkLabel(
            btn_frame,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            anchor="w",
            fg_color=THEME['bg_card']
        )
        self.goals_status_lbl.pack(side="left", padx=15)

        # Section 3: Operations & Danger Zone Header
        title_ops = ctk.CTkLabel(
            self.settings_scroll,
            text="⚠️ Operations & Danger Zone",
            font=ctk.CTkFont(family="Segoe UI", size=16, weight="bold"),
            anchor="w",
            text_color="#ef4444"
        )
        title_ops.pack(fill="x", padx=10, pady=(25, 10))
        
        # Danger Zone / Clear Data Card
        reset_card = ctk.CTkFrame(self.settings_scroll, fg_color=THEME['bg_card'], corner_radius=8, border_width=1, border_color="#7f1d1d")
        reset_card.pack(fill="x", padx=10, pady=5)
        
        reset_info_frame = ctk.CTkFrame(reset_card, fg_color="transparent")
        reset_info_frame.pack(side="left", padx=15, pady=10, fill="x", expand=True)
        
        reset_label = ctk.CTkLabel(
            reset_info_frame,
            text="Clear All Tracker Data",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color="#f87171",
            anchor="w"
        )
        reset_label.pack(fill="x")
        
        reset_desc = ctk.CTkLabel(
            reset_info_frame,
            text="Permanently delete all logged screen times, category mappings, and goals.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=THEME['text_secondary'],
            anchor="w"
        )
        reset_desc.pack(fill="x")
        
        clear_btn = ctk.CTkButton(
            reset_card,
            text="Clear All Data",
            command=self._clear_database_data,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            width=120,
            fg_color="#991b1b",
            hover_color="#b91c1c"
        )
        clear_btn.pack(side="right", padx=15, pady=15)
        
        # Force Quit / Kill App Card
        kill_card = ctk.CTkFrame(self.settings_scroll, fg_color=THEME['bg_card'], corner_radius=8)
        kill_card.pack(fill="x", padx=10, pady=5)
        
        kill_info_frame = ctk.CTkFrame(kill_card, fg_color="transparent")
        kill_info_frame.pack(side="left", padx=15, pady=10, fill="x", expand=True)
        
        kill_label = ctk.CTkLabel(
            kill_info_frame,
            text="Force Quit Application",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            anchor="w"
        )
        kill_label.pack(fill="x")
        
        kill_desc = ctk.CTkLabel(
            kill_info_frame,
            text="Immediately terminate the tracker and all background threads.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=THEME['text_secondary'],
            anchor="w"
        )
        kill_desc.pack(fill="x")
        
        kill_btn = ctk.CTkButton(
            kill_card,
            text="Kill App",
            command=self._force_quit_app,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            width=120,
            fg_color="#7f1d1d",
            hover_color="#991b1b",
            text_color="#fca5a5"
        )
        kill_btn.pack(side="right", padx=15, pady=15)

    def build_add_apps_tab(self):
        """Construct the Add & Categorize Applications layout."""
        # Clear previous add apps widgets
        for widget in self.add_apps_scroll.winfo_children():
            widget.destroy()
            
        # Section Header
        title_add_apps = ctk.CTkLabel(
            self.add_apps_scroll,
            text="➕ Add & Categorize Applications",
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
            anchor="w",
            text_color=THEME['accent']
        )
        title_add_apps.pack(fill="x", padx=10, pady=(15, 10))
        
        # Section: Quick-Add Application Category Card
        quick_add_card = ctk.CTkFrame(self.add_apps_scroll, fg_color=THEME['bg_card'], corner_radius=8)
        quick_add_card.pack(fill="x", padx=10, pady=5)
        
        quick_add_info_frame = ctk.CTkFrame(quick_add_card, fg_color="transparent")
        quick_add_info_frame.pack(fill="x", padx=15, pady=10)
        
        quick_add_title = ctk.CTkLabel(
            quick_add_info_frame,
            text="➕ Quick-Add / Categorize Application",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            anchor="w"
        )
        quick_add_title.pack(fill="x", pady=(5, 2))
        
        quick_add_desc = ctk.CTkLabel(
            quick_add_info_frame,
            text="Select from currently open windows or type a custom app name (e.g. blender) to assign it to a category."
            if sys.platform == "darwin"
            else "Select from currently open windows or type a custom executable name (e.g. notepad.exe) to assign it to a category.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=THEME['text_secondary'],
            anchor="w"
        )
        quick_add_desc.pack(fill="x", pady=(0, 10))
        
        # Controls row
        controls_frame = ctk.CTkFrame(quick_add_info_frame, fg_color="transparent")
        controls_frame.pack(fill="x", pady=5)
        
        open_exes = get_open_window_exes()
        self.add_app_combo = ctk.CTkComboBox(
            controls_frame,
            values=open_exes,
            width=250,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            dropdown_font=ctk.CTkFont(family="Segoe UI", size=11),
            fg_color=THEME['btn_bg'],
            text_color=THEME['text_primary'],
            border_color=THEME['btn_bg'],
            button_color=THEME['btn_hover'],
            button_hover_color=THEME['text_muted'],
            dropdown_fg_color=THEME['bg_sidebar'],
            dropdown_text_color=THEME['text_primary'],
            dropdown_hover_color=THEME['btn_hover']
        )
        self.add_app_combo.set("Select or type app name...")
        self.add_app_combo.pack(side="left", padx=(0, 10))
        
        self.add_cat_menu = ctk.CTkOptionMenu(
            controls_frame,
            values=["Productivity", "Entertainment", "Distraction", "Untracked"],
            font=ctk.CTkFont(family="Segoe UI", size=11),
            width=130,
            fg_color=THEME['btn_bg'],
            button_color=THEME['btn_hover'],
            button_hover_color=THEME['text_muted'],
            text_color=THEME['text_primary'],
            dropdown_fg_color=THEME['bg_sidebar'],
            dropdown_text_color=THEME['text_primary'],
            dropdown_hover_color=THEME['btn_hover']
        )
        self.add_cat_menu.set("Untracked")
        self.add_cat_menu.pack(side="left", padx=(0, 10))
        
        add_btn = ctk.CTkButton(
            controls_frame,
            text="Assign Category",
            command=self._quick_add_app,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            width=130,
            fg_color=THEME['accent'],
            hover_color=THEME['accent_hover']
        )
        add_btn.pack(side="left")
        
        # Section 2: App Categories Header
        title_categories = ctk.CTkLabel(
            self.add_apps_scroll,
            text="🏷️ App Categories Settings",
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
            anchor="w",
            text_color=THEME['accent']
        )
        title_categories.pack(fill="x", padx=10, pady=(25, 5))
        
        desc_label = ctk.CTkLabel(
            self.add_apps_scroll,
            text="Group and configure categories. Mark applications as 'Untracked' to exclude them entirely. Check 'Track Details' to log project names.",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=THEME['text_secondary'],
            anchor="w"
        )
        desc_label.pack(fill="x", padx=10, pady=(0, 15))
        
        # Fetch categories and track details maps
        categories = database.get_app_categories(self.db_path)
        track_details_map = database.get_track_details_map(self.db_path)
        
        grouped_settings = {
            'Productivity': [],
            'Entertainment': [],
            'Distraction': [],
            'Untracked': [],
            'Uncategorized': []
        }
        
        for app, cat in categories.items():
            if cat in grouped_settings:
                grouped_settings[cat].append(app)
                
        has_apps = False
        for cat_name in ['Productivity', 'Entertainment', 'Distraction', 'Untracked', 'Uncategorized']:
            apps_list = grouped_settings[cat_name]
            if not apps_list:
                continue
                
            has_apps = True
            color = CATEGORY_COLORS[cat_name]
            icon = CATEGORY_ICONS[cat_name]
            
            # Category Section Label
            cat_header = ctk.CTkLabel(
                self.add_apps_scroll,
                text=f"{icon} {cat_name.upper()} APPS ({len(apps_list)})",
                font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                text_color=color,
                anchor="w"
            )
            cat_header.pack(fill="x", padx=10, pady=(15, 5))
            
            # 2-Column Grid Container Frame (Uses tk.Frame for zero lag)
            grid_frame = tk.Frame(self.add_apps_scroll, bg=THEME['bg_main'])
            grid_frame.pack(fill="x", padx=5, pady=5)
            grid_frame.grid_columnconfigure(0, weight=1)
            grid_frame.grid_columnconfigure(1, weight=1)
            
            for idx, app in enumerate(apps_list):
                r = idx // 2
                c = idx % 2
                det_enabled = track_details_map.get(app.lower(), False)
                card = CategorySettingsRow(
                    grid_frame, 
                    exe_name=app, 
                    current_category=cat_name, 
                    track_details_enabled=det_enabled,
                    on_change_callback=self._update_app_category,
                    on_toggle_details_callback=self._toggle_app_track_details
                )
                card.grid(row=r, column=c, padx=6, pady=6, sticky="ew")
                
        if not has_apps:
            no_apps_lbl = ctk.CTkLabel(
                self.add_apps_scroll,
                text="No tracked applications found to categorize yet. Start using apps to populate this list.",
                font=ctk.CTkFont(family="Segoe UI", size=13),
                text_color=THEME['text_muted']
            )
            no_apps_lbl.pack(pady=30)

    def _change_poll_interval(self, choice):
        """Update polling rate setting dynamically in the DB and running tracker thread."""
        seconds = int(choice.split()[0])
        database.set_setting(self.db_path, "poll_interval", seconds)
        if self.tracker:
            self.tracker.poll_interval = seconds
            print(f"[UI] Tracker polling interval changed to: {seconds}s")
            
    def _update_app_category(self, exe_name, category):
        """Update app category mapping in SQLite database and refresh UI."""
        database.set_app_category(self.db_path, exe_name, category)
        print(f"[UI] Set category for {exe_name} to {category}")
        
        # If the app was set to Untracked or moved out of it, update tracker cached set dynamically
        if self.tracker:
            self.tracker.load_tracked_apps()
            
        # Redraw settings panel immediately to show them in their new section grid
        self.build_settings_tab()

    def _toggle_startup(self):
        """Enable or disable auto-start on system boot/login."""
        enabled = self.startup_switch.get() == 1
        set_startup_enabled(enabled)

    def _change_db_folder(self):
        """Open a directory picker, copy the current database, and update configuration paths."""
        from tkinter import filedialog
        
        current_folder = os.path.dirname(self.db_path)
        new_folder = filedialog.askdirectory(
            initialdir=current_folder, 
            title="Select Database Directory"
        )
        
        if not new_folder:
            return # Dialog cancelled
            
        new_folder = os.path.normpath(new_folder)
        new_db_dir = os.path.join(new_folder, "LocalTimeTracker")
        
        if new_db_dir == current_folder:
            return
            
        try:
            os.makedirs(new_db_dir, exist_ok=True)
            new_db_path = os.path.join(new_db_dir, "tracker.db")
            
            print(f"[UI] Migrating database from {self.db_path} to {new_db_path}")
            self.db_status_label.configure(text="Migrating database...", text_color="#3b82f6")
            self.update_idletasks()
            
            was_tracking = False
            if self.tracker and self.tracker.tracker_thread and self.tracker.tracker_thread.is_alive():
                was_tracking = True
                self.tracker.stop()
                
            if os.path.exists(self.db_path):
                shutil.copy2(self.db_path, new_db_path)
                print("[UI] Database copied successfully.")
                
            self.db_path = new_db_path
            if self.tracker:
                self.tracker.db_path = new_db_path
                
            config_path = get_config_path()
            with open(config_path, "w") as f:
                json.dump({"db_folder": new_db_dir}, f)
                
            database.init_db(new_db_path)
            
            if was_tracking:
                self.tracker.start()
                
            self.db_path_label.configure(text=new_db_dir)
            self.refresh_data()
            self.db_status_label.configure(text="✅ Database directory updated and migrated successfully!", text_color="#10b981")
            
        except Exception as e:
            print(f"[UI] Error moving database: {e}")
            self.db_status_label.configure(text=f"❌ Error moving database: {e}", text_color="#ef4444")

    def _clear_database_data(self):
        """Prompt user for confirmation, stop tracker, clear SQLite tables, restart tracker, and refresh UI."""
        from tkinter import messagebox
        
        confirm = messagebox.askyesno(
            "Clear All Data",
            "Are you absolutely sure you want to permanently delete all logged active times, category mappings, and settings?\n\nThis action cannot be undone.",
            icon="warning"
        )
        
        if not confirm:
            return
            
        try:
            # 1. Stop background tracker to avoid DB locks
            was_tracking = False
            if self.tracker:
                was_tracking = True
                self.tracker.stop()
                
            # 2. Clear all tables in SQLite
            database.clear_all_data(self.db_path)
            database.init_db(self.db_path)
            
            # 3. Reset internal UI states
            self.fired_alerts.clear()
            
            # 4. Restart tracker if it was active
            if was_tracking:
                self.tracker.start()
                
            # 5. Rebuild and refresh all tabs to update UI metrics back to zero
            self.refresh_data()
            self.build_settings_tab()
            
            messagebox.showinfo("Success", "All tracker data has been successfully cleared and reset.")
        except Exception as e:
            messagebox.showerror("Error", f"An error occurred while clearing data: {e}")

    def open_weekly_popup(self):
        """Open weekly daily breakdown pop-up modal."""
        print("[UI] Opening weekly daily breakdown pop-up modal...")
        WeeklyCalendarWindow(self, self.db_path)

    def open_monthly_popup(self):
        """Open interactive monthly calendar pop-up modal."""
        print("[UI] Opening interactive monthly calendar pop-up modal...")
        MonthlyCalendarWindow(self, self.db_path)

    def open_lifetime_popup(self):
        """Open a cumulative all-time usage report pop-up modal."""
        print("[UI] Opening lifetime usage report pop-up modal...")
        LifetimeSummaryWindow(self, self.db_path)

    def build_history_tab(self):
        """Construct the merged History, Reports & Analytics layout."""
        history_canvas = getattr(self.history_scroll, '_parent_canvas', None)
        scroll_position = history_canvas.yview()[0] if history_canvas else 0

        # Clear previous history widgets
        for widget in self.history_scroll.winfo_children():
            widget.destroy()
            
        # Section Header
        title_history = ctk.CTkLabel(
            self.history_scroll,
            text="📈 History, Reports & Analytics",
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
            anchor="w",
            text_color=THEME['accent']
        )
        title_history.pack(fill="x", padx=10, pady=(15, 10))
        
        # Grid frame for stats cards (Uses tk.Frame for fast resizing)
        stats_grid_frame = tk.Frame(self.history_scroll, bg=THEME['bg_main'])
        stats_grid_frame.pack(fill="x", padx=5, pady=5)
        stats_grid_frame.grid_columnconfigure(0, weight=1)
        stats_grid_frame.grid_columnconfigure(1, weight=1)
        
        # Fetch statistics
        weekly_avg = database.get_weekly_average(self.db_path, device_filter=self.device_filter)
        all_time_total = database.get_all_time_total(self.db_path, device_filter=self.device_filter)
        
        # Helper to bind click commands to widgets and show a hand cursor
        def bind_card(widget, callback):
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", lambda e: callback())
        
        # Card 1: Past 7 Days Average
        card1 = ctk.CTkFrame(stats_grid_frame, fg_color=THEME['bg_card'], corner_radius=8, border_width=1, border_color=THEME['border_subtle'])
        card1.grid(row=0, column=0, padx=10, pady=5, sticky="nsew")
        
        lbl1 = ctk.CTkLabel(
            card1, 
            text="PAST 7 DAYS DAILY AVERAGE (CLICK TO VIEW)", 
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), 
            text_color="#10b981"
        )
        lbl1.pack(padx=15, pady=(12, 2))
        
        val1 = ctk.CTkLabel(
            card1, 
            text=format_duration(weekly_avg), 
            font=ctk.CTkFont(family="Segoe UI", size=20, weight="bold"), 
            text_color=THEME['text_primary']
        )
        val1.pack(padx=15, pady=(2, 12))
        
        # Make Card 1 clickable
        bind_card(card1, self.open_weekly_popup)
        bind_card(lbl1, self.open_weekly_popup)
        bind_card(val1, self.open_weekly_popup)
        
        # Card 2: Total Recorded Screen Time
        card2 = ctk.CTkFrame(stats_grid_frame, fg_color=THEME['bg_card'], corner_radius=8, border_width=1, border_color=THEME['border_subtle'])
        card2.grid(row=0, column=1, padx=10, pady=5, sticky="nsew")
        
        lbl2 = ctk.CTkLabel(
            card2, 
            text="TOTAL RECORDED TIME (CLICK TO VIEW)", 
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), 
            text_color=THEME['accent']
        )
        lbl2.pack(padx=15, pady=(12, 2))
        
        val2 = ctk.CTkLabel(
            card2, 
            text=format_duration(all_time_total), 
            font=ctk.CTkFont(family="Segoe UI", size=20, weight="bold"), 
            text_color=THEME['text_primary']
        )
        val2.pack(padx=15, pady=(2, 12))
        
        # Make Card 2 clickable
        bind_card(card2, self.open_lifetime_popup)
        bind_card(lbl2, self.open_lifetime_popup)
        bind_card(val2, self.open_lifetime_popup)
        
        # --- Analytics Charts Split Panel (Horizontal Split) ---
        charts_split_frame = tk.Frame(self.history_scroll, bg=THEME['bg_main'])
        charts_split_frame.pack(fill="x", padx=5, pady=10)
        
        # Left Panel (Donut Chart)
        left_card = ctk.CTkFrame(charts_split_frame, fg_color=THEME['bg_card'], corner_radius=10, border_width=1, border_color=THEME['border_subtle'])
        left_card.pack(side="left", fill="both", expand=True, padx=10, pady=5)
        
        lbl_donut = ctk.CTkLabel(
            left_card,
            text="Today's Category Breakdown",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color=THEME['text_primary']
        )
        lbl_donut.pack(pady=(12, 5))
        
        today = datetime.date.today().isoformat()
        cat_durations = database.get_category_durations(self.db_path, today, device_filter=self.device_filter)
        donut = DonutChart(left_card, cat_durations, CATEGORY_COLORS, width=280, height=220)
        donut.pack(padx=20, pady=10, fill="both", expand=True)
        
        # Right Panel (Weekly Bar Chart)
        right_card = ctk.CTkFrame(charts_split_frame, fg_color=THEME['bg_card'], corner_radius=10, border_width=1, border_color=THEME['border_subtle'])
        right_card.pack(side="right", fill="both", expand=True, padx=10, pady=5)
        
        lbl_bar = ctk.CTkLabel(
            right_card,
            text="Weekly Screen Time Trend",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color=THEME['text_primary']
        )
        lbl_bar.pack(pady=(12, 5))
        
        # Fetch weekly history totals
        weekly_totals = database.get_last_7_days_totals(self.db_path, device_filter=self.device_filter)
        barchart = BarChart(right_card, weekly_totals, bar_color=THEME['accent'], width=380, height=220)
        barchart.pack(padx=20, pady=10, fill="both", expand=True)
        
        # All-time top apps header
        top_title = ctk.CTkLabel(
            self.history_scroll,
            text="🏆 All Recorded Apps",
            font=ctk.CTkFont(family="Segoe UI", size=16, weight="bold"),
            anchor="w",
            text_color="#3b82f6"
        )
        top_title.pack(fill="x", padx=10, pady=(25, 5))
        
        desc_top = ctk.CTkLabel(
            self.history_scroll,
            text="All tracked applications recorded in the database up to now.",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color="#94a3b8",
            anchor="w"
        )
        desc_top.pack(fill="x", padx=10, pady=(0, 10))
        
        # Fetch and list all-time apps
        lifetime_apps = database.get_all_time_breakdown(self.db_path, device_filter=self.device_filter)
        app_categories = database.get_merged_app_categories(self.db_path, device_filter=self.device_filter)
        
        if lifetime_apps:
            max_lifetime_sec = lifetime_apps[0]['duration']
            for app in lifetime_apps:
                exe = app['exe_name']
                cat = app_categories.get(exe.lower(), "Uncategorized")
                
                row = AppRow(
                    self.history_scroll,
                    exe_name=exe,
                    duration=app['duration'],
                    total_duration=all_time_total,
                    max_duration=max_lifetime_sec,
                    category=cat,
                    db_path=self.db_path,
                    date_str=None,
                    is_expandable=True
                )
                row.pack(fill="x", padx=10, pady=4)
        else:
            no_lifetime_lbl = ctk.CTkLabel(
                self.history_scroll,
                text="No application tracking history has been recorded yet.",
                font=ctk.CTkFont(family="Segoe UI", size=13),
                text_color="#64748b"
            )
            no_lifetime_lbl.pack(pady=30)

        if history_canvas:
            def restore_history_scroll():
                history_canvas.update_idletasks()
                history_canvas.yview_moveto(scroll_position)
            self.after_idle(restore_history_scroll)

    def refresh_data(self):
        """Fetch latest database stats and rebuild the UI list views."""
        today = datetime.date.today().isoformat()
        
        # 1. Update Sidebar Stats Cards
        today_total_sec = database.get_today_total_time(self.db_path, today, device_filter=self.device_filter)
        daily_avg_sec = database.get_daily_average(self.db_path, device_filter=self.device_filter)
        
        self.today_time_label.configure(text=format_duration(today_total_sec))
        self.avg_time_label.configure(text=format_duration(daily_avg_sec))
        
        active_tab = self.view_selector.get()
        
        # 2. Rebuild the Active Tab
        if active_tab == "App Breakdown":
            apps_canvas = getattr(self.apps_scroll, '_parent_canvas', None)
            apps_scroll_position = apps_canvas.yview()[0] if apps_canvas else 0

            if self.rendered_grid_container:
                self.rendered_grid_container.destroy()
                self.rendered_grid_container = None
                
            self.rendered_grid_container = tk.Frame(self.apps_scroll, bg=THEME['bg_main'])
            self.rendered_grid_container.pack(fill="both", expand=True, padx=5, pady=5)
            self.rendered_grid_container.grid_columnconfigure(0, weight=1)
            self.rendered_grid_container.grid_columnconfigure(1, weight=1)
            
            app_breakdown = database.get_today_app_breakdown(self.db_path, today, device_filter=self.device_filter)
            app_categories = database.get_merged_app_categories(self.db_path, device_filter=self.device_filter)
            cat_durations = database.get_category_durations(self.db_path, today, device_filter=self.device_filter)
            track_details_map = database.get_merged_track_details_map(self.db_path, device_filter=self.device_filter)
            
            grouped_apps = {
                'Productivity': [],
                'Entertainment': [],
                'Distraction': [],
                'Uncategorized': []
            }
            
            for app in app_breakdown:
                exe = app['exe_name']
                cat = app_categories.get(exe.lower(), "Uncategorized")
                
                if cat == 'Untracked':
                    continue
                    
                if cat in grouped_apps:
                    grouped_apps[cat].append(app)
                else:
                    grouped_apps['Uncategorized'].append(app)
                    
            coords = {
                'Productivity': (0, 0),
                'Entertainment': (0, 1),
                'Distraction': (1, 0),
                'Uncategorized': (1, 1)
            }
            
            overall_max_sec = app_breakdown[0]['duration'] if app_breakdown else 0
            
            for cat_name in ['Productivity', 'Entertainment', 'Distraction', 'Uncategorized']:
                color = CATEGORY_COLORS[cat_name]
                icon = CATEGORY_ICONS[cat_name]
                row_val, col_val = coords[cat_name]
                
                panel = ctk.CTkFrame(
                    self.rendered_grid_container, 
                    fg_color=THEME['bg_card'], 
                    corner_radius=10, 
                    border_width=1, 
                    border_color=THEME['border_subtle']
                )
                panel.grid(row=row_val, column=col_val, padx=10, pady=10, sticky="nsew")
                
                cat_sec_time = cat_durations.get(cat_name, 0)
                header_text = f"{icon} {cat_name.upper()} — {format_duration(cat_sec_time)}"
                header_lbl = ctk.CTkLabel(
                    panel, 
                    text=header_text, 
                    font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                    text_color=color,
                    anchor="w"
                )
                header_lbl.pack(fill="x", padx=15, pady=(12, 8))
                
                apps_in_cat = grouped_apps[cat_name]
                if apps_in_cat:
                    for app in apps_in_cat:
                        exe_lower = app['exe_name'].lower()
                        is_expandable = track_details_map.get(exe_lower, False)
                        app_row = AppRow(
                            panel,
                            exe_name=app['exe_name'],
                            duration=app['duration'],
                            total_duration=today_total_sec,
                            max_duration=overall_max_sec,
                            category=cat_name,
                            db_path=self.db_path,
                            date_str=today,
                            dashboard=self,
                            is_expandable=is_expandable
                        )
                        app_row.pack(fill="x", padx=10, pady=4)
                        
                        # Re-expand if it was previously expanded
                        if exe_lower in self.expanded_apps:
                            app_row.is_expanded = True
                            app_row.name_label.configure(text=f"▼  {app['exe_name']}")
                            app_row.load_sub_projects()
                else:
                    empty_lbl = ctk.CTkLabel(
                        panel, 
                        text="No activity tracked today", 
                        font=ctk.CTkFont(family="Segoe UI", size=11),
                        text_color="#64748b",
                        anchor="w"
                    )
                    empty_lbl.pack(fill="x", padx=15, pady=10)

            if apps_canvas:
                def restore_apps_scroll():
                    apps_canvas.update_idletasks()
                    apps_canvas.yview_moveto(apps_scroll_position)
                self.after_idle(restore_apps_scroll)

        elif active_tab == "Browser Highlights":
            browser_canvas = getattr(self.browser_scroll, '_parent_canvas', None)
            browser_scroll_position = browser_canvas.yview()[0] if browser_canvas else 0

            for row in self.rendered_browser_rows:
                row.destroy()
            self.rendered_browser_rows.clear()
            
            browser_highlights = database.get_browser_highlights(self.db_path, today, device_filter=self.device_filter)
            if browser_highlights:
                total_browser_sec = sum(b['duration'] for b in browser_highlights)
                max_browser_sec = browser_highlights[0]['duration']
                
                for item in browser_highlights:
                    title_lower = item['platform'].lower()
                    cat = "Uncategorized"
                    if title_lower in ("youtube", "reddit"):
                        cat = "Distraction"
                    elif title_lower in ("github", "stack overflow", "chatgpt"):
                        cat = "Productivity"
                    elif title_lower in ("google search", "gmail"):
                        cat = "Entertainment"
                        
                    row = AppRow(
                        self.browser_scroll,
                        exe_name=item['platform'],
                        duration=item['duration'],
                        total_duration=total_browser_sec,
                        max_duration=max_browser_sec,
                        category=cat
                    )
                    row.pack(fill="x", pady=4)
                    self.rendered_browser_rows.append(row)
            else:
                lbl = ctk.CTkLabel(
                    self.browser_scroll, 
                    text="No active browser highlights recorded today.", 
                    font=ctk.CTkFont(family="Segoe UI", size=13),
                    text_color="#64748b"
                )
                lbl.pack(pady=40)
                self.rendered_browser_rows.append(lbl)

            if browser_canvas:
                def restore_browser_scroll():
                    browser_canvas.update_idletasks()
                    browser_canvas.yview_moveto(browser_scroll_position)
                self.after_idle(restore_browser_scroll)

        elif active_tab == "History & Reports":
            self.build_history_tab()

        # 3. Check Screen Time Goals / Alerts
        current_date = datetime.date.today().isoformat()
        if current_date != self.last_alert_date:
            self.fired_alerts.clear()
            self.last_alert_date = current_date
            
        for category in ['Productivity', 'Entertainment', 'Distraction']:
            goal_sec = database.get_category_goal(self.db_path, category)
            if goal_sec > 0 and category not in self.fired_alerts:
                cat_durations = database.get_category_durations(self.db_path, current_date)
                actual_sec = cat_durations.get(category, 0)
                
                if category in ('Entertainment', 'Distraction'):
                    if actual_sec >= goal_sec:
                        self.fired_alerts.add(category)
                        msg = f"You have reached your daily limit of {format_duration(goal_sec)} for {category}!"
                        title = "Limit Exceeded!"
                        if self.on_notify:
                            self.on_notify(msg, title)
                elif category == 'Productivity':
                    if actual_sec >= goal_sec:
                        self.fired_alerts.add(category)
                        msg = f"Congratulations! You reached your daily productivity target of {format_duration(goal_sec)}!"
                        title = "Target Reached!"
                        if self.on_notify:
                            self.on_notify(msg, title)

    # def _send_feedback(self):
    #     """Send feedback directly via Web3Forms API in a background thread."""
    #     import threading
    #     
    #     name = self.feedback_name.get().strip() if self.feedback_name.get().strip() else "Anonymous"
    #     body = self.feedback_textbox.get("0.0", "end").strip()
    #     
    #     if not body or body == "Type your feedback here...":
    #         self.feedback_status_lbl.configure(text="Please type some feedback first.", text_color="#f87171")
    #         return
    #     
    #     # Disable button state while sending
    #     self.feedback_status_lbl.configure(text="Sending...", text_color=THEME['text_secondary'])
    #     self.update_idletasks()
    #     
    #     def _do_send():
    #         import urllib.request
    #         import urllib.error
    #         import json as _json
    #         
    #         payload = _json.dumps({
    #             "access_key": "b5a3b32f-ab89-46bb-85e6-a20ae11bc230",
    #             "subject": "Time Tracker Feedback",
    #             "from_name": name,
    #             "name": name,
    #             "message": body
    #         }).encode("utf-8")
    #         
    #         req = urllib.request.Request(
    #             "https://api.web3forms.com/submit",
    #             data=payload,
    #             headers={
    #                 "Content-Type": "application/json",
    #                 "Accept": "application/json"
    #             },
    #             method="POST"
    #         )
    #         
    #         try:
    #             with urllib.request.urlopen(req, timeout=10) as resp:
    #                 result = _json.loads(resp.read().decode())
    #                 if result.get("success"):
    #                     self.after(0, lambda: self.feedback_status_lbl.configure(
    #                         text="Feedback sent! Thank you.", text_color="#10b981"))
    #                     self.after(0, lambda: self.feedback_textbox.delete("0.0", "end"))
    #                     self.after(0, lambda: self.feedback_name.delete(0, "end"))
    #                 else:
    #                     msg = result.get("message", "Unknown error")
    #                     err_text = f"Failed: {msg}"
    #                     self.after(0, lambda t=err_text: self.feedback_status_lbl.configure(
    #                         text=t, text_color="#f87171"))
    #         except urllib.error.HTTPError as e:
    #             # Read the error body for more detail
    #             try:
    #                 err_body = _json.loads(e.read().decode())
    #                 err_msg = err_body.get("message", str(e.code))
    #             except Exception:
    #                 err_msg = f"HTTP {e.code}"
    #             err_text = f"Error: {err_msg}"
    #             self.after(0, lambda t=err_text: self.feedback_status_lbl.configure(
    #                 text=t, text_color="#f87171"))
    #         except Exception as e:
    #             err_text = f"Network error: {type(e).__name__}"
    #             self.after(0, lambda t=err_text: self.feedback_status_lbl.configure(
    #                 text=t, text_color="#f87171"))
    #     
    #     threading.Thread(target=_do_send, daemon=True).start()

    def _force_quit_app(self):
        """Immediately force-terminate the application and all threads."""
        import os
        try:
            # Flush tracker data first if available
            if self.tracker:
                self.tracker.stop()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
        os._exit(0)

    def schedule_refresh(self):
        """Schedule the refresh method to execute every 5 seconds."""
        self.refresh_data()
        self.after(5000, self.schedule_refresh)

    def show_window(self):
        """Show and focus the window."""
        self.deiconify()
        self.lift()
        self.attributes("-topmost", True)
        self.after(100, lambda: self.attributes("-topmost", False))
        self.focus_force()

    def hide_window(self):
        """Hide the window instead of destroying/quitting."""
        if sys.platform == "darwin":
            try:
                self.attributes("-topmost", False)
            except Exception:
                pass
        self.withdraw()
        self.update_idletasks()

    def run_update_check(self, quiet=True):
        """Start the update check in a background thread to prevent UI freezing."""
        import threading
        threading.Thread(target=self.check_for_updates, args=(quiet,), daemon=True).start()

    def check_for_updates(self, quiet=True):
        """Query GitHub Releases API to see if a newer version tag exists."""
        import urllib.request
        import json
        import webbrowser
        import tkinter.messagebox as messagebox
        
        current_version = "v1.0.7"
        url = "https://api.github.com/repos/hp1user/tracker/releases/latest"
        req = urllib.request.Request(
            url, 
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        )
        
        def parse_version(v):
            """Parse 'v1.0.7' into comparable tuple (1, 0, 7)."""
            try:
                return tuple(int(x) for x in v.lstrip("v").split("."))
            except Exception:
                return (0,)
        
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                data = json.loads(response.read().decode())
                latest_version = data.get("tag_name")
                release_url = data.get("html_url")
                assets = data.get("assets", [])
                
                if latest_version and parse_version(latest_version) > parse_version(current_version):
                    ans = messagebox.askyesno(
                        "Update Available", 
                        f"A new version ({latest_version}) is available!\n\n"
                        f"Current version: {current_version}\n\n"
                        "Download and install the update now?"
                    )
                    if ans:
                        # Find the .exe asset download URL
                        download_url = None
                        for asset in assets:
                            if asset.get("name", "").lower().endswith(".exe"):
                                download_url = asset.get("browser_download_url")
                                break
                        
                        if download_url and getattr(sys, 'frozen', False) and sys.platform == "win32":
                            # Running as compiled EXE - do auto-update
                            import threading
                            threading.Thread(
                                target=self._download_and_apply_update,
                                args=(download_url, latest_version),
                                daemon=True
                            ).start()
                        else:
                            # Running as script or no asset found - show info and open browser
                            messagebox.showinfo(
                                "Redirecting to GitHub",
                                "Auto-update is only supported for the compiled standalone version (TimeTracker.exe).\n\n"
                                "Opening the GitHub release page to download it manually."
                            )
                            webbrowser.open(release_url)
                elif not quiet:
                    messagebox.showinfo("Up to Date", f"You are running the latest version ({current_version}).")
        except Exception as e:
            if not quiet:
                messagebox.showerror("Update Error", f"Failed to check for updates:\n{e}")

    def _download_and_apply_update(self, download_url, new_version):
        """Download the new EXE and swap it in via a batch script after exit."""
        import urllib.request
        import tempfile
        import subprocess
        import tkinter.messagebox as messagebox

        try:
            # Show downloading status on main thread
            self.after(0, lambda: messagebox.showinfo(
                "Downloading Update",
                f"Downloading {new_version}...\n\nThe app will restart automatically when done."
            ))

            # Download new EXE to a temp file
            temp_dir = tempfile.gettempdir()
            new_exe_path = os.path.join(temp_dir, "TimeTracker_new.exe")
            current_exe_path = sys.executable

            with urllib.request.urlopen(download_url, timeout=60) as resp:
                with open(new_exe_path, "wb") as f:
                    f.write(resp.read())

            # Write a batch script that:
            # 1. Waits for this process to exit (using a robust retry loop with ping-based delay)
            # 2. Copies new EXE over old EXE
            # 3. Restarts the app
            # 4. Deletes itself
            bat_path = os.path.join(temp_dir, "timetracker_updater.bat")
            bat_content = (
                "@echo off\n"
                "set count=1\n"
                ":loop\n"
                "ping 127.0.0.1 -n 2 > NUL\n"
                f"copy /y \"{new_exe_path}\" \"{current_exe_path}\"\n"
                "if not errorlevel 1 goto success\n"
                "set /a count=%count%+1\n"
                "if %count% lss 10 goto loop\n"
                ":success\n"
                f"start \"\" \"{current_exe_path}\"\n"
                f"del \"{new_exe_path}\"\n"
                "del \"%~f0\"\n"
            )
            with open(bat_path, "w") as f:
                f.write(bat_content)

            # Launch the updater script in background and quit
            subprocess.Popen(
                ["cmd", "/c", bat_path],
                creationflags=subprocess.CREATE_NO_WINDOW,
                close_fds=True
            )

            # Quit app so the batch can replace the EXE
            self.after(0, lambda: os._exit(0))

        except Exception as e:
            err = str(e)
            self.after(0, lambda: messagebox.showerror(
                "Update Failed", f"Could not download update:\n{err}\n\nPlease download manually from GitHub."
            ))

    def _quick_add_app(self):
        """Read the combobox selection, normalize the app name, save to DB, update tracker, and refresh UI."""
        app_name = self.add_app_combo.get().strip()
        
        # Check if the user hasn't selected/typed anything or left the placeholder text
        if not app_name or app_name == "Select or type app name...":
            return
            
        # Normalize: strip, lowercase; append .exe only on Windows
        app_name = app_name.lower()
        if sys.platform == "win32" and not app_name.endswith(".exe") and "." not in app_name:
            app_name += ".exe"
            
        category = self.add_cat_menu.get()
        
        # Save to database
        database.set_app_category(self.db_path, app_name, category)
        print(f"[UI] Quick-added mapping: {app_name} -> {category}")
        
        # Update background tracker's cache if active
        if self.tracker:
            self.tracker.load_tracked_apps()
            
        # Re-render Add Apps tab to show the new app in its list
        self.build_add_apps_tab()

    def _toggle_app_track_details(self, exe_name, enabled):
        """Update the database with the tracking details preference for this app."""
        database.set_app_track_details(self.db_path, exe_name, enabled)
        print(f"[UI] Toggled detail tracking for {exe_name} to {enabled}")

    def _save_goals(self):
        """Save the hours and minutes settings for categories back to database."""
        try:
            p_sec = int(self.p_h.get()) * 3600 + int(self.p_m.get()) * 60
            e_sec = int(self.e_h.get()) * 3600 + int(self.e_m.get()) * 60
            d_sec = int(self.d_h.get()) * 3600 + int(self.d_m.get()) * 60
            
            # Write to DB
            database.set_category_goal(self.db_path, "Productivity", p_sec)
            database.set_category_goal(self.db_path, "Entertainment", e_sec)
            database.set_category_goal(self.db_path, "Distraction", d_sec)
            
            # Clear alerts for updated goals so they can trigger if they are now exceeded
            self.fired_alerts.discard("Productivity")
            self.fired_alerts.discard("Entertainment")
            self.fired_alerts.discard("Distraction")
            
            self.goals_status_lbl.configure(text="✅ Daily goals updated successfully!", text_color="#10b981")
            # Clear status message after 3 seconds
            self.after(3000, lambda: self.goals_status_lbl.configure(text=""))
        except Exception as e:
            self.goals_status_lbl.configure(text=f"❌ Error updating goals: {e}", text_color="#ef4444")

    def _refresh_device_filter_options(self):
        """Populate the sidebar device dropdown with All Devices, this device, and synced devices."""
        local_dev = cloud_sync.get_device_info()
        local_label = f"{local_dev['device_name']} (This)"
        options = ["All Devices", local_label]
        mapping = {"All Devices": "all", local_label: "local"}

        for rem in database.get_remote_devices(self.db_path):
            label = rem["device_name"]
            if label in mapping:
                label = f"{label} ({rem['platform']})"
            options.append(label)
            mapping[label] = rem["device_id"]

        self.device_filter_map = mapping
        self.device_filter_menu.configure(values=options)

        current_label = next(
            (lbl for lbl, val in mapping.items() if val == self.device_filter),
            "All Devices",
        )
        if current_label == "All Devices":
            self.device_filter = "all"
        self.device_filter_menu.set(current_label)

    def _save_device_name(self):
        """Save custom device name and sync to Google Drive if connected."""
        new_name = self.device_name_entry.get().strip()
        if not new_name:
            return
        cloud_sync.set_device_name(new_name)
        self._refresh_device_filter_options()
        if cloud_sync.is_connected():
            self._run_cloud_sync_async(manual=True)
        elif hasattr(self, "gdrive_status_label") and self.gdrive_status_label.winfo_exists():
            self.gdrive_status_label.configure(
                text=f"Device name saved as '{new_name}'. Connect Google Drive to sync.",
                text_color="#10b981",
            )

    def _on_device_filter_change(self, choice):
        """Switch dashboard view between All Devices, this device, or any synced device."""
        self.device_filter = self.device_filter_map.get(choice, "all")
        self.expanded_apps.clear()
        self.refresh_data()
        if self.view_selector.get() == "History & Reports":
            self.build_history_tab()

    def _manual_sync_and_refresh(self):
        """Flush local tracker buffer, refresh UI, and trigger Google Drive sync if connected."""
        if self.tracker:
            self.tracker.commit_buffer_to_db()
        self.refresh_data()
        if cloud_sync.is_connected():
            self._run_cloud_sync_async(manual=True)

    def _schedule_cloud_sync(self):
        """Run Google Drive sync once per hour while connected."""
        if cloud_sync.is_connected():
            self._run_cloud_sync_async(manual=False)
        self.after(cloud_sync.SYNC_INTERVAL_SECONDS * 1000, self._schedule_cloud_sync)

    def _run_cloud_sync_async(self, manual=False):
        """Run cloud_sync.sync_now on a background thread and refresh UI when done."""
        if self._sync_in_progress:
            return
        self._sync_in_progress = True

        if manual and hasattr(self, "gdrive_status_label") and self.gdrive_status_label.winfo_exists():
            self.gdrive_status_label.configure(text="Syncing with Google Drive...", text_color="#3b82f6")

        def worker():
            if self.tracker:
                self.tracker.commit_buffer_to_db()
            ok, msg = cloud_sync.sync_now(self.db_path)

            def on_done():
                self._sync_in_progress = False
                self._refresh_device_filter_options()
                if ok:
                    self.refresh_data()
                    if self.view_selector.get() == "History & Reports":
                        self.build_history_tab()
                if self.view_selector.get() == "Settings":
                    self.build_settings_tab()
                elif manual and not ok:
                    from tkinter import messagebox
                    messagebox.showerror("Google Drive Sync Error", msg)

            self.after(0, on_done)

        threading.Thread(target=worker, daemon=True).start()

    def _connect_google_drive(self):
        """Start browser OAuth2 login in a background thread."""
        if hasattr(self, "gdrive_status_label") and self.gdrive_status_label.winfo_exists():
            self.gdrive_status_label.configure(
                text="Waiting for Google sign-in in your browser...",
                text_color="#3b82f6",
            )

        def worker():
            ok, info = cloud_sync.connect_google_drive()

            def on_done():
                if ok:
                    self.build_settings_tab()
                    self._run_cloud_sync_async(manual=True)
                else:
                    if hasattr(self, "gdrive_status_label") and self.gdrive_status_label.winfo_exists():
                        self.gdrive_status_label.configure(
                            text=f"Sign-in failed: {info}",
                            text_color="#ef4444",
                        )

            self.after(0, on_done)

        threading.Thread(target=worker, daemon=True).start()

    def _disconnect_google_drive(self):
        """Disconnect Google Drive sync."""
        cloud_sync.disconnect_google_drive()
        self.build_settings_tab()
