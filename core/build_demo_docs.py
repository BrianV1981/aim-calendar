#!/usr/bin/env python3
"""
A.I.M. Calendar — Single-Source 1-to-1 Interactive Demo Generator (Issue #47)

Generates `docs/index.html` (GitHub Pages interactive preview) directly from
`core/web/index.html` (the live `:8766` SaaS Web UI) by:
  1. Preserving 100% of the live HTML, CSS, layout, themes, and JS verbatim.
  2. Inlining `core/web/icon.svg` and `core/web/favicon.svg` as data URIs so the
     static preview renders identically on GitHub Pages and `file://`.
  3. Injecting a synthetic, 100% PII-free `window.__AIM_DEMO_ADAPTER__` backed
     by the real `aim-plugin.json` and canonical `docs/USER_GUIDE.md`.

Usage:
  python3 core/build_demo_docs.py          # Regenerate docs/index.html
  python3 core/build_demo_docs.py --check  # Exit 1 if docs/index.html drifted
"""

import argparse
import base64
import json
import os
import sys
from typing import Dict

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core.onboard import load_user_guide

ADAPTER_SLOT = "<!-- AIM_DEMO_ADAPTER_SLOT -->"


def _svg_data_uri(svg_text: str) -> str:
    b64 = base64.b64encode(svg_text.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def _build_synthetic_roof_svg() -> str:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 280 176">'
        '<defs>'
        '<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#132238"/><stop offset="100%" stop-color="#1d3552"/>'
        '</linearGradient>'
        '<linearGradient id="roof" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0%" stop-color="#9a4d22"/><stop offset="100%" stop-color="#5a2b12"/>'
        '</linearGradient>'
        '</defs>'
        '<rect width="280" height="176" fill="url(#sky)"/>'
        '<rect y="128" width="280" height="48" fill="#172433"/>'
        '<polygon points="24,96 140,34 256,96" fill="url(#roof)" stroke="#fbbf24" stroke-width="2"/>'
        '<path d="M56,82 C78,66 106,56 132,48 C116,68 96,80 68,90 Z" fill="#1b1b1f" opacity="0.78"/>'
        '<path d="M138,44 C166,56 192,68 214,86 C188,80 162,68 136,56 Z" fill="#1b1b1f" opacity="0.55"/>'
        '<rect x="44" y="96" width="192" height="58" fill="#233245" stroke="#475569" stroke-width="1.5"/>'
        '<rect x="64" y="114" width="66" height="40" rx="2" fill="#334155" stroke="#64748b"/>'
        '<rect x="154" y="112" width="28" height="24" rx="2" fill="#38bdf8" opacity="0.35" stroke="#38bdf8"/>'
        '<rect x="192" y="112" width="28" height="24" rx="2" fill="#38bdf8" opacity="0.35" stroke="#38bdf8"/>'
        '<rect x="8" y="8" width="118" height="20" rx="5" fill="#05070a" fill-opacity="0.78" stroke="#fbbf24" stroke-opacity="0.6"/>'
        '<text x="16" y="21" fill="#fbbf24" font-family="monospace" font-size="9.5" font-weight="700">BINARY MMS · MD5 OK</text>'
        '</svg>'
    )
    return _svg_data_uri(svg)


def _build_synthetic_paver_svg() -> str:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 280 176">'
        '<rect width="280" height="176" fill="#0d1724"/>'
        '<rect x="14" y="24" width="252" height="132" rx="8" fill="#1e293b" stroke="#38bdf8" stroke-opacity="0.4"/>'
        '<g stroke="#334155" stroke-width="2">'
        '<line x1="14" y1="56" x2="266" y2="56"/><line x1="14" y1="88" x2="266" y2="88"/>'
        '<line x1="14" y1="120" x2="266" y2="120"/>'
        '<line x1="76" y1="24" x2="76" y2="156"/><line x1="140" y1="24" x2="140" y2="156"/>'
        '<line x1="204" y1="24" x2="204" y2="156"/>'
        '</g>'
        '<ellipse cx="144" cy="96" rx="46" ry="22" fill="#b45309" opacity="0.45"/>'
        '<rect x="8" y="8" width="136" height="20" rx="5" fill="#05070a" fill-opacity="0.82" stroke="#00ffa3" stroke-opacity="0.6"/>'
        '<text x="16" y="21" fill="#00ffa3" font-family="monospace" font-size="9.5" font-weight="700">WALKWAY · LOCOMO-V2</text>'
        '</svg>'
    )
    return _svg_data_uri(svg)


def _build_demo_payload(repo_root: str) -> Dict[str, object]:
    version_path = os.path.join(repo_root, "VERSION")
    version = "1.4.0"
    if os.path.isfile(version_path):
        with open(version_path, "r", encoding="utf-8") as vf:
            version = vf.read().strip() or version

    plugin_path = os.path.join(repo_root, "aim-plugin.json")
    with open(plugin_path, "r", encoding="utf-8") as pf:
        plugin = json.load(pf)

    user_guide = dict(load_user_guide(repo_root))
    user_guide["path"] = "docs/USER_GUIDE.md"
    roof_thumb = _build_synthetic_roof_svg()
    paver_thumb = _build_synthetic_paver_svg()

    sources = [
        {
            "id": "primary",
            "kind": "primary",
            "label": "Primary Business Exocortex (Calls + SMS/MMS + Merged)",
            "note_count": 2253,
            "earliest_date": "2019-06-14",
            "latest_date": "2026-12-27",
        },
        {
            "id": "cluster:business",
            "kind": "cluster",
            "label": "Cluster: business",
            "note_count": 2297,
            "earliest_date": "2019-08-01",
            "latest_date": "2026-12-27",
        },
        {
            "id": "mailbox:ops",
            "kind": "mailbox",
            "label": "Mailbox: ops",
            "note_count": 1939,
            "earliest_date": "2020-01-11",
            "latest_date": "2026-12-27",
        },
        {
            "id": "mailbox:dispatch",
            "kind": "mailbox",
            "label": "Mailbox: dispatch",
            "note_count": 1811,
            "earliest_date": "2020-04-03",
            "latest_date": "2026-12-27",
        },
        {
            "id": "gcal:ops_example.com",
            "kind": "gcal",
            "label": "Calendar: ops@example.com",
            "note_count": 1448,
            "earliest_date": "2021-02-09",
            "latest_date": "2027-02-15",
        },
        {
            "id": "gcal:personal_example.com",
            "kind": "gcal",
            "label": "Calendar: personal@example.com",
            "note_count": 612,
            "earliest_date": "2022-01-01",
            "latest_date": "2027-01-30",
        },
    ]

    timelines = {
        "primary": {
            "2026-12-27": [
                {
                    "id": "primary:2026-12-27.md:0",
                    "time": "10:12 AM",
                    "kind": "MMS + Vision",
                    "type": "mms",
                    "actor": "Jordan Miller (Binary MMS via Delta Sync v1)",
                    "meta": "media/mms_9f4a21c8.jpg · MD5 Deduped",
                    "summary": "Here is the north slope right above the two-car garage.",
                    "details": (
                        "[Visual Context — locomo-v2 / qwen2.5vl:3b]: "
                        "Single-story residential Spanish barrel-tile roof under overcast light showing dark "
                        "gloeocapsa magma algae streaking along the north-facing pitch above a concrete driveway and trimmed shrubs."
                    ),
                    "media": [roof_thumb],
                },
                {
                    "id": "primary:2026-12-27.md:1",
                    "time": "10:14 AM",
                    "kind": "Diarized Call",
                    "type": "call",
                    "actor": "Jordan Miller (+1-555-0142)",
                    "meta": "Incoming Call · 3m 42s · GOLDEN",
                    "summary": "Speaker-diarized call transcript automatically interleaved via Whisper large-v3 + Pyannote 3.1.",
                    "details": (
                        "Speaker B (Client): Hi! I sent over a couple photos of our barrel-tile roof—there's dark algae on the north side above the garage.\n"
                        "Speaker A (Operator): Got them right here. That's a straightforward soft wash—$685 including rinsing all the landscaping around the driveway.\n"
                        "Speaker B (Client): Sounds great. Can we lock in Tuesday December 29th at 9:30 AM? Gate code is 4821."
                    ),
                    "media": [],
                    "transcript_file": "phone_20261227-101400_5550142.md",
                    "transcript_url": "/api/transcript/phone_20261227-101400_5550142.md",
                },
                {
                    "id": "primary:2026-12-27.md:2",
                    "time": "10:19 AM",
                    "kind": "SMS / RCS",
                    "type": "sms",
                    "actor": "Jordan Miller (Unlocked RCS)",
                    "meta": "RCS · Delta Sync v1",
                    "summary": "Awesome, just saw the quote email hit my inbox. See you Tuesday at 9:30 AM! Gate code is #4821.",
                    "details": "",
                    "media": [],
                },
                {
                    "id": "primary:2026-12-27.md:3",
                    "time": "10:21 AM",
                    "kind": "IMAP Email",
                    "type": "email",
                    "actor": "Estimate #2048 — 418 Pelican Way Roof Soft Wash",
                    "meta": "Gmail IMAP XOAUTH2 · .eml Archived",
                    "summary": "Outbound quote sent ($685.00 itemized soft wash + plant pre-rinse). Verbatim RFC-5322 copy saved to conversations/email_archive/.",
                    "details": "To: jordan.miller@example.com | Subject: Estimate #2048 — 418 Pelican Way Roof Soft Wash | Folder: [Gmail]/Sent Mail",
                    "media": [],
                },
                {
                    "id": "primary:2026-12-27.md:4",
                    "time": "02:05 PM",
                    "kind": "Google Calendar",
                    "type": "gcal",
                    "actor": "ops@example.com",
                    "meta": "Synced via Calendar API v3",
                    "summary": "Barrel-Tile Soft Wash — 418 Pelican Way ($685) scheduled for Tue Dec 29 at 9:30 AM.",
                    "details": "Alerts: 30m popup, 30m email | Gate code: #4821 | Linked to Estimate #2048",
                    "media": [],
                },
            ],
            "2026-12-22": [
                {
                    "id": "primary:2026-12-22.md:0",
                    "time": "01:15 PM",
                    "kind": "MMS + Vision",
                    "type": "mms",
                    "actor": "Maya Chen — Harbor Crest HOA",
                    "meta": "media/mms_4c11a8d2.jpg · MD5 Deduped",
                    "summary": "Clubhouse entry pavers near the fountain—irrigation rust stain on center tiles.",
                    "details": (
                        "[Visual Context — locomo-v2 / qwen2.5vl:3b]: "
                        "Interlocking grey concrete walkway pavers outside a commercial clubhouse entrance with orange-brown "
                        "iron irrigation staining across four central paver blocks."
                    ),
                    "media": [paver_thumb],
                },
                {
                    "id": "primary:2026-12-22.md:1",
                    "time": "01:28 PM",
                    "kind": "Diarized Call",
                    "type": "call",
                    "actor": "Maya Chen (+1-555-0199)",
                    "meta": "Outgoing Call · 4m 18s · GOLDEN",
                    "summary": "Confirmed clubhouse walkway & paver sealing walkthrough for Wednesday Dec 30 at 1:00 PM.",
                    "details": (
                        "Speaker A (Operator): I reviewed the walkway photo—that's classic well-water iron rust. We can neutralize it before sealing.\n"
                        "Speaker B (Client): Perfect. Board meets Friday, so if we walk it Wednesday at 1:00 PM we can sign off on the invoice."
                    ),
                    "media": [],
                },
                {
                    "id": "primary:2026-12-22.md:2",
                    "time": "02:04 PM",
                    "kind": "IMAP Email",
                    "type": "email",
                    "actor": "Harbor Crest HOA — Proposal & COI PDF",
                    "meta": "Cluster: business · .eml Archived",
                    "summary": "Sent updated Certificate of Insurance and itemized paver rust-removal + seal proposal ($1,450).",
                    "details": "Attachments: HarborCrest_Proposal_2026.pdf, COI_2026.pdf",
                    "media": [],
                },
            ],
            "2026-12-18": [
                {
                    "id": "primary:2026-12-18.md:0",
                    "time": "09:40 AM",
                    "kind": "Diarized Call",
                    "type": "call",
                    "actor": "Devon Brooks (+1-555-0174)",
                    "meta": "Incoming Call · 2m 11s · GOLDEN",
                    "summary": "Requested quarterly exterior window cleaning schedule for Bayside Dental Plaza.",
                    "details": (
                        "Speaker B (Client): We'd love to lock in quarterly exterior glass cleaning starting first week of January.\n"
                        "Speaker A (Operator): I'll add recurring reminders and send over the annual maintenance agreement today."
                    ),
                    "media": [],
                },
                {
                    "id": "primary:2026-12-18.md:1",
                    "time": "10:05 AM",
                    "kind": "SMS / RCS",
                    "type": "sms",
                    "actor": "Devon Brooks",
                    "meta": "SMS · Delta Sync v1",
                    "summary": "Thanks! Please CC billing@baysidedental.example on the invoice pdf.",
                    "details": "",
                    "media": [],
                },
            ],
            "2026-12-14": [
                {
                    "id": "primary:2026-12-14.md:0",
                    "time": "03:20 PM",
                    "kind": "Field Voice Memo",
                    "type": "call",
                    "actor": "Operator (aim-recorder v0.5.0 · .m4a)",
                    "meta": "Schema v2.1 · Bookmarks: 2 · Geotagged",
                    "summary": "Site inspection notes for 804 Osprey Lane — two-story stucco soft wash + screen enclosure.",
                    "details": (
                        "Speaker A (Operator): Arrived at 804 Osprey Lane. North stucco gable has heavy mildew; bring 40-foot reach pole.\n"
                        "[00:34] Bookmark: South spigot has low pressure—use front hose bib by the mailbox.\n"
                        "[01:12] Bookmark: Quoted $540 full exterior + pool cage rinse."
                    ),
                    "media": [],
                },
            ],
        },
        "cluster:business": {
            "2026-12-27": [
                {
                    "id": "cluster:business:2026-12-27.md:0",
                    "time": "10:21 AM",
                    "kind": "IMAP Email",
                    "type": "email",
                    "actor": "ops@example.com → Jordan Miller",
                    "meta": "Cluster: business · XOAUTH2",
                    "summary": "Estimate #2048 — 418 Pelican Way Roof Soft Wash ($685.00)",
                    "details": "Includes barrel-tile roof soft wash, plant pre-rinse & post-rinse neutralization, and driveway rinse.",
                    "media": [],
                },
                {
                    "id": "cluster:business:2026-12-27.md:1",
                    "time": "11:45 AM",
                    "kind": "IMAP Email",
                    "type": "email",
                    "actor": "dispatch@example.com ← Supply Depot",
                    "meta": "Cluster: business · Invoice PDF",
                    "summary": "Order #88412 Shipped — 12.5% Sodium Hypochlorite Drums & Surfactant",
                    "details": "Carrier delivery window: Tuesday 07:30 AM – 09:00 AM at Warehouse Bay 2.",
                    "media": [],
                },
            ],
            "2026-12-22": [
                {
                    "id": "cluster:business:2026-12-22.md:0",
                    "time": "02:04 PM",
                    "kind": "IMAP Email",
                    "type": "email",
                    "actor": "ops@example.com → Maya Chen (Harbor Crest HOA)",
                    "meta": "Cluster: business · .eml Archived",
                    "summary": "Proposal #2041 — Clubhouse Walkway Rust Removal & Paver Sealing ($1,450)",
                    "details": "Attached COI_2026.pdf and 2-year seal warranty.",
                    "media": [],
                },
            ],
        },
        "mailbox:ops": {
            "2026-12-27": [
                {
                    "id": "mailbox:ops:2026-12-27.md:0",
                    "time": "10:21 AM",
                    "kind": "IMAP Email",
                    "type": "email",
                    "actor": "Jordan Miller <jordan.miller@example.com>",
                    "meta": "Isolated Vault · mailbox:ops",
                    "summary": "Re: Estimate #2048 — 418 Pelican Way Roof Soft Wash",
                    "details": "Approved! Tuesday December 29th at 9:30 AM works great. Gate code #4821.",
                    "media": [],
                },
            ],
        },
        "mailbox:dispatch": {
            "2026-12-27": [
                {
                    "id": "mailbox:dispatch:2026-12-27.md:0",
                    "time": "11:45 AM",
                    "kind": "IMAP Email",
                    "type": "email",
                    "actor": "Supply Depot <orders@supplydepot.example>",
                    "meta": "Isolated Vault · mailbox:dispatch",
                    "summary": "Order #88412 Shipped — Delivery Tue 7:30 AM",
                    "details": "2x 55-gal surfactant & neutralizer pallets confirmed.",
                    "media": [],
                },
            ],
        },
        "gcal:ops_example.com": {
            "2026-12-27": [
                {
                    "id": "gcal:ops:2026-12-27.md:0",
                    "time": "09:30 AM",
                    "kind": "Google Calendar",
                    "type": "gcal",
                    "actor": "ops@example.com",
                    "meta": "Isolated Calendar Vault",
                    "summary": "Barrel-Tile Soft Wash — 418 Pelican Way ($685) [Scheduled for Dec 29]",
                    "details": "Location: 418 Pelican Way, Harbor City, FL | Gate code #4821 | Alerts: 30m popup, 30m email",
                    "media": [],
                },
            ],
        },
        "gcal:personal_example.com": {
            "2026-12-27": [
                {
                    "id": "gcal:personal:2026-12-27.md:0",
                    "time": "06:00 PM",
                    "kind": "Google Calendar",
                    "type": "gcal",
                    "actor": "personal@example.com",
                    "meta": "Strictly Isolated Personal Vault",
                    "summary": "Family Dinner — Harbor Grille",
                    "details": "Isolated from business clusters by default (Option B).",
                    "media": [],
                },
            ],
        },
    }

    gcal_accounts = [
        {
            "slot": 1,
            "user": "ops@example.com",
            "calendar_ids": ["ops@example.com", "crew-dispatch@group.calendar.google.com"],
            "primary_calendar_id": "ops@example.com",
            "timezone": "America/New_York",
            "merge_clusters": [],
        },
        {
            "slot": 2,
            "user": "personal@example.com",
            "calendar_ids": ["personal@example.com"],
            "primary_calendar_id": "personal@example.com",
            "timezone": "America/New_York",
            "merge_clusters": [],
        },
    ]

    gcal_events = {
        "ops@example.com": [
            {
                "id": "demo_ev_101",
                "summary": "Barrel-Tile Roof Soft Wash — Jordan Miller ($685)",
                "location": "418 Pelican Way",
                "description": "Phone: +1-555-0142 | Gate code: #4821 | Estimate #2048 | North slope algae + plant pre-rinse.",
                "start": {"dateTime": "2026-12-29T09:30:00-05:00"},
                "end": {"dateTime": "2026-12-29T11:30:00-05:00"},
                "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 30}, {"method": "email", "minutes": 30}]},
            },
            {
                "id": "demo_ev_102",
                "summary": "HOA Clubhouse Walkway & Paver Walkthrough — Maya Chen",
                "location": "Harbor Crest Clubhouse, 910 Bayview Blvd",
                "description": "Phone: +1-555-0199 | Inspect fountain iron rust stain + finalize $1,450 sealing proposal.",
                "start": {"dateTime": "2026-12-30T13:00:00-05:00"},
                "end": {"dateTime": "2026-12-30T14:00:00-05:00"},
                "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 30}, {"method": "email", "minutes": 60}]},
            },
            {
                "id": "demo_ev_103",
                "summary": "Stucco Soft Wash + Screen Enclosure — 804 Osprey Lane ($540)",
                "location": "804 Osprey Lane",
                "description": "Use front hose bib by mailbox (south spigot low pressure). Bring 40-ft reach pole.",
                "start": {"dateTime": "2026-12-31T08:30:00-05:00"},
                "end": {"dateTime": "2026-12-31T10:30:00-05:00"},
                "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 30}]},
            },
            {
                "id": "demo_ev_104",
                "summary": "Quarterly Exterior Window Cleaning — Bayside Dental Plaza ($420)",
                "location": "1220 Marina Ave, Suite B",
                "description": "Contact: Devon Brooks (+1-555-0174) | CC billing@baysidedental.example on invoice PDF.",
                "start": {"dateTime": "2027-01-04T08:00:00-05:00"},
                "end": {"dateTime": "2027-01-04T09:30:00-05:00"},
                "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 15}, {"method": "email", "minutes": 1440}]},
            },
        ],
        "personal@example.com": [
            {
                "id": "demo_ev_201",
                "summary": "Family Dinner — Harbor Grille",
                "location": "Harbor Grille Waterfront",
                "description": "Strictly isolated personal calendar (never merged into business vaults).",
                "start": {"dateTime": "2026-12-29T18:30:00-05:00"},
                "end": {"dateTime": "2026-12-29T20:00:00-05:00"},
                "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 30}]},
            },
        ],
    }

    overview = {
        "version": version,
        "counts": {
            "daily_notes": 2253,
            "talker_audio": 15780,
            "draft_transcripts": 15780,
            "diarized_transcripts": 12188,
            "media_files": 11521,
            "sources_total": len(sources),
            "clusters": 1,
            "mailboxes": 2,
            "email_archived_accounts": ["ops", "dispatch"],
            "gcal_calendars": 7,
            "gcal_active_events": 3053,
            "lancedb_ready": True,
        },
        "onboarding": {
            "modules": {
                "email": {
                    "state": "ready",
                    "summary": "2 OAuth/IMAP mailboxes connected (ops, dispatch) · cluster 'business' active · 65,943 .eml archived",
                    "details": {
                        "archive_raw": True,
                        "merge_accounts": [],
                        "clusters": {"business": ["ops", "dispatch"]},
                        "accounts": [
                            {"slot": 1, "name": "ops", "user": "ops@example.com", "host": "imap.gmail.com", "port": 993, "auth": "oauth2"},
                            {"slot": 2, "name": "dispatch", "user": "dispatch@example.com", "host": "imap.gmail.com", "port": 993, "auth": "oauth2"},
                        ],
                    },
                },
                "gcal": {
                    "state": "ready",
                    "summary": "2 Google accounts connected (3 calendars, bi-directional CRUD + reminders active)",
                    "details": {
                        "accounts": gcal_accounts,
                        "known_google_accounts": ["ops@example.com", "dispatch@example.com", "personal@example.com"],
                    },
                },
            },
            "avenues": {
                "delta_sync_receiver": {
                    "state": "ready",
                    "summary": "HTTP/Tailscale Delta Receiver :8765 active · prod-primary + dev-phone isolated",
                },
                "audio_diarization": {
                    "state": "ready",
                    "summary": "Whisper large-v3 + Pyannote 3.1 (OOM-guarded 10-min chunks · .amr/.m4a/.ogg/.flac)",
                },
                "lancedb_exocortex": {
                    "state": "ready",
                    "summary": "talker_cartridge.lance online · 231,288 vector + BM25 FTS chunks (nomic-embed-text)",
                },
                "obsidian_vault": {
                    "state": "ready",
                    "summary": "Turnkey Obsidian Daily Notes vault + Liam Cain Calendar plugin synced",
                },
            },
        },
    }

    return {
        "overview": overview,
        "plugin": plugin,
        "user_guide": user_guide,
        "sources": sources,
        "timelines": timelines,
        "gcal_accounts": gcal_accounts,
        "gcal_events": gcal_events,
    }


def _build_demo_adapter_script(payload: Dict[str, object]) -> str:
    # Escape </script> defensively so embedded JSON can never close the script tag prematurely
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f"""<script>
    // Generated by core/build_demo_docs.py — 1-to-1 Browser Preview Adapter (100% synthetic PII-free data)
    window.__AIM_DEMO_MODE__ = true;
    (function() {{
      const DEMO = {payload_json};
      const monthCounts = {{
        primary: {{ '2026-12-14': 2, '2026-12-18': 4, '2026-12-22': 7, '2026-12-27': 12 }},
        'cluster:business': {{ '2026-12-22': 3, '2026-12-27': 6 }},
        'mailbox:ops': {{ '2026-12-27': 4 }},
        'mailbox:dispatch': {{ '2026-12-27': 3 }},
        'gcal:ops_example.com': {{ '2026-12-27': 2, '2026-12-29': 3, '2026-12-30': 2 }},
        'gcal:personal_example.com': {{ '2026-12-27': 1, '2026-12-29': 1 }}
      }};
      let evSeq = 900;

      function parseBody(opts) {{
        if (!opts || !opts.body) return {{}};
        try {{ return JSON.parse(opts.body); }} catch {{ return {{}}; }}
      }}

      function parseReminders(spec) {{
        if (!spec || spec === 'default') return {{ useDefault: true }};
        const overrides = String(spec).split(',').map(s => s.trim()).filter(Boolean).map(tok => {{
          const [dur, method] = tok.split(':');
          let mins = parseInt(dur, 10) || 30;
          if (/h$/i.test(dur)) mins = (parseInt(dur, 10) || 1) * 60;
          if (/d$/i.test(dur)) mins = (parseInt(dur, 10) || 1) * 1440;
          return {{ method: (method || 'popup').toLowerCase(), minutes: mins }};
        }});
        return {{ useDefault: false, overrides }};
      }}

      function searchDemo(query, sourceFilter, limit) {{
        const terms = String(query || '').toLowerCase().split(/\\s+/).filter(Boolean);
        const hits = [];
        for (const [srcId, daysObj] of Object.entries(DEMO.timelines)) {{
          if (sourceFilter && srcId !== sourceFilter) continue;
          for (const [dateStr, entries] of Object.entries(daysObj)) {{
            for (const e of entries) {{
              const hay = `${{e.actor || ''}} ${{e.kind || ''}} ${{e.summary || ''}} ${{e.details || ''}}`.toLowerCase();
              let matched = 0;
              for (const t of terms) if (hay.includes(t)) matched++;
              if (!terms.length || matched > 0) {{
                const pct = terms.length ? Math.min(98, 72 + Math.round((matched / terms.length) * 24)) : 90;
                const snippet = e.details ? `${{e.summary}} — ${{e.details.replace(/\\n/g, ' ')}}` : e.summary;
                hits.push({{
                  source: srcId,
                  date: dateStr,
                  session_id: e.id,
                  type: e.type || 'note',
                  actor: e.actor || '',
                  score: `hybrid ${{pct}}%`,
                  _rank: pct,
                  snippet: snippet.length > 280 ? snippet.slice(0, 277) + '...' : snippet
                }});
              }}
            }}
          }}
        }}
        hits.sort((a, b) => b._rank - a._rank || b.date.localeCompare(a.date));
        const sliced = hits.slice(0, limit || 30).map(({{ _rank, ...rest }}) => rest);
        return {{ query, engine: 'lancedb_hybrid_demo (nomic-embed-text + BM25 FTS)', count: sliced.length, results: sliced }};
      }}

      window.__AIM_DEMO_ADAPTER__ = {{
        async handle(rawPath, opts = {{}}) {{
          const method = (opts.method || 'GET').toUpperCase();
          const url = new URL(rawPath, 'http://demo.local');
          const p = url.pathname;
          const qs = url.searchParams;

          if (p === '/api/health') return {{ status: 'ok', service: 'aim-calendar-ui-demo', version: DEMO.overview.version, auth_enabled: false }};
          if (p === '/api/auth/status') return {{ enabled: false, authenticated: true, setup_required: false, user: null, session_days: 14, passkeys_available: false, webauthn_supported: true, enrolled_passkeys: [] }};
          if (p === '/api/overview') return DEMO.overview;
          if (p === '/api/plugin') return DEMO.plugin;
          if (p === '/api/docs/user-guide') return DEMO.user_guide;
          if (p === '/api/sources') return {{ sources: DEMO.sources }};

          if (p === '/api/timeline') {{
            const srcId = qs.get('source') || 'primary';
            const src = DEMO.sources.find(s => s.id === srcId) || DEMO.sources[0];
            const srcDays = DEMO.timelines[src.id] || DEMO.timelines.primary;
            const dates = Object.keys(srcDays).sort();
            const reqDate = qs.get('date');
            const selected = (reqDate && srcDays[reqDate]) ? reqDate : (reqDate || dates[dates.length - 1] || '2026-12-27');
            const month = qs.get('month') || selected.slice(0, 7);
            const mdays = month === '2026-12' ? (monthCounts[src.id] || monthCounts.primary) : {{}};
            return {{
              source: src,
              date: selected,
              month,
              month_days: mdays,
              total_dates: src.note_count,
              entries: srcDays[selected] || []
            }};
          }}

          if (p === '/api/search') {{
            return searchDemo(qs.get('q') || '', qs.get('source') || '', Number(qs.get('limit') || 30));
          }}

          if (p === '/api/gcal/accounts' || p === '/api/calendar/accounts') {{
            const lv = [{{ slot: 1, name: 'aim-md-demo', label: 'aim-md Local Vault (Demo)', user: 'local:aim-md-demo', account: 'local:aim-md-demo', source_id: 'vault:aim-md-demo', provider: 'local_vault', timezone: 'America/New_York', exists: true, ics_url: '/api/calendar/ics?vault=aim-md-demo' }}];
            return {{
              calendar_mode: 'hybrid',
              accounts: p === '/api/calendar/accounts' ? DEMO.gcal_accounts.concat(lv) : DEMO.gcal_accounts,
              gcal_accounts: DEMO.gcal_accounts,
              local_vaults: lv,
              default_account: DEMO.gcal_accounts[0].user
            }};
          }}

          if ((p === '/api/gcal/events' || p === '/api/calendar/events') && method === 'GET') {{
            const acct = qs.get('account') || DEMO.gcal_accounts[0].user;
            if (acct.startsWith('local:')) {{
              return {{
                configured: true,
                provider: 'local_vault',
                account: acct,
                calendar_id: 'aim-md-demo',
                timezone: 'America/New_York',
                ics_url: '/api/calendar/ics?vault=aim-md-demo',
                events: [{{ id: 'local:aim-md-demo:demo1', summary: 'Offline aim-md Markdown Review', start: {{ dateTime: '2026-10-16T10:00:00-04:00' }}, end: {{ dateTime: '2026-10-16T10:30:00-04:00' }}, provider: 'local_vault', rel_path: 'calendar/events/2026-10-16_review.md', source_kind: 'frontmatter_note', reminders: {{ useDefault: true }} }}]
              }};
            }}
            const meta = DEMO.gcal_accounts.find(a => a.user === acct) || DEMO.gcal_accounts[0];
            return {{
              configured: true,
              provider: acct === 'all' ? 'hybrid' : 'gcal',
              account: acct === 'all' ? 'all' : meta.user,
              calendar_id: meta.primary_calendar_id,
              timezone: meta.timezone,
              events: DEMO.gcal_events[meta.user] || []
            }};
          }}

          if ((p === '/api/gcal/events' || p === '/api/calendar/events') && method === 'POST') {{
            const body = parseBody(opts);
            const acct = body.account || DEMO.gcal_accounts[0].user;
            const ev = {{
              id: (String(acct).startsWith('local:') ? 'local:aim-md-demo:' : 'demo_ev_') + (++evSeq),
              summary: body.title || 'New Demo Event',
              location: body.location || '',
              description: body.description || '',
              provider: String(acct).startsWith('local:') ? 'local_vault' : 'gcal',
              start: {{ dateTime: (body.start || '2026-12-29T10:00') + ':00-05:00' }},
              reminders: parseReminders(body.reminders)
            }};
            DEMO.gcal_events[acct] = DEMO.gcal_events[acct] || [];
            DEMO.gcal_events[acct].unshift(ev);
            return {{ ok: true, event: ev, mode: 'demo_in_memory' }};
          }}

          if ((p.startsWith('/api/gcal/events/') || p.startsWith('/api/calendar/events/')) && method === 'PATCH') {{
            const prefix = p.startsWith('/api/gcal/events/') ? '/api/gcal/events/' : '/api/calendar/events/';
            const evId = decodeURIComponent(p.slice(prefix.length));
            const body = parseBody(opts);
            const acct = body.account || DEMO.gcal_accounts[0].user;
            const ev = (DEMO.gcal_events[acct] || []).find(x => x.id === evId);
            if (!ev) throw new Error('Demo event not found');
            if (body.title) ev.summary = body.title;
            if (body.location !== undefined) ev.location = body.location;
            if (body.description !== undefined) ev.description = body.description;
            if (body.reminders) ev.reminders = parseReminders(body.reminders);
            return {{ ok: true, event: ev, mode: 'demo_in_memory' }};
          }}

          if ((p.startsWith('/api/gcal/events/') || p.startsWith('/api/calendar/events/')) && method === 'DELETE') {{
            const prefix = p.startsWith('/api/gcal/events/') ? '/api/gcal/events/' : '/api/calendar/events/';
            const evId = decodeURIComponent(p.slice(prefix.length));
            const acct = qs.get('account') || DEMO.gcal_accounts[0].user;
            DEMO.gcal_events[acct] = (DEMO.gcal_events[acct] || []).filter(x => x.id !== evId);
            return {{ ok: true, deleted: evId, mode: 'demo_in_memory' }};
          }}

          if (p === '/api/reminders' && method === 'GET') {{
            const assignee = (qs.get('assignee') || '').toLowerCase();
            DEMO._reminders = DEMO._reminders || [
              {{ id: 1, title: 'Confirm gate code #4821 with Jordan Miller', status: 'PENDING', priority: 'high', assignee: 'operator', phone: '+1-555-0142', channels: ['gcal', 'ntfy'], notify_gcal: true, notify_ntfy: true, gcal_event_id: 'demo_gcal_1' }},
              {{ id: 2, title: 'Send HOA paver sealing walkthrough invite to Maya Chen', status: 'NOTIFIED', priority: 'urgent', assignee: 'operator', phone: '+1-555-0199', channels: ['ntfy'], notify_gcal: false, notify_ntfy: true }}
            ];
            const filtered = DEMO._reminders.filter(r => r.status !== 'DONE' && (!assignee || r.assignee === assignee));
            return {{ reminders: filtered, count: filtered.length }};
          }}

          if (p === '/api/reminders' && method === 'POST') {{
            const body = parseBody(opts);
            DEMO._reminders = DEMO._reminders || [];
            const notifyGcal = Boolean(body.notify_gcal || (Array.isArray(body.channels) && body.channels.includes('gcal')));
            const notifyNtfy = body.notify_ntfy !== undefined ? Boolean(body.notify_ntfy) : (!Array.isArray(body.channels) || body.channels.includes('ntfy'));
            const channels = [];
            if (notifyGcal) channels.push('gcal');
            if (notifyNtfy) channels.push('ntfy');
            const gcalId = notifyGcal ? `demo_gcal_${{DEMO._reminders.length + 10}}` : '';
            const item = {{ id: DEMO._reminders.length + 10, title: body.title || 'New Reminder', status: 'PENDING', priority: body.priority || 'high', assignee: body.assignee || 'operator', phone: body.phone || '', channels, notify_gcal: notifyGcal, notify_ntfy: notifyNtfy, gcal_event_id: gcalId }};
            DEMO._reminders.unshift(item);
            return {{ ok: true, reminder: item, gcal_sync: {{ requested: notifyGcal, ok: notifyGcal, event_id: gcalId }} }};
          }}

          if (p === '/api/reminders/seed' && method === 'POST') {{
            return {{ ok: true, created_count: 1, skipped_count: 1 }};
          }}

          if (p.startsWith('/api/reminders/') && method === 'POST') {{
            const m = p.match(/^\\/api\\/reminders\\/(\\d+)\\/(done|snooze|dismiss)$/);
            if (m && DEMO._reminders) {{
              const rid = Number(m[1]);
              const act = m[2];
              const found = DEMO._reminders.find(r => r.id === rid);
              if (found) found.status = act === 'done' ? 'DONE' : (act === 'snooze' ? 'SNOOZED' : 'DISMISSED_WITH_NOTE');
            }}
            return {{ ok: true, mode: 'demo_in_memory' }};
          }}

          if (p === '/api/concierge/reminders') {{
            return {{
              connected: true,
              configured: true,
              reminders: [
                {{ id: 1, title: 'Confirm gate code #4821 with Jordan Miller', status: 'PENDING', phone: '+1-555-0142' }},
                {{ id: 2, title: 'Send HOA paver sealing walkthrough invite to Maya Chen', status: 'NOTIFIED', phone: '+1-555-0199' }}
              ]
            }};
          }}

          if (p.startsWith('/api/concierge/reminders/')) {{
            return {{ ok: true, status: 'DONE', mode: 'demo_in_memory' }};
          }}

          if (p === '/api/analyst/bootstrap') {{
            DEMO._macros = DEMO._macros || [
              {{ id: 'm1', label: 'Morning Briefing', prompt: '/briefing', pinned: true, voice_triggers: ['morning briefing', 'brief me'] }},
              {{ id: 'm2', label: 'Unreturned Calls', prompt: '/signals', pinned: true, voice_triggers: ['unreturned calls', 'missed calls'] }},
              {{ id: 'm3', label: 'Next 3 Days', prompt: '/schedule', pinned: true, voice_triggers: ['next 3 days', 'next three days'] }},
              {{ id: 'm4', label: 'Add Reminder', prompt: '/remind ', pinned: true, voice_triggers: ['add reminder'] }}
            ];
            return {{
              persona: {{ name: 'AI Office Manager', subtitle: 'Sovereign Exocortex Assistant', assignees: ['operator'], ntfy_configured: false }},
              open_reminders_count: 2,
              active_thread: {{ thread_id: 'thr_demo_01', gen_number: 1, title: 'Gen 1 — Office Manager', status: 'active', tokens_est: 4200 }},
              threads: [{{ thread_id: 'thr_demo_01', gen_number: 1, title: 'Gen 1 — Office Manager', status: 'active', message_count: 2, last_preview: 'Morning Briefing ready...' }}],
              messages: [
                {{ role: 'user', content: '/briefing', gen_number: 1 }},
                {{
                  role: 'assistant',
                  gen_number: 1,
                  content: '### Morning Briefing\\n- **Upcoming Job:** Tue Dec 29 09:30 — Barrel-Tile Soft Wash (418 Pelican Way, $685)\\n- **Flagged Lead:** Maya Chen HOA clubhouse paver rust walkthrough Wed Dec 30 1:00 PM\\n\\n🔊 Morning briefing ready: one roof soft wash tomorrow morning and one HOA walkthrough on Wednesday.',
                  spoken_summary: 'Morning briefing ready: one roof soft wash tomorrow morning and one HOA walkthrough on Wednesday.',
                  tool_events: [
                    {{ tool: 'get_recent_business_signals', ok: true, summary: 'Business signals: 2 flagged' }},
                    {{ tool: 'list_calendar_events', ok: true, summary: 'Schedule (ops@example.com): 2 events' }}
                  ],
                  action_links: [
                    {{ kind: 'timeline', label: 'Open 2026-12-27 (primary)', source: 'primary', date: '2026-12-27' }},
                    {{ kind: 'transcript', label: 'Transcript: 10:14 AM Jordan Miller', url: '/api/transcript/phone_20261227-101400_5550142.md' }},
                    {{ kind: 'schedule', label: 'Open Live Schedule & Notices' }}
                  ],
                  pending_approvals: []
                }}
              ],
              pending_approvals: [],
              macros: DEMO._macros,
              slash_commands: [
                {{ command: '/briefing', description: 'Run Morning Briefing' }},
                {{ command: '/signals', description: 'List flagged business signals' }},
                {{ command: '/schedule', description: 'Show next 7 days schedule' }},
                {{ command: '/search', description: 'Search exocortex' }}
              ],
              provider: {{ name: 'demo', model: 'deepseek-chat (preview)', mcp_connected: true, mcp_tool_count: 9 }},
              baton: {{ tokens_est: 4200, soft_limit: 300000, hard_limit: 500000 }}
            }};
          }}

          if (p === '/api/analyst/macros') {{
            const defaultDemoMacros = [
              {{ id: 'm1', label: 'Morning Briefing', prompt: '/briefing', pinned: true, voice_triggers: ['morning briefing', 'brief me'] }},
              {{ id: 'm2', label: 'Unreturned Calls', prompt: '/signals', pinned: true, voice_triggers: ['unreturned calls', 'missed calls'] }},
              {{ id: 'm3', label: 'Next 3 Days', prompt: '/schedule', pinned: true, voice_triggers: ['next 3 days', 'next three days'] }},
              {{ id: 'm4', label: 'Add Reminder', prompt: '/remind ', pinned: true, voice_triggers: ['add reminder'] }}
            ];
            if (method === 'POST') {{
              const body = parseBody(opts);
              if (body.reset) {{
                DEMO._macros = defaultDemoMacros;
              }} else if (Array.isArray(body.macros) && body.macros.length) {{
                DEMO._macros = body.macros.map((m, idx) => ({{
                  id: String(m.id || ('dm_' + idx)),
                  label: String(m.label || 'Macro').slice(0, 48),
                  prompt: String(m.prompt || ''),
                  pinned: m.pinned !== false,
                  voice_triggers: Array.isArray(m.voice_triggers) ? m.voice_triggers : []
                }}));
              }}
            }}
            DEMO._macros = DEMO._macros || defaultDemoMacros;
            return {{ macros: DEMO._macros }};
          }}

          if (p === '/api/analyst/chat' && method === 'POST') {{
            const body = parseBody(opts);
            return {{
              turn_id: body.turn_id || 'turn_demo',
              status: 'done',
              content: `### AI Office Manager Preview\\nProcessed "${{body.prompt || ''}}" against synthetic scoped MCP tools.\\n\\n🔊 Preview reply complete.`,
              spoken_summary: 'Preview reply complete.',
              tool_events: [{{ tool: 'search_exocortex', ok: true, summary: 'Scoped MCP check complete' }}],
              action_links: [{{ kind: 'timeline', label: 'Open 2026-12-27 (primary)', source: 'primary', date: '2026-12-27' }}],
              pending_approvals: []
            }};
          }}

          if (p.startsWith('/api/analyst/')) {{
            return {{ ok: true, results: [], messages: [], threads: [], mode: 'demo_in_memory' }};
          }}

          if (p.startsWith('/api/transcript/')) {{
            const fname = decodeURIComponent(p.slice('/api/transcript/'.length));
            return {{
              filename: fname,
              stem: fname.replace(/\\.md$/i, ''),
              source: 'diarized',
              frontmatter: {{
                contact: 'Jordan Miller (+1-555-0142)',
                date: '20261227-101400',
                duration: '222.00s',
                model: 'large-v3 + pyannote',
              }},
              body: [
                '[SPEAKER_01] [0.40s -> 6.80s] Hi! I sent over a couple photos of our barrel-tile roof — there is dark algae on the north side above the garage.',
                '[SPEAKER_00] [7.10s -> 15.90s] Got them right here. That is a straightforward soft wash — $685 including pre-rinsing all the landscaping around the driveway.',
                '[SPEAKER_01] [16.20s -> 22.50s] Sounds great. Can we lock in Tuesday December 29th at 9:30 AM? Gate code is 4821.',
              ].join('\\n'),
              audio_file: '',
              audio_url: '',
              audio_download_url: '',
            }};
          }}

          if (p.startsWith('/api/onboard/')) {{
            const body = parseBody(opts);
            return {{
              ok: true,
              mode: 'interactive_browser_demo',
              endpoint: p,
              action: body.action || 'test',
              message: 'Simulated success in browser preview. Run core/web_ui.py or core/onboard.py locally to execute against live credentials.',
              account_count: DEMO.gcal_accounts.length,
              calendar_count: 3,
              email: body.user || 'ops@example.com',
              token_file: 'conversations/.oauth_tokens/google_ops_example.com.json',
              calendars: [
                {{ id: 'ops@example.com', summary: 'Operations Schedule', primary: true, accessRole: 'owner' }},
                {{ id: 'crew-dispatch@group.calendar.google.com', summary: 'Crew Dispatch', primary: false, accessRole: 'writer' }}
              ]
            }};
          }}

          throw new Error(`Demo adapter: unhandled route ${{method}} ${{p}}`);
        }}
      }};
    }})();
  </script>"""


def generate_demo_html(repo_root: str = _REPO_ROOT) -> str:
    src_html_path = os.path.join(repo_root, "core", "web", "index.html")
    icon_svg_path = os.path.join(repo_root, "core", "web", "icon.svg")
    favicon_svg_path = os.path.join(repo_root, "core", "web", "favicon.svg")

    with open(src_html_path, "r", encoding="utf-8") as f:
        html = f.read()

    if ADAPTER_SLOT not in html:
        raise RuntimeError(f"Missing {ADAPTER_SLOT!r} marker in {src_html_path}")

    with open(icon_svg_path, "r", encoding="utf-8") as f:
        icon_uri = _svg_data_uri(f.read())
    with open(favicon_svg_path, "r", encoding="utf-8") as f:
        favicon_uri = _svg_data_uri(f.read())

    payload = _build_demo_payload(repo_root)
    adapter_script = _build_demo_adapter_script(payload)

    out = html.replace('href="/favicon.svg"', f'href="{favicon_uri}"')
    out = out.replace('src="/icon.svg"', f'src="{icon_uri}"')
    out = out.replace('<link rel="manifest" href="/manifest.webmanifest" />\n', "")
    out = out.replace(
        "<title>A.I.M. Calendar — Sovereign Exocortex</title>",
        "<title>A.I.M. Calendar — Interactive Exocortex Preview (1:1 Live UI)</title>",
    )
    out = out.replace(ADAPTER_SLOT, adapter_script, 1)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Build 1-to-1 GitHub Pages demo from core/web/index.html")
    parser.add_argument("--check", action="store_true", help="Fail if docs/index.html is out of sync")
    parser.add_argument("--repo-root", default=_REPO_ROOT, help="Repository root path")
    args = parser.parse_args()

    out_path = os.path.join(args.repo_root, "docs", "index.html")
    generated = generate_demo_html(args.repo_root)

    if args.check:
        if not os.path.isfile(out_path):
            print(f"[DRIFT] Missing {out_path}", file=sys.stderr)
            return 1
        with open(out_path, "r", encoding="utf-8") as f:
            current = f.read()
        if current != generated:
            print(
                "[DRIFT] docs/index.html is out of sync with core/web/index.html. "
                "Run: python3 core/build_demo_docs.py",
                file=sys.stderr,
            )
            return 1
        print("[OK] docs/index.html is in exact 1-to-1 sync with core/web/index.html")
        return 0

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(generated)
    print(f"[OK] Generated {out_path} ({len(generated):,} bytes) from core/web/index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
