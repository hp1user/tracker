import os
import sqlite3
import tempfile
import unittest

import database


class HistoryQueryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, 'tracker.db')
        database.init_db(self.db_path)

        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("INSERT INTO app_categories (exe_name, category) VALUES (?, ?)", ('chrome.exe', 'Productivity'))
            conn.execute("INSERT INTO app_categories (exe_name, category) VALUES (?, ?)", ('spotify.exe', 'Entertainment'))
            conn.commit()

            conn.execute(
                "INSERT INTO app_usage (date, exe_name, window_title, duration_seconds) VALUES (?, ?, ?, ?)",
                ('2024-01-08', 'chrome.exe', 'GitHub', 1800)
            )
            conn.execute(
                "INSERT INTO app_usage (date, exe_name, window_title, duration_seconds) VALUES (?, ?, ?, ?)",
                ('2024-02-15', 'chrome.exe', 'GitHub', 2400)
            )
            conn.execute(
                "INSERT INTO app_usage (date, exe_name, window_title, duration_seconds) VALUES (?, ?, ?, ?)",
                ('2024-02-15', 'spotify.exe', 'Playlist', 1200)
            )
            conn.execute(
                "INSERT INTO app_usage (date, exe_name, window_title, duration_seconds) VALUES (?, ?, ?, ?)",
                ('2024-03-01', 'chrome.exe', 'GitHub', 600)
            )
            conn.commit()
        finally:
            conn.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_all_time_total_and_breakdown_include_full_history(self):
        self.assertEqual(database.get_all_time_total(self.db_path), 6000)

        breakdown = database.get_all_time_breakdown(self.db_path)
        by_name = {row['exe_name']: row['duration'] for row in breakdown}
        self.assertEqual(by_name['chrome.exe'], 4800)
        self.assertEqual(by_name['spotify.exe'], 1200)


if __name__ == '__main__':
    unittest.main()
