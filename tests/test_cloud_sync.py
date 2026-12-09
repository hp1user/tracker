import os
import tempfile
import unittest

import cloud_sync
import database


class TestCloudSyncMerge(unittest.TestCase):
    def test_cross_device_merge_and_platform_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "tracker.db")
            database.init_db(db_path)

            # Local device (macOS in this test env) logs Blender
            database.set_app_category(db_path, "blender", "Productivity")
            database.set_app_track_details(db_path, "blender", True)
            database.save_usage(
                db_path,
                [("2026-12-09", "Blender", "Blender [mac_scene.blend]", 600)],
            )

            # Simulated Windows remote snapshot logs blender.exe and unity.exe
            remote_win = {
                "schema_version": 1,
                "device_id": "windows-pc-1234",
                "device_name": "DESKTOP-WIN",
                "platform": "windows",
                "usage": [
                    {
                        "date": "2026-12-09",
                        "exe_name": "blender.exe",
                        "window_title": "Blender [win_scene.blend]",
                        "category": "Productivity",
                        "track_details": 1,
                        "duration_seconds": 1200,
                    },
                    {
                        "date": "2026-12-09",
                        "exe_name": "unity.exe",
                        "window_title": "MyGame - Main - Windows - Unity 2022.3",
                        "category": "Productivity",
                        "track_details": 1,
                        "duration_seconds": 900,
                    },
                ],
            }
            database.import_remote_snapshots(db_path, [remote_win])

            # Combined total = 600 + 1200 + 900 = 2700
            self.assertEqual(database.get_today_total_time(db_path, "2026-12-09", "all"), 2700)
            self.assertEqual(database.get_today_total_time(db_path, "2026-12-09", "local"), 600)
            self.assertEqual(database.get_today_total_time(db_path, "2026-12-09", "windows-pc-1234"), 2100)
            self.assertEqual(database.get_today_total_time(db_path, "2026-12-09", "windows"), 2100)
            self.assertEqual(database.get_today_total_time(db_path, "2026-12-09", "macos"), 600)
            devices = database.get_remote_devices(db_path)
            self.assertEqual(len(devices), 1)
            self.assertEqual(devices[0]["device_name"], "DESKTOP-WIN")

            # blender + blender.exe merge into a single 'Blender'/'blender' entry of 1800s
            breakdown = database.get_today_app_breakdown(db_path, "2026-12-09", "all")
            by_lower = {row["exe_name"].lower(): row["duration"] for row in breakdown}
            self.assertEqual(by_lower["blender"], 1800)
            self.assertEqual(by_lower["unity"], 900)

            # Project breakdown combines both mac_scene.blend and win_scene.blend
            projects = database.get_project_breakdown_for_app(db_path, "2026-12-09", "blender", "all")
            proj_map = {p["project_name"]: p["duration"] for p in projects}
            self.assertEqual(proj_map["mac_scene.blend"], 600)
            self.assertEqual(proj_map["win_scene.blend"], 1200)

            # Export snapshot round-trip
            snap = database.export_local_snapshot(
                db_path,
                {"device_id": "mac-1", "device_name": "Mac", "platform": "macos"},
            )
            self.assertEqual(len(snap["usage"]), 1)
            self.assertEqual(snap["usage"][0]["duration_seconds"], 600)

    def test_cloud_sync_status_when_disconnected(self):
        status = cloud_sync.get_sync_status()
        self.assertIn("connected", status)


if __name__ == "__main__":
    unittest.main()
