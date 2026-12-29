import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile

from core.ingest_receiver import (
    ReceiverConfig,
    create_receiver_server,
    process_delta_bundle,
)

# 1x1 PNG binary payload for binary MMS testing
DUMMY_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x04\x00\x00\x00\xb5\x1c\x0c\x02\x00\x00\x00\x0bIDATx\xdac\xfc"
    b"\xff\x1f\x00\x03\x03\x02\x00\xee\xd9\xaf\x9a\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_delta_zip(
    device_id: str = "dev-phone",
    bundle_id: str = "delta_dev-phone_20261226T120000Z",
    schema_version: str = "1.0",
    include_manifest: bool = True,
    extra_entries: dict = None,
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if include_manifest:
            manifest = {
                "schema_version": schema_version,
                "device_id": device_id,
                "bundle_id": bundle_id,
                "created_at": "2026-12-26T12:00:00Z",
                "watermarks": {
                    "sms_max_ts_ms": 1798286400000,
                    "mms_max_ts_sec": 1798286400,
                    "call_max_ts_ms": 1798286300000,
                },
                "counts": {"sms": 1, "mms": 1, "media": 1, "calls": 1, "audio": 1},
            }
            zf.writestr("manifest.json", json.dumps(manifest))

        sms_xml = (
            "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>\n"
            "<smses count=\"2\">\n"
            "  <sms protocol=\"0\" address=\"+15550190101\" date=\"1798286400000\" type=\"1\" "
            "body=\"Delta SMS hello!\" contact_name=\"Alex\" />\n"
            "  <mms date=\"1798286460000\" msg_box=\"1\" address=\"+15550190101\" contact_name=\"Alex\">\n"
            "    <parts>\n"
            "      <part seq=\"0\" ct=\"text/plain\" text=\"Photo attached via binary zip\" />\n"
            "      <part seq=\"1\" ct=\"image/png\" name=\"roof.png\" file=\"media/roof.png\" />\n"
            "    </parts>\n"
            "  </mms>\n"
            "</smses>\n"
        )
        calls_xml = (
            "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>\n"
            "<calls count=\"1\">\n"
            "  <call number=\"+15550190101\" duration=\"95\" type=\"2\" date=\"1798286300000\" contact_name=\"Alex\" />\n"
            "</calls>\n"
        )
        zf.writestr("sms/sms_delta.xml", sms_xml)
        zf.writestr("calls/calls_delta.xml", calls_xml)
        zf.writestr("media/roof.png", DUMMY_PNG_BYTES)
        zf.writestr("audio/TalkerACR/All/phone_20261226-090000__17275550101.amr", b"#!AMR\nfakeaudio")
        zf.writestr(
            "audio/TalkerACR/All/.props/phone_20261226-090000__17275550101.json",
            json.dumps({"duration": "95000", "callee": "+15550190101", "direction": "Outgoing"}),
        )
        for name, data in (extra_entries or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


class TestIngestReceiver(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="aim_test_receiver_")
        self.inbox_dir = os.path.join(self.test_dir, "delta_inbox")
        self.staging_dir = os.path.join(self.test_dir, "delta_staging")
        self.notes_dir = os.path.join(self.test_dir, "daily_notes")
        self.media_dir = os.path.join(self.test_dir, "media")
        self.audio_dir = os.path.join(self.test_dir, "TalkerACR", "All")
        self.token = "test-delta-secret-token-12345"

        self.config = ReceiverConfig(
            host="127.0.0.1",
            port=0,
            token=self.token,
            inbox_dir=self.inbox_dir,
            staging_dir=self.staging_dir,
            notes_dir=self.notes_dir,
            media_dir=self.media_dir,
            audio_dir=self.audio_dir,
            allowed_devices={"dev-phone", "prod-primary"},
            prod_devices={"prod-primary"},
            max_bundle_bytes=1024 * 1024,  # 1 MB for fast 413 test
            auto_ingest=False,
        )
        self.server = create_receiver_server(self.config)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _request(self, method: str, path: str, body: bytes = None, headers: dict = None):
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body,
            headers=headers or {},
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8")
            try:
                payload = json.loads(raw)
            except Exception:
                payload = {"raw": raw}
            return err.code, payload

    def test_health_endpoint(self):
        status, data = self._request("GET", "/api/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["service"], "aim-calendar-receiver")
        self.assertEqual(data["version"], "1.0")

    def test_auth_bearer_and_compat_webhook_header(self):
        zip_bytes = _make_delta_zip(device_id="dev-phone", bundle_id="delta_dev-phone_auth1")
        sha = hashlib.sha256(zip_bytes).hexdigest()

        # 1. Missing auth -> 401
        status, data = self._request(
            "POST",
            "/api/v1/delta",
            body=zip_bytes,
            headers={
                "Content-Type": "application/zip",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": "delta_dev-phone_auth1",
                "X-AIM-SHA256": sha,
            },
        )
        self.assertEqual(status, 401)
        self.assertEqual(data["code"], "unauthorized")

        # 2. Authorization: Bearer -> 200
        status, data = self._request(
            "POST",
            "/api/v1/delta",
            body=zip_bytes,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/zip",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": "delta_dev-phone_auth1",
                "X-AIM-SHA256": sha,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "accepted")
        self.assertEqual(data["sha256"], sha)
        self.assertFalse(data["duplicate"])

        # 3. Aim-Connect-Webhook-Secret compat header -> 200
        zip_bytes2 = _make_delta_zip(device_id="dev-phone", bundle_id="delta_dev-phone_auth2")
        sha2 = hashlib.sha256(zip_bytes2).hexdigest()
        status2, data2 = self._request(
            "POST",
            "/api/v1/delta",
            body=zip_bytes2,
            headers={
                "Aim-Connect-Webhook-Secret": self.token,
                "Content-Type": "application/zip",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": "delta_dev-phone_auth2",
                "X-AIM-SHA256": sha2,
            },
        )
        self.assertEqual(status2, 200)
        self.assertEqual(data2["status"], "accepted")
        self.assertEqual(data2["sha256"], sha2)

    def test_device_allowlist_and_path_traversal_rejection(self):
        zip_bytes = _make_delta_zip(device_id="rogue-phone", bundle_id="delta_rogue_1")
        sha = hashlib.sha256(zip_bytes).hexdigest()

        # Unlisted device -> 403
        status, data = self._request(
            "POST",
            "/api/v1/delta",
            body=zip_bytes,
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-AIM-Device-ID": "rogue-phone",
                "X-AIM-Bundle-ID": "delta_rogue_1",
                "X-AIM-SHA256": sha,
            },
        )
        self.assertEqual(status, 403)
        self.assertEqual(data["code"], "device_not_allowed")

        # Invalid path traversal slug -> 400
        status_bad, data_bad = self._request(
            "POST",
            "/api/v1/delta",
            body=zip_bytes,
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-AIM-Device-ID": "../etc",
                "X-AIM-Bundle-ID": "delta_rogue_1",
                "X-AIM-SHA256": sha,
            },
        )
        self.assertEqual(status_bad, 400)
        self.assertEqual(data_bad["code"], "invalid_device_id")

    def test_sha256_mismatch_zip_slip_manifest_and_413_guard(self):
        # 1. SHA-256 mismatch -> 400
        zip_bytes = _make_delta_zip(device_id="dev-phone", bundle_id="delta_dev-phone_badsha")
        status, data = self._request(
            "POST",
            "/api/v1/delta",
            body=zip_bytes,
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": "delta_dev-phone_badsha",
                "X-AIM-SHA256": "0" * 64,
            },
        )
        self.assertEqual(status, 400)
        self.assertEqual(data["code"], "sha256_mismatch")

        # 2. Zip-slip traversal inside ZIP -> 400
        evil_zip = _make_delta_zip(
            device_id="dev-phone",
            bundle_id="delta_dev-phone_zipslip",
            extra_entries={"../../evil.txt": b"pwned"},
        )
        status_zs, data_zs = self._request(
            "POST",
            "/api/v1/delta",
            body=evil_zip,
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": "delta_dev-phone_zipslip",
                "X-AIM-SHA256": hashlib.sha256(evil_zip).hexdigest(),
            },
        )
        self.assertEqual(status_zs, 400)
        self.assertEqual(data_zs["code"], "unsafe_zip_path")

        # 3. Missing manifest.json -> 400
        no_man_zip = _make_delta_zip(
            device_id="dev-phone",
            bundle_id="delta_dev-phone_noman",
            include_manifest=False,
        )
        status_nm, data_nm = self._request(
            "POST",
            "/api/v1/delta",
            body=no_man_zip,
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": "delta_dev-phone_noman",
                "X-AIM-SHA256": hashlib.sha256(no_man_zip).hexdigest(),
            },
        )
        self.assertEqual(status_nm, 400)
        self.assertEqual(data_nm["code"], "invalid_manifest")

        # 4. Oversized payload (> 1 MB test cap) -> 413
        big_payload = b"X" * (1024 * 1024 + 512)
        status_big, data_big = self._request(
            "POST",
            "/api/v1/delta",
            body=big_payload,
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": "delta_dev-phone_big",
                "X-AIM-SHA256": hashlib.sha256(big_payload).hexdigest(),
            },
        )
        self.assertEqual(status_big, 413)
        self.assertEqual(data_big["code"], "payload_too_large")

    def test_idempotent_duplicate_retry_and_conflict(self):
        bundle_id = "delta_dev-phone_idem1"
        zip_bytes = _make_delta_zip(device_id="dev-phone", bundle_id=bundle_id)
        sha = hashlib.sha256(zip_bytes).hexdigest()
        hdrs = {
            "Authorization": f"Bearer {self.token}",
            "X-AIM-Device-ID": "dev-phone",
            "X-AIM-Bundle-ID": bundle_id,
            "X-AIM-SHA256": sha,
        }

        s1, d1 = self._request("POST", "/api/v1/delta", body=zip_bytes, headers=hdrs)
        self.assertEqual(s1, 200)
        self.assertFalse(d1["duplicate"])
        self.assertEqual(d1["bytes_received"], len(zip_bytes))
        self.assertTrue(os.path.isfile(os.path.join(self.inbox_dir, "dev-phone", f"{bundle_id}.zip")))

        # Exact retry -> 200 with duplicate: true
        s2, d2 = self._request("POST", "/api/v1/delta", body=zip_bytes, headers=hdrs)
        self.assertEqual(s2, 200)
        self.assertTrue(d2["duplicate"])
        self.assertEqual(d2["sha256"], sha)

        # Conflicting SHA for same bundle_id -> 409
        other_zip = _make_delta_zip(device_id="dev-phone", bundle_id=bundle_id, extra_entries={"note.txt": b"diff"})
        s3, d3 = self._request(
            "POST",
            "/api/v1/delta",
            body=other_zip,
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": bundle_id,
                "X-AIM-SHA256": hashlib.sha256(other_zip).hexdigest(),
            },
        )
        self.assertEqual(s3, 409)
        self.assertEqual(d3["code"], "bundle_id_conflict")

    def test_delta_bundle_processing_and_prod_isolation(self):
        # 1. Dev device stays strictly isolated from production Daily Notes / TalkerACR
        dev_bundle = "delta_dev-phone_iso1"
        dev_zip = _make_delta_zip(device_id="dev-phone", bundle_id=dev_bundle)
        s_dev, _ = self._request(
            "POST",
            "/api/v1/delta",
            body=dev_zip,
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": dev_bundle,
                "X-AIM-SHA256": hashlib.sha256(dev_zip).hexdigest(),
            },
        )
        self.assertEqual(s_dev, 200)
        dev_path = os.path.join(self.inbox_dir, "dev-phone", f"{dev_bundle}.zip")
        res_dev = process_delta_bundle(dev_path, "dev-phone", self.config)
        self.assertEqual(res_dev["target"], "staging")
        self.assertFalse(os.path.exists(self.notes_dir), "Dev device must NEVER write to production notes_dir.")
        self.assertFalse(os.path.exists(self.audio_dir), "Dev device must NEVER write to production TalkerACR dir.")

        # 2. Production device ingests SMS, binary MMS (no Base64), Call Logs, and TalkerACR audio into prod
        prod_bundle = "delta_prod-primary_live1"
        prod_zip = _make_delta_zip(device_id="prod-primary", bundle_id=prod_bundle)
        s_prod, _ = self._request(
            "POST",
            "/api/v1/delta",
            body=prod_zip,
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-AIM-Device-ID": "prod-primary",
                "X-AIM-Bundle-ID": prod_bundle,
                "X-AIM-SHA256": hashlib.sha256(prod_zip).hexdigest(),
            },
        )
        self.assertEqual(s_prod, 200)
        prod_path = os.path.join(self.inbox_dir, "prod-primary", f"{prod_bundle}.zip")
        res_prod = process_delta_bundle(prod_path, "prod-primary", self.config)
        self.assertEqual(res_prod["target"], "production")
        self.assertEqual(res_prod["audio_copied"], 1)

        # Verify Daily Note has SMS, binary MMS image link, and Call log
        note_files = os.listdir(self.notes_dir)
        self.assertEqual(len(note_files), 1)
        with open(os.path.join(self.notes_dir, note_files[0]), "r", encoding="utf-8") as f:
            note_text = f.read()
        self.assertIn("Delta SMS hello!", note_text)
        self.assertIn("Photo attached via binary zip", note_text)
        self.assertIn("![MMS Image](", note_text)
        self.assertIn("Outgoing Call", note_text)

        # Verify binary MMS PNG saved with MD5 match
        media_files = os.listdir(self.media_dir)
        self.assertEqual(len(media_files), 1)
        with open(os.path.join(self.media_dir, media_files[0]), "rb") as f:
            self.assertEqual(f.read(), DUMMY_PNG_BYTES)

        # Verify TalkerACR .amr + .props/*.json copied verbatim
        self.assertTrue(os.path.isfile(os.path.join(self.audio_dir, "phone_20261226-090000__17275550101.amr")))
        self.assertTrue(os.path.isfile(os.path.join(self.audio_dir, ".props", "phone_20261226-090000__17275550101.json")))

        # Verify prod staging dir auto-cleaned while inbox ZIP remains durable
        self.assertTrue(res_prod["staging_cleaned"])
        self.assertFalse(os.path.exists(res_prod["extract_root"]))
        self.assertTrue(os.path.isfile(prod_path))
        # Dev staging dir stays intact for inspection
        self.assertTrue(os.path.isdir(res_dev["extract_root"]))

        # Verify .pending_pipeline.json recorded prod activity (and NOT dev activity)
        marker_path = os.path.join(self.inbox_dir, ".pending_pipeline.json")
        self.assertTrue(os.path.isfile(marker_path))
        with open(marker_path, "r", encoding="utf-8") as mf:
            marker = json.load(mf)
        self.assertEqual(marker["bundles"], 1)
        self.assertEqual(marker["sms_records"], 3)
        self.assertEqual(marker["audio_files"], 1)
        self.assertEqual(marker["last_device_id"], "prod-primary")

    def test_concurrent_prod_burst_uploads_serialized_safely(self):
        """6 parallel prod-primary bundles targeting the same Daily Note lose zero messages."""
        bundle_paths = []
        os.makedirs(os.path.join(self.inbox_dir, "prod-primary"), exist_ok=True)
        for idx in range(6):
            bid = f"delta_prod-primary_burst_{idx}"
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(
                    "manifest.json",
                    json.dumps({"schema_version": "1.0", "device_id": "prod-primary", "bundle_id": bid}),
                )
                ts_ms = 1798286400000 + idx * 60000
                sms_xml = (
                    "<?xml version='1.0' encoding='UTF-8' ?>\n"
                    f"<smses count=\"1\"><sms protocol=\"0\" address=\"+1555019010{idx}\" "
                    f"date=\"{ts_ms}\" type=\"1\" body=\"BurstMessage_{idx}\" contact_name=\"User{idx}\" /></smses>\n"
                )
                zf.writestr("sms/sms_delta.xml", sms_xml)
            zpath = os.path.join(self.inbox_dir, "prod-primary", f"{bid}.zip")
            with open(zpath, "wb") as f:
                f.write(buf.getvalue())
            bundle_paths.append(zpath)

        errors = []

        def _worker(p):
            try:
                process_delta_bundle(p, "prod-primary", self.config)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(p,)) for p in bundle_paths]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        note_files = os.listdir(self.notes_dir)
        self.assertEqual(len(note_files), 1)
        with open(os.path.join(self.notes_dir, note_files[0]), "r", encoding="utf-8") as f:
            note_text = f.read()
        for idx in range(6):
            self.assertIn(f"BurstMessage_{idx}", note_text)

        marker_path = os.path.join(self.inbox_dir, ".pending_pipeline.json")
        with open(marker_path, "r", encoding="utf-8") as mf:
            marker = json.load(mf)
        self.assertEqual(marker["bundles"], 6)
        self.assertEqual(marker["sms_records"], 6)

    def test_direct_cli_execution_without_pythonpath(self):
        script_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "ingest_receiver.py"))
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        proc = subprocess.run(
            [sys.executable, script_path, "--help"],
            capture_output=True,
            text=True,
            env=clean_env,
            cwd=tempfile.gettempdir(),
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr: {proc.stderr}")
        self.assertIn("--install-systemd", proc.stdout)

    def _raw_get(self, path: str, headers: dict = None):
        req = urllib.request.Request(f"{self.base_url}{path}", headers=headers or {}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, dict(err.headers.items()), err.read()

    def test_list_bundles_auth_validation_empty_and_sorted_listing(self):
        auth = {"Authorization": f"Bearer {self.token}"}

        # 1. Fail-closed auth (401 missing/bad, 503 unconfigured)
        st, _ = self._request("GET", "/api/v1/bundles?device_id=dev-phone")
        self.assertEqual(st, 401)
        st, _ = self._request("GET", "/api/v1/bundles?device_id=dev-phone", headers={"Authorization": "Bearer wrong"})
        self.assertEqual(st, 401)

        orig_tok = self.server.config.token
        try:
            self.server.config.token = ""
            st, data = self._request("GET", "/api/v1/bundles?device_id=dev-phone", headers=auth)
            self.assertEqual(st, 503)
            self.assertEqual(data["code"], "server_unconfigured")
        finally:
            self.server.config.token = orig_tok

        # 2. Device validation (400 missing/invalid, 403 disallowed)
        st, _ = self._request("GET", "/api/v1/bundles", headers=auth)
        self.assertEqual(st, 400)
        st, _ = self._request("GET", "/api/v1/bundles?device_id=../etc", headers=auth)
        self.assertEqual(st, 400)
        st, _ = self._request("GET", "/api/v1/bundles?device_id=rogue-phone", headers=auth)
        self.assertEqual(st, 403)

        # 3. Non-existent device directory -> 200 with empty bundles list (also verify compat secret header)
        st, data = self._request(
            "GET",
            "/api/v1/bundles?device_id=dev-phone",
            headers={"Aim-Connect-Webhook-Secret": self.token},
        )
        self.assertEqual(st, 200)
        self.assertEqual(data, {"status": "ok", "device_id": "dev-phone", "bundles": []})

        # 4. Upload 2 .zip bundles (intentionally out of order) + add .zip.aimenc + ignored junk/hidden/symlink
        z2 = _make_delta_zip(device_id="dev-phone", bundle_id="delta_dev-phone_20261228T120000Z")
        sha2 = hashlib.sha256(z2).hexdigest()
        st, _ = self._request(
            "POST",
            "/api/v1/delta",
            body=z2,
            headers={
                **auth,
                "Content-Type": "application/zip",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": "delta_dev-phone_20261228T120000Z",
                "X-AIM-SHA256": sha2,
            },
        )
        self.assertEqual(st, 200)

        z1 = _make_delta_zip(device_id="dev-phone", bundle_id="delta_dev-phone_20261227T080000Z")
        sha1 = hashlib.sha256(z1).hexdigest()
        st, _ = self._request(
            "POST",
            "/api/v1/delta",
            body=z1,
            headers={
                **auth,
                "Content-Type": "application/zip",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": "delta_dev-phone_20261227T080000Z",
                "X-AIM-SHA256": sha1,
            },
        )
        self.assertEqual(st, 200)

        dev_dir = os.path.join(self.inbox_dir, "dev-phone")
        enc_bytes = b"AIMENCv1" + os.urandom(128)
        with open(os.path.join(dev_dir, "delta_dev-phone_20261229T010000Z.zip.aimenc"), "wb") as ef:
            ef.write(enc_bytes)
        with open(os.path.join(dev_dir, ".hidden.zip"), "wb") as hf:
            hf.write(b"hidden")
        with open(os.path.join(dev_dir, "notes.txt"), "wb") as nf:
            nf.write(b"ignored")
        outside_file = os.path.join(self.test_dir, "outside.zip")
        with open(outside_file, "wb") as of:
            of.write(b"secret")
        os.symlink(outside_file, os.path.join(dev_dir, "linked.zip"))

        st, data = self._request("GET", "/api/v1/bundles?device_id=dev-phone", headers=auth)
        self.assertEqual(st, 200)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["device_id"], "dev-phone")
        bundles = data["bundles"]
        self.assertEqual(
            [b["file_name"] for b in bundles],
            [
                "delta_dev-phone_20261227T080000Z.zip",
                "delta_dev-phone_20261228T120000Z.zip",
                "delta_dev-phone_20261229T010000Z.zip.aimenc",
            ],
        )
        self.assertEqual(bundles[0]["bundle_id"], "delta_dev-phone_20261227T080000Z")
        self.assertEqual(bundles[0]["size_bytes"], len(z1))
        self.assertEqual(bundles[0]["sha256"], sha1)
        self.assertIsInstance(bundles[0]["modified_at_ms"], int)
        self.assertGreater(bundles[0]["modified_at_ms"], 0)
        self.assertEqual(bundles[2]["bundle_id"], "delta_dev-phone_20261229T010000Z")
        self.assertEqual(bundles[2]["size_bytes"], len(enc_bytes))
        self.assertEqual(bundles[2]["sha256"], "")

    def test_download_bundle_streaming_headers_and_traversal_guards(self):
        auth = {"Authorization": f"Bearer {self.token}"}

        # Seed a verified .zip bundle (with receipt) and a large .zip.aimenc (> 64 KiB for multi-chunk streaming)
        zbytes = _make_delta_zip(device_id="dev-phone", bundle_id="delta_dev-phone_dl1")
        zsha = hashlib.sha256(zbytes).hexdigest()
        st, _ = self._request(
            "POST",
            "/api/v1/delta",
            body=zbytes,
            headers={
                **auth,
                "Content-Type": "application/zip",
                "X-AIM-Device-ID": "dev-phone",
                "X-AIM-Bundle-ID": "delta_dev-phone_dl1",
                "X-AIM-SHA256": zsha,
            },
        )
        self.assertEqual(st, 200)

        dev_dir = os.path.join(self.inbox_dir, "dev-phone")
        enc_bytes = b"AIMENCv1" + (b"\xAB\xCD" * 40000)  # ~80 KiB > STREAM_CHUNK_BYTES (64 KiB)
        with open(os.path.join(dev_dir, "delta_dev-phone_enc1.zip.aimenc"), "wb") as ef:
            ef.write(enc_bytes)

        outside_secret = os.path.join(self.test_dir, "outside_secret.zip")
        with open(outside_secret, "wb") as sf:
            sf.write(b"TOP_SECRET")
        os.symlink(outside_secret, os.path.join(dev_dir, "escape.zip"))

        # 1. Auth & device guards
        st, _, _ = self._raw_get("/api/v1/bundles/dev-phone/delta_dev-phone_dl1.zip")
        self.assertEqual(st, 401)
        st, _, _ = self._raw_get("/api/v1/bundles/rogue-phone/delta_dev-phone_dl1.zip", headers=auth)
        self.assertEqual(st, 403)
        st, _, _ = self._raw_get("/api/v1/bundles/bad$dev/delta_dev-phone_dl1.zip", headers=auth)
        self.assertEqual(st, 400)

        # 2. Traversal, hidden file, bad extension, and symlink rejections -> 400
        for bad_path in (
            "/api/v1/bundles/dev-phone/..%2Foutside_secret.zip",
            "/api/v1/bundles/dev-phone/..%5Coutside_secret.zip",
            "/api/v1/bundles/dev-phone/../outside_secret.zip",
            "/api/v1/bundles/dev-phone/.hidden.zip",
            "/api/v1/bundles/dev-phone/manifest.json",
            "/api/v1/bundles/dev-phone/escape.zip",
            "/api/v1/bundles/dev-phone/sub/nested.zip",
        ):
            st, _, _ = self._raw_get(bad_path, headers=auth)
            self.assertEqual(st, 400, f"Expected 400 for {bad_path}, got {st}")

        # 3. Missing bundle -> 404
        st, _, _ = self._raw_get("/api/v1/bundles/dev-phone/nonexistent.zip", headers=auth)
        self.assertEqual(st, 404)

        # 4. Valid .zip streaming download with X-AIM-SHA256 header
        st, hdrs, body = self._raw_get("/api/v1/bundles/dev-phone/delta_dev-phone_dl1.zip", headers=auth)
        self.assertEqual(st, 200)
        hdrs_low = {k.lower(): v for k, v in hdrs.items()}
        self.assertEqual(hdrs_low["content-type"], "application/zip")
        self.assertEqual(int(hdrs_low["content-length"]), len(zbytes))
        self.assertEqual(hdrs_low.get("x-aim-sha256"), zsha)
        self.assertEqual(body, zbytes)

        # 5. Valid .zip.aimenc multi-chunk streaming download (application/octet-stream, no receipt sha)
        st, hdrs, body = self._raw_get("/api/v1/bundles/dev-phone/delta_dev-phone_enc1.zip.aimenc", headers=auth)
        self.assertEqual(st, 200)
        hdrs_low = {k.lower(): v for k, v in hdrs.items()}
        self.assertEqual(hdrs_low["content-type"], "application/octet-stream")
        self.assertEqual(int(hdrs_low["content-length"]), len(enc_bytes))
        self.assertNotIn("x-aim-sha256", hdrs_low)
        self.assertEqual(body, enc_bytes)


if __name__ == "__main__":
    unittest.main()
