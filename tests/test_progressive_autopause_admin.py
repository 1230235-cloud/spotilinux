import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from PyQt6.QtWidgets import QApplication

from audio_engine import AudioEngine, _is_external_or_headphone_desc, _is_speaker_desc
from gdrive_sync import (
    collect_shared_cloud_playlists,
    is_admin_account,
    merge_shared_cloud_playlists_into_account,
)
from storage import LibraryStore
from vinyl_view import VinylDiscWidget, VinylStandbyOverlay


class TestProgressiveBootAutoPauseAndAdmin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication(sys.argv)

    def test_progressive_deferred_catalog_load(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_dir = base / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            (data_dir / "library.json").write_text(
                json.dumps({
                    "volume": 65,
                    "user_account": {"email": "jr.lister.2005@gmail.com", "role": "admin", "is_admin": True},
                    "tracks": {
                        "gd_abc1234567": {
                            "id": "gd_abc1234567",
                            "filepath": "gdrive://abc1234567",
                            "title": "Test Cloud Song",
                            "artist": "Tester",
                            "album": "Cloud",
                            "genre": "Cloud Music",
                            "year": "2026",
                            "duration": 180.0,
                            "cover_path": "",
                            "dominant_color": [30, 215, 96],
                            "added_at": 1000.0,
                        }
                    },
                    "playlists": {
                        "pl_1": {
                            "id": "pl_1",
                            "name": "Cloud Mix",
                            "description": "en la nube",
                            "track_ids": ["gd_abc1234567"],
                            "is_cloud": True,
                        }
                    },
                    "track_video_map": {
                        "gd_abc1234567": {"video_drive_id": "vid_999", "video_name": "test.mp4", "status": "verified"}
                    },
                }),
                encoding="utf-8",
            )

            # Etapa 0: carga mínima sin hidratar catálogo
            store = LibraryStore(base, defer_catalog_load=True)
            self.assertFalse(store._catalog_loaded)
            self.assertEqual(store.volume, 65)
            self.assertEqual(len(store.tracks), 0)
            self.assertTrue(is_admin_account(store.user_account))

            # Etapa 1: hidratación en segundo plano
            snap = store.build_catalog_snapshot_offthread()
            store.apply_catalog_snapshot(snap)
            self.assertTrue(store._catalog_loaded)
            self.assertIn("gd_abc1234567", store.tracks)
            self.assertIn("pl_1", store.playlists)
            self.assertEqual(store.track_video_map["gd_abc1234567"]["video_drive_id"], "vid_999")

    def test_idle_timers_stopped_at_startup(self):
        with tempfile.TemporaryDirectory() as td:
            engine = AudioEngine(Path(td) / "eq", start_hardware_monitors=False)
            self.assertFalse(engine.vis_timer.isActive())

            disc = VinylDiscWidget()
            self.assertFalse(disc._anim_timer.isActive())
            disc.set_playing(True)
            self.assertTrue(disc._anim_timer.isActive())

    def test_auto_pause_on_audio_route_lost(self):
        self.assertTrue(_is_external_or_headphone_desc("Sony WH-1000XM5 Bluetooth"))
        self.assertTrue(_is_external_or_headphone_desc("analog-output-headphones"))
        self.assertTrue(_is_speaker_desc("Built-in Audio Analog Stereo Speaker"))

        with tempfile.TemporaryDirectory() as td:
            engine = AudioEngine(Path(td) / "eq", start_hardware_monitors=False)
            engine.is_playing = MagicMock(return_value=True)
            engine.pause = MagicMock()
            reasons = []
            engine.audio_route_paused.connect(lambda r: reasons.append(r))

            engine._handle_audio_route_lost("Audífonos Bluetooth desconectados")
            engine.pause.assert_called_once()
            self.assertEqual(reasons, ["Audífonos Bluetooth desconectados"])

    def test_admin_role_and_video_map_priority(self):
        self.assertTrue(is_admin_account({"email": "jr.lister.2005@gmail.com"}))
        self.assertFalse(is_admin_account({"email": "usuario_normal@gmail.com"}))

        with tempfile.TemporaryDirectory() as td:
            overlay = VinylStandbyOverlay(Path(td))
            self.assertFalse(overlay.video_enabled)
            vmap = {
                "gd_track1": {"video_drive_id": "vid_xyz789", "video_name": "official.mp4", "status": "verified"},
                "gd_track2": {"video_drive_id": "", "video_name": "", "status": "none"},
            }
            res1 = overlay.find_video_for_track("gdrive://track1", "Song 1", "Artist", track_id="gd_track1", track_video_map=vmap)
            self.assertIsInstance(res1, str)
            self.assertIn("vid_xyz789", res1)

            res2 = overlay.find_video_for_track("gdrive://track2", "Song 2", "Artist", track_id="gd_track2", track_video_map=vmap)
            self.assertIsNone(res2)

    def test_cloud_playlists_shared_across_all_accounts(self):
        db = {
            "accounts": {
                "jr.lister.2005@gmail.com": {
                    "username": "Lister (Admin)",
                    "role": "admin",
                    "playlists": [
                        {
                            "id": "pl_admin_new",
                            "name": "Mix Anime Nube",
                            "description": "Playlist generada desde cola de descargas (en la Nube)",
                            "is_cloud": True,
                            "track_ids": ["gd_song11111111", "gd_song22222222"],
                        }
                    ],
                },
                "lis.gar.2005@gmail.com": {
                    "username": "Maomao",
                    "playlists": [
                        {
                            "id": "pl_personal",
                            "name": "Solo Mia",
                            "description": "Personal",
                            "is_cloud": False,
                            "track_ids": ["gd_song33333333"],
                        }
                    ],
                },
            },
            "global_cloud_playlists": [],
        }
        shared = collect_shared_cloud_playlists(db)
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0]["name"], "Mix Anime Nube")
        self.assertEqual(shared[0]["track_ids"], ["gd_song11111111", "gd_song22222222"])

        other_pls = merge_shared_cloud_playlists_into_account(
            db["accounts"]["lis.gar.2005@gmail.com"]["playlists"],
            shared,
        )
        names = [p["name"] for p in other_pls]
        self.assertIn("Solo Mia", names)
        self.assertIn("Mix Anime Nube", names)

    def test_storage_load_preserves_unhydrated_gd_track_ids_in_playlists(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_dir = base / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            (data_dir / "library.json").write_text(
                json.dumps({
                    "tracks": {},
                    "liked_ids": ["gd_remote_liked_1"],
                    "playlists": {
                        "pl_user": {
                            "id": "pl_user",
                            "name": "Mao1",
                            "description": "",
                            "track_ids": ["gd_remote_song_1", "gd_remote_song_2"],
                            "is_cloud": False,
                        }
                    },
                }),
                encoding="utf-8",
            )
            store = LibraryStore(base, defer_catalog_load=False)
            self.assertEqual(store.playlists["pl_user"].track_ids, ["gd_remote_song_1", "gd_remote_song_2"])
            self.assertEqual(store.liked_ids, ["gd_remote_liked_1"])

            store2 = LibraryStore(base, defer_catalog_load=True)
            snap = store2.build_catalog_snapshot_offthread()
            self.assertEqual(snap["playlists"]["pl_user"].track_ids, ["gd_remote_song_1", "gd_remote_song_2"])


if __name__ == "__main__":
    unittest.main()
