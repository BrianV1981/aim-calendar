#!/usr/bin/env python3
"""
Unit tests for OOM-safe chunked transcription in core/batch_ingest.py (Issue #33).
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

from core.batch_ingest import transcribe_audio_file


class FakeWhisperModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def transcribe(self, audio_path, beam_size=5):
        self.calls.append((audio_path, beam_size))
        segs = self.responses.pop(0) if self.responses else []
        return iter(segs), SimpleNamespace(language="en")


class TestBatchIngestChunking(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="aim_test_ingest_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_short_call_transcribes_directly_without_ffmpeg_chunking(self):
        amr_path = os.path.join(self.temp_dir, "short_call.amr")
        with open(amr_path, "wb") as f:
            f.write(b"#!AMR\n")

        extract_called = []

        def fake_extract(*args, **kwargs):
            extract_called.append((args, kwargs))

        model = FakeWhisperModel([
            [SimpleNamespace(start=1.25, end=4.5, text=" Hello world.")]
        ])

        out = transcribe_audio_file(
            amr_path=amr_path,
            wav_prefix=os.path.join(self.temp_dir, "short_call"),
            whisper_model=model,
            chunk_seconds=600,
            extract_fn=fake_extract,
            duration_fn=lambda p: 120.0,
        )

        self.assertEqual(len(extract_called), 0, "Short calls must skip ffmpeg chunking.")
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(model.calls[0][0], amr_path)
        self.assertIn("[1.25s -> 4.50s]  Hello world.", out)

    def test_long_call_splits_into_chunks_offsets_timestamps_and_cleans_temp_wavs(self):
        amr_path = os.path.join(self.temp_dir, "long_4hr_call.amr")
        wav_prefix = os.path.join(self.temp_dir, "long_4hr_call")
        with open(amr_path, "wb") as f:
            f.write(b"#!AMR\n")

        created_chunks = []

        def fake_extract(src, dst, start_sec=0.0, length_sec=None):
            created_chunks.append((dst, start_sec, length_sec))
            with open(dst, "wb") as f:
                f.write(b"RIFFfakewav")

        model = FakeWhisperModel([
            [SimpleNamespace(start=2.0, end=5.0, text=" First chunk.")],
            [SimpleNamespace(start=10.5, end=14.0, text=" Second chunk.")],
            [SimpleNamespace(start=1.0, end=3.25, text=" Final chunk.")],
        ])

        out = transcribe_audio_file(
            amr_path=amr_path,
            wav_prefix=wav_prefix,
            whisper_model=model,
            chunk_seconds=600,
            extract_fn=fake_extract,
            duration_fn=lambda p: 1250.0,  # 20.8 min -> 3 chunks (0..600, 600..1200, 1200..1250)
            wav_duration_fn=lambda p: 600.0,
        )

        self.assertEqual(len(created_chunks), 3)
        self.assertEqual([c[1] for c in created_chunks], [0.0, 600.0, 1200.0])
        self.assertIn("[2.00s -> 5.00s]  First chunk.\n", out)
        self.assertIn("[610.50s -> 614.00s]  Second chunk.\n", out)
        self.assertIn("[1201.00s -> 1203.25s]  Final chunk.\n", out)

        # Every temporary chunk WAV must be deleted after transcription
        for chunk_path, _, _ in created_chunks:
            self.assertFalse(os.path.exists(chunk_path), f"Temp WAV not cleaned up: {chunk_path}")

    def test_empty_eof_trailing_chunk_stops_loop_cleanly(self):
        amr_path = os.path.join(self.temp_dir, "eof_call.amr")
        wav_prefix = os.path.join(self.temp_dir, "eof_call")
        with open(amr_path, "wb") as f:
            f.write(b"#!AMR\n")

        def fake_extract(src, dst, start_sec=0.0, length_sec=None):
            with open(dst, "wb") as f:
                f.write(b"")

        wav_durations = [600.0, 0.0]

        def fake_wav_dur(_path):
            return wav_durations.pop(0)

        model = FakeWhisperModel([
            [SimpleNamespace(start=0.5, end=2.0, text=" Only first chunk.")],
            [SimpleNamespace(start=0.0, end=1.0, text=" Should never run.")],
        ])

        out = transcribe_audio_file(
            amr_path=amr_path,
            wav_prefix=wav_prefix,
            whisper_model=model,
            chunk_seconds=600,
            extract_fn=fake_extract,
            duration_fn=lambda p: 620.0,
            wav_duration_fn=fake_wav_dur,
        )

        self.assertEqual(len(model.calls), 1, "Empty trailing EOF chunk must not be transcribed.")
        self.assertIn("[0.50s -> 2.00s]  Only first chunk.", out)
        self.assertNotIn("Should never run", out)

    def test_direct_script_execution_sys_path(self):
        """Running core/batch_ingest.py directly without PYTHONPATH must resolve core imports."""
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        script_path = os.path.join(repo_root, "core", "batch_ingest.py")
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        result = subprocess.run(
            [sys.executable, script_path, "--help"],
            cwd=repo_root,
            env=clean_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, f"Direct execution failed: {result.stderr}")
        self.assertIn("--chunk-seconds", result.stdout)
        self.assertIn("--cpu-threads", result.stdout)


if __name__ == "__main__":
    unittest.main()
