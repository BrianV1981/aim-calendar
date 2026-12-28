"""Unit tests for A.I.M. Recorder (.m4a/.ogg) & Schema v2 .props sidecar + bookmarks ingestion (#44)."""

import json
import os
import tempfile
import unittest
import zipfile

from core.batch_diarize import (
    SUPPORTED_AUDIO_EXTENSIONS,
    format_diarized_markdown,
    is_supported_audio_file,
    select_and_order_amr_files,
)
from core.batch_ingest import (
    format_bookmark_offset,
    format_location,
    format_obsidian_markdown,
    get_metadata,
)
from core.ingest_receiver import ReceiverConfig, process_delta_bundle
from core.ingest_sms import ingest_diarized_transcripts


class TestAimRecorderSchemaV2(unittest.TestCase):
    def test_audio_extension_filters_include_amr_m4a_ogg_flac(self):
        self.assertEqual(SUPPORTED_AUDIO_EXTENSIONS, (".amr", ".m4a", ".ogg", ".flac"))
        self.assertTrue(is_supported_audio_file("phone_20261228-173000_test.m4a"))
        self.assertTrue(is_supported_audio_file("memo_20261228-173000_note.OGG"))
        self.assertTrue(is_supported_audio_file("memo_20261228-173000_lossless.FLAC"))
        self.assertTrue(is_supported_audio_file("phone_20261228-173000_legacy.amr"))
        self.assertFalse(is_supported_audio_file("phone_20261228-173000_test.json"))

        with tempfile.TemporaryDirectory() as tmpdir:
            for name, size in (
                ("big.flac", 8000),
                ("medium_m4a.m4a", 4000),
                ("small.ogg", 500),
                ("mid.amr", 1500),
                ("sidecar.json", 100),
            ):
                with open(os.path.join(tmpdir, name), "wb") as f:
                    f.write(b"x" * size)

            self.assertEqual(
                select_and_order_amr_files(tmpdir, sort_by_size=True),
                ["small.ogg", "mid.amr", "medium_m4a.m4a", "big.flac"],
            )

    def test_receiver_counts_m4a_ogg_flac_and_amr_plus_bookmark_media(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            zip_path = os.path.join(tmpdir, "delta_prod_v21.zip")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("audio/TalkerACR/All/phone_20261228-173000_17275551234.m4a", b"m4a-bytes")
                zf.writestr("audio/TalkerACR/All/memo_20261228-173500_walkthrough.ogg", b"ogg-bytes")
                zf.writestr("audio/TalkerACR/All/memo_20261228-173800_studio.flac", b"flac-bytes")
                zf.writestr("audio/TalkerACR/All/phone_20261228-174000_legacy.amr", b"amr-bytes")
                zf.writestr(
                    "audio/TalkerACR/All/.props/phone_20261228-173000_17275551234.json",
                    json.dumps({"schema_version": "2.1", "source_type": "cellular"}),
                )
                zf.writestr(
                    "audio/TalkerACR/All/.props/media/memo_20261228-173800_studio_42000.jpg",
                    b"\xff\xd8\xff\xe0fake-jpeg-bytes",
                )

            cfg = ReceiverConfig(
                inbox_dir=os.path.join(tmpdir, "inbox"),
                staging_dir=os.path.join(tmpdir, "staging"),
                notes_dir=os.path.join(tmpdir, "daily_notes"),
                media_dir=os.path.join(tmpdir, "media"),
                audio_dir=os.path.join(tmpdir, "TalkerACR", "All"),
                prod_devices={"prod-primary"},
                cleanup_prod_staging=True,
            )

            res = process_delta_bundle(zip_path, "prod-primary", cfg)
            self.assertEqual(res["target"], "production")
            self.assertEqual(res["audio_copied"], 4)
            self.assertTrue(os.path.isfile(os.path.join(cfg.audio_dir, "memo_20261228-173800_studio.flac")))
            self.assertTrue(
                os.path.isfile(
                    os.path.join(cfg.audio_dir, ".props", "media", "memo_20261228-173800_studio_42000.jpg")
                )
            )

    def test_schema_v2_sidecar_parsing_formatting_and_diarize_preservation(self):
        self.assertEqual(format_bookmark_offset(0), "00:00")
        self.assertEqual(format_bookmark_offset(95_000), "01:35")
        self.assertEqual(format_bookmark_offset(3_665_000), "01:01:05")

        with tempfile.TemporaryDirectory() as tmpdir:
            props_dir = os.path.join(tmpdir, ".props")
            os.makedirs(props_dir)
            stem = "memo_20261228-141500_job_walkthrough"
            sidecar = {
                "schema_version": "2.0",
                "recorder": "aim-recorder",
                "recorder_version": "0.2.0",
                "source_type": "memo",
                "direction": "memo",
                "contact_name": "Belleair Walkthrough",
                "phone_number": "+15550190199",
                "started_at_iso": "2026-12-28T19:15:00Z",
                "duration_ms": 185000,
                "codec": "aac_m4a",
                "bitrate_bps": 48000,
                "sample_rate_hz": 32000,
                "dsp_agc_db": 14,
                "sha256": "a" * 64,
                "notes": "Bi-weekly soft wash + purified windows",
                "bookmarks": [
                    {"offset_ms": 125000, "label": "Pool patio estimate"},
                    {"offset_ms": 42000, "label": "Roof pitch check"},
                ],
            }
            with open(os.path.join(props_dir, f"{stem}.json"), "w", encoding="utf-8") as f:
                json.dump(sidecar, f)

            meta = get_metadata(f"{stem}.m4a", props_dir=props_dir)
            self.assertEqual(meta["source_type"], "memo")
            self.assertEqual(meta["recorder"], "aim-recorder")
            self.assertEqual(meta["duration"], "185.00s")
            self.assertEqual(meta["callee"], "Belleair Walkthrough (+15550190199)")
            self.assertEqual([b["label"] for b in meta["bookmarks"]], ["Roof pitch check", "Pool patio estimate"])

            draft_md = format_obsidian_markdown(meta, "[0.00s -> 4.00s] Checking the roof pitch now.\n")
            self.assertIn("source_type: memo", draft_md)
            self.assertIn("tags: [voice-memo, aim-recorder]", draft_md)
            self.assertIn("## Notes\n\nBi-weekly soft wash + purified windows", draft_md)
            self.assertIn("- [00:42] Roof pitch check", draft_md)
            self.assertIn("- [02:05] Pool patio estimate", draft_md)

            # Diarization preserves Schema v2 frontmatter, notes, and bookmarks above # Transcript
            diarized_md = format_diarized_markdown(
                draft_md, "[SPEAKER_00] [0.00s -> 4.00s] Checking the roof pitch now.\n"
            )
            self.assertIn("model: large-v3 + pyannote", diarized_md)
            self.assertIn("source_type: memo", diarized_md)
            self.assertIn("- [00:42] Roof pitch check", diarized_md)
            self.assertIn("[SPEAKER_00] [0.00s -> 4.00s] Checking the roof pitch now.", diarized_md)

    def test_daily_notes_interleaving_renders_memo_voip_notes_and_bookmarks(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            diarized_dir = os.path.join(tmpdir, "conversations_diarized")
            notes_dir = os.path.join(tmpdir, "conversations", "daily_notes")
            props_dir = os.path.join(tmpdir, "TalkerACR", "All", ".props")
            os.makedirs(diarized_dir)
            os.makedirs(notes_dir)
            os.makedirs(props_dir)

            # 1. Voice Memo with inline Notes + Bookmarks
            memo_md = (
                "---\n"
                "platform: memo\n"
                "date: 20261228-141500\n"
                'contact: "Belleair Walkthrough"\n'
                "duration: 185.00s\n"
                "source_type: memo\n"
                "recorder: aim-recorder\n"
                "tags: [voice-memo, aim-recorder]\n"
                "model: large-v3 + pyannote\n"
                "---\n\n"
                "## Notes\n\n"
                "Bi-weekly soft wash scope\n\n"
                "## Bookmarks\n\n"
                "- [00:42] Roof pitch check\n"
                "- [02:05] Pool patio estimate\n\n"
                "# Transcript\n\n"
                "[SPEAKER_00] [0.00s -> 4.00s] Checking the roof pitch now.\n"
            )
            with open(os.path.join(diarized_dir, "memo_20261228-141500_walkthrough.md"), "w", encoding="utf-8") as f:
                f.write(memo_md)

            # 2. VoIP call enriched via Schema v2 .props sidecar fallback
            voip_stem = "voip_whatsapp_20261228-153000_alex_client"
            with open(os.path.join(diarized_dir, f"{voip_stem}.md"), "w", encoding="utf-8") as f:
                f.write(
                    "---\nmodel: large-v3 + pyannote\n---\n\n# Transcript\n\n"
                    "[SPEAKER_01] [1.00s -> 5.00s] Sounds great, see you Thursday.\n"
                )
            with open(os.path.join(props_dir, f"{voip_stem}.json"), "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "schema_version": "2.0",
                        "source_type": "voip",
                        "voip_app": "whatsapp",
                        "contact_name": "Alex Client",
                        "phone_number": "+15550199999",
                        "duration_ms": 62000,
                        "notes": "Confirmed Thursday 9am",
                        "bookmarks": [{"offset_ms": 15000, "label": "Confirmed arrival window"}],
                    },
                    f,
                )

            count = ingest_diarized_transcripts(
                transcripts_dir=diarized_dir,
                output_dir=notes_dir,
                props_dir=props_dir,
            )
            self.assertEqual(count, 2)

            with open(os.path.join(notes_dir, "2026-12-28.md"), "r", encoding="utf-8") as nf:
                day_note = nf.read()
            self.assertIn("**[02:15 PM] Voice Memo** (Belleair Walkthrough)", day_note)
            self.assertIn("> Notes: Bi-weekly soft wash scope", day_note)
            self.assertIn("> Bookmark [00:42] Roof pitch check", day_note)
            self.assertIn("> Bookmark [02:05] Pool patio estimate", day_note)

            self.assertIn("**[03:30 PM] VoIP Call Transcript (whatsapp)** (Alex Client (+15550199999))", day_note)
            self.assertIn("> Notes: Confirmed Thursday 9am", day_note)
            self.assertIn("> Bookmark [00:15] Confirmed arrival window", day_note)

    def test_schema_v21_geotags_bookmark_photos_and_traversal_guard(self):
        # Location validation rejects out-of-range coordinates
        self.assertIsNone(format_location({"lat": 99.0, "lon": -82.4}))
        loc = format_location({"lat": 27.9506, "lon": -82.4572, "accuracy_m": 12.5, "label": "Tampa, FL"})
        self.assertIsNotNone(loc)
        self.assertEqual(loc["display"], "Tampa, FL (27.9506, -82.4572 ±12m)")

        with tempfile.TemporaryDirectory() as tmpdir:
            audio_dir = os.path.join(tmpdir, "TalkerACR", "All")
            props_dir = os.path.join(audio_dir, ".props")
            props_media = os.path.join(props_dir, "media")
            diarized_dir = os.path.join(tmpdir, "conversations_diarized")
            notes_dir = os.path.join(tmpdir, "conversations", "daily_notes")
            media_dir = os.path.join(tmpdir, "conversations", "media")
            for d in (props_media, diarized_dir, notes_dir):
                os.makedirs(d, exist_ok=True)

            stem = "memo_20261228-161000_site_inspection"
            photo_name = f"{stem}_42000.jpg"
            with open(os.path.join(props_media, photo_name), "wb") as pf:
                pf.write(b"\xff\xd8\xff\xe0test-roof-photo")

            sidecar = {
                "schema_version": "2.1",
                "recorder": "aim-recorder",
                "recorder_version": "0.5.0",
                "source_type": "memo",
                "direction": "memo",
                "contact_name": "Site Inspection",
                "started_at_iso": "2026-12-28T21:10:00Z",
                "duration_ms": 90000,
                "codec": "flac_lossless",
                "location": {
                    "lat": 27.9506,
                    "lon": -82.4572,
                    "accuracy_m": 12.5,
                    "label": "Tampa, FL",
                },
                "notes": "Front fascia has algae streaks",
                "bookmarks": [
                    {
                        "offset_ms": 42000,
                        "label": "Roof ridge photo",
                        "attachment": f".props/media/{photo_name}",
                    },
                    {
                        "offset_ms": 60000,
                        "label": "Traversal attempt ignored",
                        "attachment": "../../../etc/passwd",
                    },
                ],
            }
            with open(os.path.join(props_dir, f"{stem}.json"), "w", encoding="utf-8") as sf:
                json.dump(sidecar, sf)

            meta = get_metadata(f"{stem}.flac", props_dir=props_dir)
            self.assertEqual(meta["location"]["label"], "Tampa, FL")
            self.assertEqual(meta["bookmarks"][0]["attachment"], f".props/media/{photo_name}")
            self.assertEqual(meta["bookmarks"][1]["attachment"], "")  # traversal sanitized out

            draft_md = format_obsidian_markdown(meta, "[0.00s -> 3.00s] Inspecting the front roof.\n")
            diarized_md = format_diarized_markdown(
                draft_md, "[SPEAKER_00] [0.00s -> 3.00s] Inspecting the front roof.\n"
            )
            with open(os.path.join(diarized_dir, f"{stem}.md"), "w", encoding="utf-8") as df:
                df.write(diarized_md)

            count = ingest_diarized_transcripts(
                transcripts_dir=diarized_dir,
                output_dir=notes_dir,
                props_dir=props_dir,
                media_dir=media_dir,
            )
            self.assertEqual(count, 1)

            with open(os.path.join(notes_dir, "2026-12-28.md"), "r", encoding="utf-8") as nf:
                day_note = nf.read()

            self.assertIn("Location: Tampa, FL (27.9506, -82.4572 ±12m)", day_note)
            self.assertIn("https://maps.google.com/?q=27.950600,-82.457200", day_note)
            self.assertIn("> Bookmark [00:42] Roof ridge photo", day_note)
            self.assertIn("![Bookmark Photo [00:42] Roof ridge photo](../media/bookmark_", day_note)
            self.assertNotIn("etc/passwd", day_note)
            copied_files = os.listdir(media_dir)
            self.assertEqual(len(copied_files), 1)
            self.assertTrue(copied_files[0].endswith(photo_name))

    def test_schema_v2_prefers_started_at_iso_local_time_over_utc_filename(self):
        """Schema v2 started_at_iso converted to local time overrides raw UTC filename timestamps."""
        from datetime import datetime

        with tempfile.TemporaryDirectory() as tmpdir:
            props_dir = os.path.join(tmpdir, ".props")
            os.makedirs(props_dir, exist_ok=True)
            stem = "memo_20261228-165850_utc_named"
            iso_val = "2026-12-28T16:58:55Z"
            with open(os.path.join(props_dir, f"{stem}.json"), "w", encoding="utf-8") as sf:
                json.dump(
                    {
                        "schema_version": "2.0",
                        "recorder": "aim-recorder",
                        "source_type": "memo",
                        "started_at_iso": iso_val,
                        "duration_ms": 12000,
                    },
                    sf,
                )
            meta = get_metadata(f"{stem}.m4a", props_dir=props_dir)
            expected_local = datetime.fromisoformat("2026-12-28T16:58:55+00:00").astimezone().strftime("%Y%m%d-%H%M%S")
            self.assertEqual(meta["date"], expected_local)


if __name__ == "__main__":
    unittest.main()
