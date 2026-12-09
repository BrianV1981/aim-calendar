# LanceDB Cartridge Generation

When building a massive LanceDB vector database from thousands of local text files, several architectural bottlenecks must be carefully avoided to prevent exponential slowdowns and massive disk bloat.

## Epistemic Warning: The `aim-memory` FTS Bottleneck
The default `MemoryClient.ingest_text()` function in `aim-memory` is designed for agentic, real-time use (inserting 1 memory at a time). It strictly executes `table.create_fts_index("content", replace=True)` after *every single insertion*. 

During a massive batch upload (e.g., 10,000 files), this behavior will cause the ingestion to grind to a halt. When the database reaches ~1,000 files, it will spend 99% of its compute power tearing down and rebuilding the Tantivy search index from scratch for every new chunk.

**The Solution:**
When building Cartridges in batch, you **must bypass** the `mem.ingest_text` wrapper. 
1. Build an array of payload dictionaries in RAM.
2. Direct-insert using `table.add(batch_records)` in chunks of 500 records.
3. Explicitly execute `table.create_fts_index("content", replace=True)` **only once** at the very end of the batch script to build the global search index across the fully finalized dataset.

## The 30GB Fragmentation Hazard
When inserting records via `table.add()` frequently, LanceDB treats every insert as a transaction, saving historical "versions" of the Parquet files for time travel. During Phase 2, inserting 10% of the dataset resulted in 12,000 tiny fragment files taking up **30 Gigabytes** of disk space.

**The Recovery Protocol:**
If the `.lance` folder balloons out of control, you must execute a strict compaction and purge:
```python
# 1. Compact all tiny fragmented Parquet files into dense blocks
table.optimize()

# 2. Force the deletion of all orphaned historical versions (0 seconds old)
from datetime import timedelta
table.optimize(cleanup_older_than=timedelta(seconds=0))
```
This single recovery protocol instantly reduced the database size from 30GB down to 120MB, while perfectly preserving all vectors. Batching the `table.add()` commands in groups of 500 (as mentioned above) completely prevents this fragmentation from occurring in the first place.

## Cloud Syncing (rclone)
Due to the structure of LanceDB (multiple index and Parquet files), natively uploading a `.lance` folder to Google Drive via `rclone` will fail or heavily throttle due to API rate limits on individual file creation. 

**Best Practice:** Always compress the `.lance` database (and its `README.md`) into a single `.tar.gz` archive before triggering `rclone` to ensure a rapid, continuous upload stream.

## WSL2 Mirrored Networking, Windows 11 Ollama & Outage Backfill Runbook
On WSL2 hosts configured with `networkingMode=mirrored` and `localhostForwarding=true` (`.wslconfig`), `http://127.0.0.1:11434` routes directly to the **Windows 11 Ollama** daemon to leverage Windows GPU/hardware acceleration. Keep local WSL `ollama.service` disabled so port `11434` never collides.

### Diagnosing the Windows Ollama "Ghost Tray UI" State
*   **Symptom:** `core/build_cartridge.py` or `core/ingest_to_lancedb.py` stalls with `ConnectTimeoutError` on `http://127.0.0.1:11434/api/embeddings` even though the Ollama icon is still visible in the Windows 11 system tray.
*   **Root Cause:** The Windows Ollama desktop shell (`app.log`) remains open after its background `ollama serve` daemon (`server.log`) has exited. Checking `%LOCALAPPDATA%\Ollama\app.log` confirms `dial tcp 127.0.0.1:11434: connectex: No connection could be made because the target machine actively refused it.`
*   **Fix:** Right-click the Windows 11 Ollama tray icon → **Quit Ollama**, then relaunch Ollama and verify `curl -s http://127.0.0.1:11434/api/tags` from WSL.

### Idempotent Backfill After Embedding Outages
*   **Zero Corrupt Vectors:** Both `core/build_cartridge.py` and `core/ingest_to_lancedb.py` skip chunks when `get_embedding()` returns `None`, so an outage never writes dummy/zero vectors into `talker_cartridge.lance`.
*   **Mandatory Backfill Pass:** If Ollama went offline mid-run, the active loop will have walked past files before connectivity returned without adding their `session_id` to LanceDB. Re-run `core/build_cartridge.py` once Ollama is back online; its idempotency check skips all already-indexed sessions and cleanly backfills only the skipped files before rebuilding the FTS index.
*   **Oversized Turn Limit:** `nomic-embed-text` returns HTTP `500` on rare single speaker turns exceeding its `8,192`-token context window; `build_cartridge.py` logs the retry error and safely skips that single turn without failing the file.
