import os
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from email.message import EmailMessage

from core.ingest_email import (
    hydrate_from_archive,
    ingest_emails,
    is_bulk_or_newsletter,
    load_accounts_from_env,
    load_email_clusters_from_env,
    load_merge_accounts_from_env,
    parse_email_bytes,
)
from core.translate_media import MEDIA_LINK_RE


def _build_raw_email(
    subject: str,
    sender: str,
    recipient: str,
    date_hdr: str,
    message_id: str,
    plain_body: str = None,
    html_body: str = None,
    headers: dict = None,
    attachments: list = None,
) -> bytes:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    msg["Date"] = date_hdr
    if message_id:
        msg["Message-ID"] = message_id
    if headers:
        for k, v in headers.items():
            msg[k] = v

    if plain_body is not None and html_body is not None:
        msg.set_content(plain_body)
        msg.add_alternative(html_body, subtype="html")
    elif html_body is not None:
        msg.add_alternative(html_body, subtype="html")
    else:
        msg.set_content(plain_body or "")

    for att in attachments or []:
        maintype, subtype = att["mime"].split("/", 1)
        msg.add_attachment(
            att["data"],
            maintype=maintype,
            subtype=subtype,
            filename=att["filename"],
        )
    return msg.as_bytes()


class FakeIMAPConnection:
    """In-memory mock of imaplib.IMAP4_SSL supporting UIDVALIDITY, UID SEARCH, and UID FETCH."""

    def __init__(self, folders_data: dict):
        # folders_data: {folder_name: {"uidvalidity": "100", "flags": "\\HasNoChildren", "messages": {uid_int: raw_bytes}}}
        self.folders_data = folders_data
        self.current_folder = None
        self.logged_in = False

    def login(self, user, password):
        self.logged_in = True
        return "OK", [b"Logged in"]

    def list(self):
        lines = []
        for fname, fmeta in self.folders_data.items():
            flags = fmeta.get("flags", "\\HasNoChildren")
            lines.append(f'({flags}) "/" "{fname}"'.encode("utf-8"))
        return "OK", lines

    def select(self, folder, readonly=True):
        clean_folder = folder.strip('"')
        if clean_folder not in self.folders_data:
            return "NO", [b"Mailbox does not exist"]
        self.current_folder = clean_folder
        count = len(self.folders_data[clean_folder].get("messages", {}))
        return "OK", [str(count).encode("utf-8")]

    def response(self, code):
        if code == "UIDVALIDITY" and self.current_folder:
            uv = str(self.folders_data[self.current_folder].get("uidvalidity", "1"))
            return "UIDVALIDITY", [uv.encode("utf-8")]
        return code, [None]

    def uid(self, command, *args):
        cmd = command.upper()
        folder_msgs = self.folders_data[self.current_folder].get("messages", {})
        if cmd == "SEARCH":
            # Parse UID range if present, e.g. ('UID', '5:*') or (None, 'ALL')
            query_str = " ".join(str(a) for a in args if a is not None)
            min_uid = 1
            if "UID " in query_str:
                rng = query_str.split("UID ", 1)[1].strip().split()[0]
                start_s = rng.split(":", 1)[0]
                if start_s.isdigit():
                    min_uid = int(start_s)
            # In RFC-3501, UID <N>:* always includes max_uid even if max_uid < N,
            # so test realistic IMAP server behavior to prove client filters uid <= last_uid!
            if not folder_msgs:
                return "OK", [b""]
            max_uid = max(folder_msgs.keys())
            matched = sorted(
                u for u in folder_msgs.keys() if u >= min_uid or u == max_uid
            )
            uid_bytes = " ".join(str(u) for u in matched).encode("utf-8")
            return "OK", [uid_bytes]

        if cmd == "FETCH":
            uid_int = int(args[0])
            raw = folder_msgs.get(uid_int)
            if raw is None:
                return "OK", [None]
            header = f"{uid_int} (UID {uid_int} RFC822 {{{len(raw)}}})".encode("utf-8")
            return "OK", [(header, raw), b")"]

        raise ValueError(f"Unsupported UID command: {command}")

    def close(self):
        return "OK", [b"Closed"]

    def logout(self):
        return "BYE", [b"Logged out"]


class TestIngestEmail(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="aim_test_email_")
        self.notes_dir = os.path.join(self.test_dir, "daily_notes")
        self.media_dir = os.path.join(self.test_dir, "media")
        self.archive_dir = os.path.join(self.test_dir, "email_archive")
        self.manifest_path = os.path.join(self.test_dir, ".processed_email_manifest.json")
        os.makedirs(self.notes_dir, exist_ok=True)
        os.makedirs(self.media_dir, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_load_accounts_from_env(self):
        """Loads empty config gracefully, plus single, indexed, and JSON account definitions."""
        self.assertEqual(load_accounts_from_env({}), [])

        env_single = {
            "AIM_IMAP_HOST": "imap.example.com",
            "AIM_IMAP_USER": "office@example.com",
            "AIM_IMAP_PASSWORD": "secret-app-password",
        }
        accts = load_accounts_from_env(env_single)
        self.assertEqual(len(accts), 1)
        self.assertEqual(accts[0]["host"], "imap.example.com")
        self.assertEqual(accts[0]["port"], 993)
        self.assertEqual(accts[0]["user"], "office@example.com")

        env_indexed = {
            "AIM_IMAP_1_HOST": "imap.gmail.com",
            "AIM_IMAP_1_USER": "first@example.com",
            "AIM_IMAP_1_PASSWORD": "pw1",
            "AIM_IMAP_2_HOST": "mail.example.com",
            "AIM_IMAP_2_PORT": "993",
            "AIM_IMAP_2_USER": "second@example.com",
            "AIM_IMAP_2_PASSWORD": "pw2",
            "AIM_IMAP_2_FOLDERS": "INBOX,INBOX.Sent",
        }
        accts2 = load_accounts_from_env(env_indexed)
        self.assertEqual(len(accts2), 2)
        self.assertEqual(accts2[0]["user"], "first@example.com")
        self.assertEqual(accts2[1]["folders"], ["INBOX", "INBOX.Sent"])

    def test_parse_mime_html_fallback_and_reply_trim(self):
        """Extracts clean plain text, strips HTML when plain text is absent, and trims quoted reply chains."""
        raw_html_only = _build_raw_email(
            subject="Roof Cleaning Estimate",
            sender="Customer One <cust1@example.org>",
            recipient="office@example.com",
            date_hdr="Fri, 04 Dec 2026 14:15:00 -0500",
            message_id="<html1@example.org>",
            html_body="<html><head><style>body{color:red}</style></head><body><p>Hello,</p><p>Need a tile roof wash at 100 Bay Ave, Clearwater.</p></body></html>",
        )
        parsed_html = parse_email_bytes(
            raw_html_only,
            account_user="office@example.com",
            media_dir=self.media_dir,
            notes_dir=self.notes_dir,
            md5_cache={},
        )
        self.assertIn("Need a tile roof wash at 100 Bay Ave, Clearwater.", parsed_html["body"])
        self.assertNotIn("<p>", parsed_html["body"])
        self.assertNotIn("color:red", parsed_html["body"])

        raw_reply = _build_raw_email(
            subject="Re: Roof Cleaning Estimate",
            sender="Customer One <cust1@example.org>",
            recipient="office@example.com",
            date_hdr="Fri, 04 Dec 2026 15:30:00 -0500",
            message_id="<reply1@example.org>",
            plain_body=(
                "Tuesday Dec 15 works great for us!\n\n"
                "On Fri, Dec 4, 2026 at 2:45 PM Office <office@example.com> wrote:\n"
                "> Our next opening is December 15 for $550.\n"
                "> Thanks!"
            ),
        )
        parsed_reply = parse_email_bytes(
            raw_reply,
            account_user="office@example.com",
            media_dir=self.media_dir,
            notes_dir=self.notes_dir,
            md5_cache={},
        )
        self.assertIn("Tuesday Dec 15 works great for us!", parsed_reply["body"])
        self.assertNotIn("Our next opening is December 15", parsed_reply["body"])

    def test_attachment_extraction_md5_dedup_and_media_links(self):
        """Saves attachments with MD5 deduplication and emits translate_media-compatible links."""
        fake_jpg = b"\xff\xd8\xff\xe0FAKE_JPEG_ROOF_PHOTO"
        fake_pdf = b"%PDF-1.4 FAKE_ESTIMATE_PDF"

        raw1 = _build_raw_email(
            subject="Photos of roof",
            sender="Homeowner <owner@example.org>",
            recipient="office@example.com",
            date_hdr="Fri, 04 Dec 2026 11:20:00 -0500",
            message_id="<att1@example.org>",
            plain_body="Attached are roof photos and HOA letter.",
            attachments=[
                {"filename": "roof_front.jpg", "mime": "image/jpeg", "data": fake_jpg},
                {"filename": "hoa_notice.pdf", "mime": "application/pdf", "data": fake_pdf},
            ],
        )
        raw2 = _build_raw_email(
            subject="Duplicate photo resend",
            sender="Homeowner <owner@example.org>",
            recipient="office@example.com",
            date_hdr="Fri, 04 Dec 2026 11:25:00 -0500",
            message_id="<att2@example.org>",
            plain_body="Resending photo.",
            attachments=[
                {"filename": "roof_copy.jpg", "mime": "image/jpeg", "data": fake_jpg},
            ],
        )

        md5_cache = {}
        p1 = parse_email_bytes(raw1, "office@example.com", self.media_dir, self.notes_dir, md5_cache)
        p2 = parse_email_bytes(raw2, "office@example.com", self.media_dir, self.notes_dir, md5_cache)

        saved_files = [f for f in os.listdir(self.media_dir) if not f.startswith(".")]
        self.assertEqual(len(saved_files), 2, "Duplicate JPEG payload must be deduplicated by MD5.")
        self.assertEqual(len(p1["media_links"]), 2)
        self.assertEqual(p1["media_links"][0], p2["media_links"][0])

        # Verify compatibility with core/translate_media.py MEDIA_LINK_RE
        for link_line in p1["media_links"]:
            self.assertIsNotNone(
                MEDIA_LINK_RE.match(link_line),
                f"Attachment link '{link_line}' must match translate_media.MEDIA_LINK_RE",
            )

    def test_bulk_filter_vs_lead_allowlist_and_sent_mail(self):
        """Filters marketing newsletters while keeping website lead forms, direct mail, and Sent items."""
        from email import policy
        from email.parser import BytesParser

        parser = BytesParser(policy=policy.default)

        newsletter = parser.parsebytes(
            _build_raw_email(
                subject="30% Off Holiday Sale!",
                sender="Promo Team <no-reply@marketing.example.net>",
                recipient="office@example.com",
                date_hdr="Fri, 04 Dec 2026 09:00:00 -0500",
                message_id="<promo1@example.net>",
                plain_body="Buy now! Unsubscribe below.",
                headers={"List-Unsubscribe": "<mailto:unsub@example.net>", "Precedence": "bulk"},
            )
        )
        self.assertTrue(is_bulk_or_newsletter(newsletter, "office@example.com"))

        lead_form = parser.parsebytes(
            _build_raw_email(
                subject="New Entry: Contact Form",
                sender="Website Form <no-reply@example.com>",
                recipient="office@example.com",
                date_hdr="Fri, 04 Dec 2026 09:05:00 -0500",
                message_id="<lead1@example.com>",
                plain_body="Name: Alex Rivera\nAddress: 450 Gulf Blvd, Clearwater\nService: Roof wash",
                headers={"Auto-Submitted": "auto-generated"},
            )
        )
        self.assertFalse(is_bulk_or_newsletter(lead_form, "office@example.com"))

        sent_msg = parser.parsebytes(
            _build_raw_email(
                subject="Your Roof Wash Quote",
                sender="Office <office@example.com>",
                recipient="alex@example.org",
                date_hdr="Fri, 04 Dec 2026 10:00:00 -0500",
                message_id="<sent1@example.com>",
                plain_body="We have you scheduled for Tuesday Dec 15 between 11-1.",
            )
        )
        self.assertFalse(is_bulk_or_newsletter(sent_msg, "office@example.com", is_sent_folder=True))

    def test_end_to_end_interleaving_archival_and_migration_dedup(self):
        """Interleaves emails chronologically with existing Daily Note entries, archives 100% raw .eml, and deduplicates across servers."""
        # Seed an existing Daily Note for 2026-12-04 with YAML frontmatter and a 02:00 PM call
        note_path = os.path.join(self.notes_dir, "2026-12-04.md")
        with open(note_path, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                "date: 2026-12-04\n"
                "type: daily_exocortex\n"
                "tags:\n"
                "  - daily-note\n"
                "  - calendar\n"
                "  - timeline\n"
                "  - exocortex\n"
                "---\n"
                "# Daily Log: 2026-12-04\n\n"
                "- **[02:00 PM] Incoming Call** with +15550190199 (Duration: 120s)\n"
            )

        inbound_customer = _build_raw_email(
            subject="Clearwater Roof Wash Inquiry",
            sender="Taylor Morgan <taylor@example.org>",
            recipient="office@example.com",
            date_hdr="Fri, 04 Dec 2026 11:30:00 -0500",
            message_id="<cust-dec4-1@example.org>",
            plain_body="Hi, looking to schedule a roof wash at 500 Cleveland St, Clearwater.",
        )
        bulk_promo = _build_raw_email(
            subject="Weekly SEO Digest",
            sender="SEO Bot <noreply@seo-digest.example.net>",
            recipient="office@example.com",
            date_hdr="Fri, 04 Dec 2026 12:15:00 -0500",
            message_id="<bulk-dec4-2@example.net>",
            plain_body="Your weekly keyword rankings.",
            headers={"List-Unsubscribe": "<https://seo-digest.example.net/unsub>", "Precedence": "bulk"},
        )
        outbound_confirm = _build_raw_email(
            subject="Re: Clearwater Roof Wash Inquiry",
            sender="Office <office@example.com>",
            recipient="Taylor Morgan <taylor@example.org>",
            date_hdr="Fri, 04 Dec 2026 03:45:00 -0500",
            message_id="<sent-dec4-3@example.com>",
            plain_body="Confirmed for Tuesday December 15 at 500 Cleveland St, Clearwater ($525).",
        )
        # Note: 03:45:00 in 24h is 3:45 AM; use 15:45:00 for 3:45 PM!
        outbound_confirm = _build_raw_email(
            subject="Re: Clearwater Roof Wash Inquiry",
            sender="Office <office@example.com>",
            recipient="Taylor Morgan <taylor@example.org>",
            date_hdr="Fri, 04 Dec 2026 15:45:00 -0500",
            message_id="<sent-dec4-3@example.com>",
            plain_body="Confirmed for Tuesday December 15 at 500 Cleveland St, Clearwater ($525).",
        )

        fake_server_1 = FakeIMAPConnection(
            {
                "INBOX": {
                    "uidvalidity": "5001",
                    "flags": "\\HasNoChildren",
                    "messages": {10: inbound_customer, 11: bulk_promo},
                },
                "[Gmail]/Sent Mail": {
                    "uidvalidity": "5002",
                    "flags": "\\HasNoChildren \\Sent",
                    "messages": {20: outbound_confirm},
                },
            }
        )

        accounts = [
            {
                "name": "primary",
                "host": "imap.gmail.com",
                "port": 993,
                "user": "office@example.com",
                "password": "app-password",
                "folders": None,  # Auto-discover INBOX + \Sent
            }
        ]

        summary1 = ingest_emails(
            accounts=accounts,
            notes_dir=self.notes_dir,
            media_dir=self.media_dir,
            manifest_path=self.manifest_path,
            archive_raw=True,
            archive_dir=self.archive_dir,
            imap_factory=lambda host, port: fake_server_1,
        )

        self.assertEqual(summary1["fetched"], 3)
        self.assertEqual(summary1["archived_raw"], 3, "All 3 raw .eml files (including bulk) must be archived.")
        self.assertEqual(summary1["ingested"], 2, "Only the 2 non-bulk emails should enter Daily Notes.")
        self.assertEqual(summary1["filtered_bulk"], 1)

        # Verify exact chronological ordering: 11:30 AM Received Email -> 02:00 PM Incoming Call -> 03:45 PM Sent Email
        updated_note = open(note_path, "r", encoding="utf-8").read()
        self.assertNotIn("Weekly SEO Digest", updated_note)
        pos_1130 = updated_note.index("**[11:30 AM] Received Email**")
        pos_0200 = updated_note.index("**[02:00 PM] Incoming Call**")
        pos_0345 = updated_note.index("**[03:45 PM] Sent Email**")
        self.assertLess(pos_1130, pos_0200)
        self.assertLess(pos_0200, pos_0345)
        self.assertIn("500 Cleveland St, Clearwater", updated_note)

        # Verify raw .eml archive actually contains 3 .eml files on disk
        eml_files = []
        for root, _, files in os.walk(self.archive_dir):
            for f in files:
                if f.endswith(".eml"):
                    eml_files.append(os.path.join(root, f))
        self.assertEqual(len(eml_files), 3)

        # Re-run against identical server -> 0 fetched, 0 ingested (UID high-water mark idempotency)
        summary2 = ingest_emails(
            accounts=accounts,
            notes_dir=self.notes_dir,
            media_dir=self.media_dir,
            manifest_path=self.manifest_path,
            archive_raw=True,
            archive_dir=self.archive_dir,
            imap_factory=lambda host, port: fake_server_1,
        )
        self.assertEqual(summary2["fetched"], 0)
        self.assertEqual(summary2["ingested"], 0)

        # Simulate server migration (Google Workspace -> Bluehost: new host/UIDVALIDITY=9001, same Message-IDs + 1 brand-new email)
        new_bluehost_email = _build_raw_email(
            subject="Gate Code for Dec 15",
            sender="Taylor Morgan <taylor@example.org>",
            recipient="office@example.com",
            date_hdr="Fri, 04 Dec 2026 16:10:00 -0500",
            message_id="<cust-dec4-4@example.org>",
            plain_body="Gate code is #4321.",
        )
        fake_server_migrated = FakeIMAPConnection(
            {
                "INBOX": {
                    "uidvalidity": "9001",  # Changed UIDVALIDITY triggers clean UID reset
                    "flags": "\\HasNoChildren",
                    "messages": {1: inbound_customer, 2: new_bluehost_email},
                }
            }
        )
        migrated_accounts = [
            {
                "name": "primary",
                "host": "mail.example.com",
                "port": 993,
                "user": "office@example.com",
                "password": "bluehost-password",
                "folders": ["INBOX"],
            }
        ]
        summary3 = ingest_emails(
            accounts=migrated_accounts,
            notes_dir=self.notes_dir,
            media_dir=self.media_dir,
            manifest_path=self.manifest_path,
            archive_raw=True,
            archive_dir=self.archive_dir,
            imap_factory=lambda host, port: fake_server_migrated,
        )
        self.assertEqual(summary3["ingested"], 1, "Existing Message-ID must be skipped; only new email ingested.")
        self.assertEqual(summary3["skipped_duplicate"], 1)

        final_note = open(note_path, "r", encoding="utf-8").read()
        self.assertEqual(final_note.count("Clearwater Roof Wash Inquiry"), 2)  # 1 inbound + 1 Re: outbound
        self.assertIn("Gate code is #4321.", final_note)

    def test_direct_cli_execution_without_pythonpath(self):
        script_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "ingest_email.py"))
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
        self.assertIn("--archive-raw", proc.stdout)
        self.assertIn("--mailboxes-dir", proc.stdout)
        self.assertIn("--hydrate-from-archive", proc.stdout)

    def test_option_b_per_mailbox_isolation_opt_in_merge_and_clusters(self):
        """
        Option B: every mailbox writes to its own isolated vault; only AIM_EMAIL_MERGE_ACCOUNTS
        interleave into primary Daily Notes; composable clusters deduplicate forwarded mail by Message-ID
        and keep personal accounts strictly isolated from business timelines.
        """
        mailboxes_dir = os.path.join(self.test_dir, "mailboxes")
        clusters_dir = os.path.join(self.test_dir, "clusters")

        forwarded_lead = _build_raw_email(
            subject="Forwarded Roof Wash Estimate",
            sender="Client One <client1@example.org>",
            recipient="ops@example.com",
            date_hdr="Fri, 04 Dec 2026 09:00:00 -0500",
            message_id="<shared-fwd-msg-1@example.org>",
            plain_body="Looking for a soft wash quote on Oak St.",
        )
        jess_direct = _build_raw_email(
            subject="Direct Invoice Approval",
            sender="Client Two <client2@example.org>",
            recipient="team@work.example.com",
            date_hdr="Fri, 04 Dec 2026 10:00:00 -0500",
            message_id="<team-direct-2@example.org>",
            plain_body="Approved the estimate for Tuesday.",
        )
        tb_only = _build_raw_email(
            subject="Legacy Gmail Lead",
            sender="Client Three <client3@example.org>",
            recipient="ops@example.com",
            date_hdr="Fri, 04 Dec 2026 11:00:00 -0500",
            message_id="<tb-only-3@example.org>",
            plain_body="Please call back about pool cage cleaning.",
        )
        brian_personal = _build_raw_email(
            subject="Personal Dentist Appointment",
            sender="Dentist Office <frontdesk@smile.example>",
            recipient="owner@example.com",
            date_hdr="Fri, 04 Dec 2026 12:00:00 -0500",
            message_id="<owner-personal-4@smile.example>",
            plain_body="Your personal cleaning is Friday at 2pm.",
        )

        servers = {
            "team@work.example.com": FakeIMAPConnection(
                {"INBOX": {"uidvalidity": "101", "messages": {1: forwarded_lead, 2: jess_direct}}}
            ),
            "ops@example.com": FakeIMAPConnection(
                {"INBOX": {"uidvalidity": "102", "messages": {1: forwarded_lead, 2: tb_only}}}
            ),
            "owner@example.com": FakeIMAPConnection(
                {"INBOX": {"uidvalidity": "103", "messages": {1: brian_personal}}}
            ),
        }

        class _RoutingIMAP:
            def __init__(self):
                self._delegate = None

            def login(self, user, password):
                self._delegate = servers[user]
                return self._delegate.login(user, password)

            def __getattr__(self, name):
                return getattr(self._delegate, name)

        accounts = [
            {"name": "team_work", "host": "imap.gmail.com", "port": 993, "user": "team@work.example.com", "password": "pw", "folders": ["INBOX"]},
            {"name": "ops_work", "host": "imap.gmail.com", "port": 993, "user": "ops@example.com", "password": "pw", "folders": ["INBOX"]},
            {"name": "owner_personal", "host": "imap.gmail.com", "port": 993, "user": "owner@example.com", "password": "pw", "folders": ["INBOX"]},
        ]

        env_cfg = {
            "AIM_EMAIL_MERGE_ACCOUNTS": "team_work, ops_work",
            "AIM_EMAIL_CLUSTERS_JSON": json.dumps(
                {"business": ["team_work", "ops_work"], "personal": ["owner_personal"]}
            ),
        }
        merge_set = load_merge_accounts_from_env(env_cfg)
        clusters = load_email_clusters_from_env(env_cfg)
        self.assertEqual(merge_set, {"team_work", "ops_work"})
        self.assertEqual(clusters, {"business": ["team_work", "ops_work"], "personal": ["owner_personal"]})

        summary = ingest_emails(
            accounts=accounts,
            notes_dir=self.notes_dir,
            media_dir=self.media_dir,
            manifest_path=self.manifest_path,
            archive_raw=True,
            archive_dir=self.archive_dir,
            imap_factory=lambda host, port: _RoutingIMAP(),
            mailboxes_dir=mailboxes_dir,
            merge_accounts=merge_set,
            clusters=clusters,
            clusters_dir=clusters_dir,
        )

        self.assertEqual(summary["errors"], 0)
        # Atomic vaults: team_work (2) + ops_work (2) + owner_personal (1) = 5
        self.assertEqual(summary["ingested"], 5)
        # Primary opt-in merge: team_work (2) + ops_work unique (1, forwarded deduped!) = 3
        self.assertEqual(summary["primary_ingested"], 3)
        # Clusters: business (3 deduped) + personal (1) = 4
        self.assertEqual(summary["cluster_ingested"], 4)

        # Verify atomic per-mailbox vaults exist and stay isolated
        with open(os.path.join(mailboxes_dir, "owner_personal", "daily_notes", "2026-12-04.md"), "r", encoding="utf-8") as f:
            brian_mbox = f.read()
        self.assertIn("Personal Dentist Appointment", brian_mbox)
        self.assertNotIn("Direct Invoice Approval", brian_mbox)

        # Verify primary Daily Notes has business emails deduped and ZERO personal contamination
        with open(os.path.join(self.notes_dir, "2026-12-04.md"), "r", encoding="utf-8") as f:
            primary_note = f.read()
        self.assertEqual(primary_note.count("Forwarded Roof Wash Estimate"), 1)
        self.assertIn("Direct Invoice Approval", primary_note)
        self.assertIn("Legacy Gmail Lead", primary_note)
        self.assertNotIn("Personal Dentist Appointment", primary_note)

        # Verify business & personal clusters each have isolated Daily Notes + cluster.json
        with open(os.path.join(clusters_dir, "business", "daily_notes", "2026-12-04.md"), "r", encoding="utf-8") as f:
            biz_cluster = f.read()
        self.assertEqual(biz_cluster.count("Forwarded Roof Wash Estimate"), 1)
        self.assertIn("Legacy Gmail Lead", biz_cluster)
        self.assertNotIn("Personal Dentist Appointment", biz_cluster)

        with open(os.path.join(clusters_dir, "personal", "daily_notes", "2026-12-04.md"), "r", encoding="utf-8") as f:
            pers_cluster = f.read()
        self.assertIn("Personal Dentist Appointment", pers_cluster)
        self.assertNotIn("Direct Invoice Approval", pers_cluster)
        self.assertTrue(os.path.isfile(os.path.join(clusters_dir, "business", "cluster.json")))
        self.assertTrue(os.path.isfile(os.path.join(clusters_dir, "personal", "cluster.json")))

    def test_incremental_checkpointing_persists_before_mid_folder_failure(self):
        """Checkpoint every N messages must persist UID progress & Daily Notes before a mid-folder error."""
        mailboxes_dir = os.path.join(self.test_dir, "mailboxes")
        msgs = {
            i: _build_raw_email(
                subject=f"Checkpoint Email {i}",
                sender=f"sender{i}@example.org",
                recipient="team@work.example.com",
                date_hdr=f"Fri, 04 Dec 2026 09:0{i}:00 -0500",
                message_id=f"<chk-{i}@example.org>",
                plain_body=f"Body number {i}",
            )
            for i in range(1, 6)
        }

        class _FlakyIMAP(FakeIMAPConnection):
            def __init__(self, folders_data, fail_uid):
                super().__init__(folders_data)
                self.fail_uid = fail_uid
                self.fetched_uids = []

            def uid(self, command, *args):
                if command.upper() == "FETCH":
                    uid_int = int(args[0])
                    if uid_int == self.fail_uid:
                        raise ConnectionResetError("Simulated socket drop at UID 4")
                    self.fetched_uids.append(uid_int)
                return super().uid(command, *args)

        accounts = [
            {"name": "team_work", "host": "imap.gmail.com", "port": 993, "user": "team@work.example.com", "password": "pw", "folders": ["INBOX"]}
        ]

        flaky = _FlakyIMAP({"INBOX": {"uidvalidity": "555", "messages": msgs}}, fail_uid=4)
        res1 = ingest_emails(
            accounts=accounts,
            notes_dir=self.notes_dir,
            media_dir=self.media_dir,
            manifest_path=self.manifest_path,
            imap_factory=lambda h, p: flaky,
            mailboxes_dir=mailboxes_dir,
            checkpoint_every=2,
        )
        self.assertEqual(res1["errors"], 1)
        # Checkpoint at UID 2 persisted before socket drop at UID 4
        mbox_manifest_path = os.path.join(mailboxes_dir, "team_work", ".email_manifest.json")
        self.assertTrue(os.path.isfile(mbox_manifest_path))
        with open(mbox_manifest_path, "r", encoding="utf-8") as mf:
            saved_manifest = json.load(mf)
        self.assertEqual(saved_manifest["folders"]["team@work.example.com@imap.gmail.com::INBOX"]["last_uid"], 2)

        # Resume on healthy connection -> must NOT re-fetch UIDs 1 or 2!
        healthy = _FlakyIMAP({"INBOX": {"uidvalidity": "555", "messages": msgs}}, fail_uid=None)
        res2 = ingest_emails(
            accounts=accounts,
            notes_dir=self.notes_dir,
            media_dir=self.media_dir,
            manifest_path=self.manifest_path,
            imap_factory=lambda h, p: healthy,
            mailboxes_dir=mailboxes_dir,
            checkpoint_every=2,
        )
        self.assertEqual(res2["errors"], 0)
        self.assertEqual(healthy.fetched_uids, [3, 4, 5])
        with open(os.path.join(mailboxes_dir, "team_work", "daily_notes", "2026-12-04.md"), "r", encoding="utf-8") as nf:
            content = nf.read()
        for i in range(1, 6):
            self.assertIn(f"Checkpoint Email {i}", content)

    def test_hydrate_from_archive_populates_vaults_clusters_and_skips_imap_redownload(self):
        """Offline hydration builds isolated vaults/clusters and advances UID cursor so live IMAP skips archived UIDs."""
        mailboxes_dir = os.path.join(self.test_dir, "mailboxes")
        clusters_dir = os.path.join(self.test_dir, "clusters")
        inbox_arch = os.path.join(self.archive_dir, "team_work", "INBOX")
        os.makedirs(inbox_arch, exist_ok=True)

        eml10 = _build_raw_email(
            subject="Archived Customer Quote",
            sender="Jane Doe <jane@example.org>",
            recipient="team@work.example.com",
            date_hdr="Fri, 04 Dec 2026 08:15:00 -0500",
            message_id="<arch-uid10@example.org>",
            plain_body="Archived roof wash request.",
        )
        eml25 = _build_raw_email(
            subject="Promo Blast",
            sender="deals@promo.example",
            recipient="team@work.example.com",
            date_hdr="Fri, 04 Dec 2026 08:30:00 -0500",
            message_id="<arch-uid25@promo.example>",
            plain_body="50% off.",
            headers={"List-Unsubscribe": "<mailto:unsub@promo.example>"},
        )
        eml26 = _build_raw_email(
            subject="Fresh Live Email After Hydration",
            sender="New Lead <lead@example.org>",
            recipient="team@work.example.com",
            date_hdr="Fri, 04 Dec 2026 14:00:00 -0500",
            message_id="<live-uid26@example.org>",
            plain_body="Just sent a brand new quote request.",
        )

        with open(os.path.join(inbox_arch, "20261204-081500_uid10_aaaaaaaa.eml"), "wb") as f:
            f.write(eml10)
        with open(os.path.join(inbox_arch, "20261204-083000_uid25_bbbbbbbb.eml"), "wb") as f:
            f.write(eml25)

        accounts = [
            {"name": "team_work", "host": "imap.gmail.com", "port": 993, "user": "team@work.example.com", "password": "pw", "folders": ["INBOX"]}
        ]

        h_sum = hydrate_from_archive(
            accounts=accounts,
            archive_dir=self.archive_dir,
            mailboxes_dir=mailboxes_dir,
            notes_dir=self.notes_dir,
            media_dir=self.media_dir,
            manifest_path=self.manifest_path,
            merge_accounts={"team_work"},
            clusters={"business": ["team_work"]},
            clusters_dir=clusters_dir,
        )
        self.assertEqual(h_sum["scanned_eml"], 2)
        self.assertEqual(h_sum["ingested"], 1)
        self.assertEqual(h_sum["filtered_bulk"], 1)
        self.assertEqual(h_sum["primary_ingested"], 1)
        self.assertEqual(h_sum["cluster_ingested"], 1)

        # Now run live IMAP poll against UIDs 10, 25, 26 -> ONLY UID 26 should be fetched!
        live_server = FakeIMAPConnection(
            {"INBOX": {"uidvalidity": "777", "messages": {10: eml10, 25: eml25, 26: eml26}}}
        )
        live_sum = ingest_emails(
            accounts=accounts,
            notes_dir=self.notes_dir,
            media_dir=self.media_dir,
            manifest_path=self.manifest_path,
            archive_raw=True,
            archive_dir=self.archive_dir,
            imap_factory=lambda h, p: live_server,
            mailboxes_dir=mailboxes_dir,
            merge_accounts={"team_work"},
            clusters={"business": ["team_work"]},
            clusters_dir=clusters_dir,
        )
        self.assertEqual(live_sum["fetched"], 1, "Hydrated UIDs <= 25 must NOT be re-downloaded over IMAP.")
        self.assertEqual(live_sum["ingested"], 1)

        with open(os.path.join(clusters_dir, "business", "daily_notes", "2026-12-04.md"), "r", encoding="utf-8") as f:
            biz_text = f.read()
        self.assertIn("Archived Customer Quote", biz_text)
        self.assertIn("Fresh Live Email After Hydration", biz_text)


if __name__ == "__main__":
    unittest.main()
