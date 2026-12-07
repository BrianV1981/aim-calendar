import os
import tempfile
import unittest
import wave
from types import SimpleNamespace

from core.batch_diarize import (
    cleanup_stale_temp_wavs,
    compute_chunk_windows,
    diarize_and_transcribe_file,
    format_diarized_markdown,
    get_amr_exact_duration_seconds,
    get_wav_duration_seconds,
    select_and_order_amr_files,
)


def _write_wav(path, duration_sec, sample_rate=16000):
    nframes = int(round(duration_sec * sample_rate))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * nframes)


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
                _write_wav(dst, length_sec or 20.0)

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

    def test_get_amr_exact_duration_seconds_nb_wb_and_non_amr(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # AMR-NB: 50 frames of mode 7 (12.2 kbps, TOC=0x3c + 31 bytes) + 10 NO_DATA frames (TOC=0x7c) = 60 * 0.02 = 1.20s
            nb_path = os.path.join(tmpdir, "sample_nb.amr")
            with open(nb_path, "wb") as f:
                f.write(b"#!AMR\n")
                f.write((bytes([0x3C]) + b"\x00" * 31) * 50)
                f.write(bytes([0x7C]) * 10)
            self.assertAlmostEqual(get_amr_exact_duration_seconds(nb_path), 1.20, places=5)

            # AMR-WB: 25 frames of mode 0 (TOC=0x04 + 17 bytes) = 0.50s
            wb_path = os.path.join(tmpdir, "sample_wb.amr")
            with open(wb_path, "wb") as f:
                f.write(b"#!AMR-WB\n")
                f.write((bytes([0x04]) + b"\x00" * 17) * 25)
            self.assertAlmostEqual(get_amr_exact_duration_seconds(wb_path), 0.50, places=5)

            # Non-AMR returns None so caller falls back to ffprobe
            other_path = os.path.join(tmpdir, "not_amr.bin")
            with open(other_path, "wb") as f:
                f.write(b"RIFF1234")
            self.assertIsNone(get_amr_exact_duration_seconds(other_path))

    def test_get_wav_duration_seconds_handles_valid_empty_and_missing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            valid_wav = os.path.join(tmpdir, "valid.wav")
            empty_wav = os.path.join(tmpdir, "empty.wav")
            _write_wav(valid_wav, 2.5)
            _write_wav(empty_wav, 0.0)

            self.assertAlmostEqual(get_wav_duration_seconds(valid_wav), 2.5, places=4)
            self.assertEqual(get_wav_duration_seconds(empty_wav), 0.0)
            self.assertEqual(get_wav_duration_seconds(os.path.join(tmpdir, "missing.wav")), 0.0)

    def test_diarize_skips_empty_eof_trailing_chunk_without_crashing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            amr_path = os.path.join(tmpdir, "overestimated.amr")
            with open(amr_path, "wb") as f:
                f.write(b"fake-amr")
            wav_prefix = os.path.join(tmpdir, "overestimated")

            pipeline_calls = []

            def fake_extract(src, dst, start_sec=0.0, length_sec=None):
                # Simulate ffprobe overestimating a 597s file as 616s -> chunk 1 @600s has 0 frames
                _write_wav(dst, 10.0 if start_sec == 0.0 else 0.0)

            def fake_pipeline(wav_path):
                pipeline_calls.append(wav_path)
                if get_wav_duration_seconds(wav_path) <= 0.0:
                    raise RuntimeError("No audio frames were decoded")
                return _FakeAnnotation([(0.0, 10.0, "SPEAKER_00")])

            class _FakeWhisper:
                def transcribe(self, wav_path, **kwargs):
                    return [SimpleNamespace(start=1.0, end=3.0, text="Saved chunk zero.")], SimpleNamespace(language="en")

            text = diarize_and_transcribe_file(
                amr_path=amr_path,
                wav_prefix=wav_prefix,
                pipeline=fake_pipeline,
                whisper_model=_FakeWhisper(),
                chunk_seconds=600,
                extract_fn=fake_extract,
                duration_fn=lambda _: 616.0,
            )

            self.assertEqual(len(pipeline_calls), 1)
            self.assertIn("[SPEAKER_00] [1.00s -> 3.00s] Saved chunk zero.", text)
            self.assertFalse(os.path.exists(f"{wav_prefix}_temp_chunk_0.wav"))
            self.assertFalse(os.path.exists(f"{wav_prefix}_temp_chunk_1.wav"))

    def test_diarize_skips_pyannote_on_subsecond_tail_chunk_but_keeps_whisper(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            amr_path = os.path.join(tmpdir, "short_tail.amr")
            with open(amr_path, "wb") as f:
                f.write(b"fake-amr")
            wav_prefix = os.path.join(tmpdir, "short_tail")

            pipeline_calls = []

            def fake_extract(src, dst, start_sec=0.0, length_sec=None):
                _write_wav(dst, 10.0 if start_sec == 0.0 else 0.5)

            def fake_pipeline(wav_path):
                pipeline_calls.append(wav_path)
                return _FakeAnnotation([(0.0, 10.0, "SPEAKER_01")])

            class _FakeWhisper:
                def transcribe(self, wav_path, **kwargs):
                    if wav_path.endswith("_1.wav"):
                        return [SimpleNamespace(start=0.0, end=0.4, text="Bye.")], SimpleNamespace(language="en")
                    return [SimpleNamespace(start=1.0, end=2.0, text="Main call.")], SimpleNamespace(language="en")

            text = diarize_and_transcribe_file(
                amr_path=amr_path,
                wav_prefix=wav_prefix,
                pipeline=fake_pipeline,
                whisper_model=_FakeWhisper(),
                chunk_seconds=600,
                extract_fn=fake_extract,
                duration_fn=lambda _: 600.5,
            )

            self.assertEqual(len(pipeline_calls), 1)
            self.assertIn("[SPEAKER_01] [1.00s -> 2.00s] Main call.", text)
            self.assertIn("[Unknown] [600.00s -> 600.40s] Bye.", text)


if __name__ == "__main__":
    unittest.main()
