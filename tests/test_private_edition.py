import unittest
from pathlib import Path

import app_version


ROOT = Path(__file__).resolve().parents[1]


class PrivateEditionTests(unittest.TestCase):
    def test_runtime_channel_uses_private_edition_name(self):
        self.assertEqual(app_version.CHANNEL, "私人版")

    def test_page_does_not_render_announcement_or_inbox_controls(self):
        html = (ROOT / "web/index.html").read_text(encoding="utf-8")
        desktop = (ROOT / "desktop.py").read_text(encoding="utf-8")
        application = (ROOT / "web/app.js").read_text(encoding="utf-8")
        theme = (ROOT / "web/ui-theme.js").read_text(encoding="utf-8")
        api = (ROOT / "app.py").read_text(encoding="utf-8")
        database = (ROOT / "database.py").read_text(encoding="utf-8")
        for element_id in ("announcement-button", "announcement-dialog"):
            self.assertNotIn(element_id, html)
        for legacy_feature in ("NoticeService", "AnnouncementService", "/api/announcement", "updates.js"):
            self.assertNotIn(legacy_feature, desktop)
        for legacy_feature in ("maybeAutoAnnouncement", "/api/announcement", "announcement-dialog"):
            self.assertNotIn(legacy_feature, application)
        self.assertNotIn("announcement-button", theme)
        self.assertNotIn("confirm-announcement", theme)
        self.assertNotIn("/api/announcement", api)
        self.assertNotIn("get_announcement", database)

    def test_native_installer_description_uses_private_edition_name(self):
        builder = (ROOT / "tools/build_macos_app.py").read_text(encoding="utf-8")
        self.assertIn("私人版 v{version}", builder)
        self.assertNotIn("共享版 v{version}", builder)

    def test_migration_text_uses_private_edition_name(self):
        migration = (ROOT / "web/migration.js").read_text(encoding="utf-8")
        launcher = (ROOT / "launcher_macos.py").read_text(encoding="utf-8")
        self.assertNotIn("共享版", migration)
        self.assertNotIn("本共享版", launcher)


if __name__ == "__main__":
    unittest.main()
