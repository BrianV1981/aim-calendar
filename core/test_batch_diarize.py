import os
import tempfile
import unittest
from types import SimpleNamespace

from core.batch_diarize import (
    cleanup_stale_temp_wavs,
    compute_chunk_windows,
    diarize_and_transcribe_file,
    format_diarized_markdown,
    select_and_order_amr_files,
)


class _FakeTurn:
    def __init__(self, start, end):
        self.start = start
        self.end = end


class _FakeAnnotation:
    def __init__(self, tracks):
        self._tracks = tracks

    def itertracks(self, yield_label=True):
        for start, end, label in self._tracks:
            yield (_FakeTurn(start, end), None, label)


class TestBatchDiarizeOOMSafeguards(unittest.TestCase):
    def test_compute_chunk_windows_short_and_long_calls(self):
        self.assertEqual(compute_chunk_windows(120.0, chunk_seconds=600), [(0.0, None)])
        self.assertEqual(compute_chunk_windows(600.0, chunk_seconds=600), [(0.0, None)])
        self.assertEqual(compute_chunk_windows(1500.0, chunk_seconds=0), [(0.0, None)])

        # 36-minute (2160s) call -> 4 chunks: 600, 600, 600, 360
        windows = compute_chunk_windows(2160.0, chunk_seconds=600)
        self.assertEqual(windows, [(0.0, 600.0), (600.0, 600.0), (1200.0, 600.0), (1800.0, 360.0)])

    def test_diarize_and_transcribe_file_chunks_and_offsets_timestamps(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            amr_path = os.path.join(tmpdir, "long_call.amr")
            with open(amr_path, "wb") as f:
                f.write(b"fake-amr")
            wav_prefix = os.path.join(tmpdir, "long_call")

            extracted = []

            def fake_extract(src, dst, start_sec=0.0, length_sec=None):
                extracted.append((start_sec, length_sec, dst))
                with open(dst, "wb") as wf:
                    wf.write(b"RIFF")

            def fake_pipeline(wav_path):
                return _FakeAnnotation([(0.0, 10.0, "SPEAKER_00"), (10.0, 20.0, "SPEAKER_01")])

            class _FakeWhisper:
                def transcribe(self, wav_path, **kwargs):
                    segs = [
                        SimpleNamespace(start=1.5, end=4.0, text="Hello there."),
                        SimpleNamespace(start=11.0, end=14.5, text="Hi back."),
                    ]
                    return segs, SimpleNamespace(language="en")

            text = diarize_and_transcribe_file(
                amr_path=amr_path,
                wav_prefix=wav_prefix,
                pipeline=fake_pipeline,
                whisper_model=_FakeWhisper(),
                chunk_seconds=600,
                extract_fn=fake_extract,
                duration_fn=lambda _: 1250.0,  # 3 chunks: 0..600, 600..1200, 1200..1250
            )

            self.assertEqual(len(extracted), 3)
            self.assertIn("[SPEAKER_00] [1.50s -> 4.00s] Hello there.", text)
            self.assertIn("[SPEAKER_01] [611.00s -> 614.50s] Hi back.", text)
            self.assertIn("[SPEAKER_00] [1201.50s -> 1204.00s] Hello there.", text)

            # Every temporary chunk WAV must be deleted immediately after processing
            for _, _, dst in extracted:
                self.assertFalse(os.path.exists(dst))

    def test_select_and_order_amr_files_smallest_first(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, "big.amr"), "wb") as f:
                f.write(b"0" * 5000)
            with open(os.path.join(tmpdir, "small.amr"), "wb") as f:
                f.write(b"0" * 100)
            with open(os.path.join(tmpdir, "medium.amr"), "wb") as f:
                f.write(b"0" * 1000)
            with open(os.path.join(tmpdir, "ignore.txt"), "w") as f:
                f.write("x")

            self.assertEqual(select_and_order_amr_files(tmpdir, sort_by_size=True), ["small.amr", "medium.amr", "big.amr"])
            self.assertEqual(select_and_order_amr_files(tmpdir, sort_by_size=False), ["big.amr", "medium.amr", "small.amr"])

    def test_cleanup_stale_temp_wavs_only_removes_temp_wavs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            keep_amr = os.path.join(tmpdir, "call.amr")
            stale1 = os.path.join(tmpdir, "call_temp.wav")
            stale2 = os.path.join(tmpdir, "call_temp_chunk_0.wav")
            for p in (keep_amr, stale1, stale2):
                with open(p, "wb") as f:
                    f.write(b"data")

            removed = cleanup_stale_temp_wavs(tmpdir)
            self.assertEqual(removed, 2)
            self.assertTrue(os.path.exists(keep_amr))
            self.assertFalse(os.path.exists(stale1))
            self.assertFalse(os.path.exists(stale2))

    def test_format_diarized_markdown_injects_model_header(self):
        orig = "---\ndate: 20260901-113528\nstatus: golden\n---\n\n# Transcript\n\ndraft"
        rendered = format_diarized_markdown(orig, "[SPEAKER_00] [0.00s -> 2.00s] Hello\n")
        self.assertIn("model: large-v3 + pyannote", rendered)
        self.assertIn("[SPEAKER_00] [0.00s -> 2.00s] Hello", rendered)
        self.assertNotIn("draft", rendered)


if __name__ == "__main__":
    unittest.main()
