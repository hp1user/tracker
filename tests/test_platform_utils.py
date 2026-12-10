import os
import tempfile
import unittest

import database
import platform_utils


class TestCrossPlatformSupport(unittest.TestCase):
    def test_extract_project_name_supports_macos_and_windows_names(self):
        self.assertEqual(
            database.extract_project_name("Unity", "MyGame - MainScene - Mac - Unity 2022.3"),
            "MyGame",
        )
        self.assertEqual(
            database.extract_project_name("Unity.exe", "MyGame - MainScene - Windows - Unity 2022.3"),
            "MyGame",
        )
        self.assertEqual(
            database.extract_project_name("Blender", "Blender [character.blend]"),
            "character.blend",
        )
        self.assertEqual(
            database.extract_project_name("maya.exe", r"Autodesk Maya 2024: C:\Scenes\Jade.mb --- Orphan_Plane"),
            "Jade.mb",
        )
        self.assertEqual(
            database.extract_project_name("maya.exe", r"C:\Scenes\Jade.mb* --- pCylinder1.e[5:9] - Autodesk Maya 2024"),
            "Jade.mb",
        )
        self.assertEqual(
            database.extract_project_name("maya.exe", r"Autodesk Maya 2024: C:\Scenes\jade01.mb --- pPlane1"),
            "jade01.mb",
        )
        self.assertEqual(
            database.extract_project_name("maya.exe", "Autodesk Maya 2024: untitled --- pCube1"),
            "Unsaved",
        )

    def test_browser_highlights_include_macos_browsers(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "test.db")
            database.init_db(db_path)
            database.set_app_category(db_path, "safari", "Productivity")
            database.set_app_category(db_path, "google chrome", "Productivity")
            database.save_usage(
                db_path,
                [
                    ("2026-12-09", "Safari", "OpenAI - GitHub", 120),
                    ("2026-12-09", "Google Chrome", "Python Tutorial - YouTube", 60),
                ],
            )
            highlights = database.get_browser_highlights(db_path, "2026-12-09")
            by_platform = {item["platform"]: item["duration"] for item in highlights}
            self.assertEqual(by_platform.get("GitHub"), 120)
            self.assertEqual(by_platform.get("YouTube"), 60)

    def test_platform_utils_basic_calls(self):
        self.assertTrue(os.path.isdir(platform_utils.get_config_dir()))
        self.assertGreaterEqual(platform_utils.get_idle_duration(), 0.0)
        self.assertIsInstance(platform_utils.get_open_window_exes(), list)
        self.assertIsInstance(platform_utils.get_startup_label(), str)


if __name__ == "__main__":
    unittest.main()
