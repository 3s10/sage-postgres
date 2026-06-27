# SAGE v1.0 → v2.0 Migration Guide

## Prerequisites

1. PostgreSQL 16 + pgvector + pgAudit provisioned on R740
2. Schema deployed via `schema/deploy_schema.sh`
3. `sage_app` role created with password (NOBYPASSRLS, NO SELECT on profiles)
4. SAGE v1.0 SQLite databases in `~/.hermes/sage/`
5. `sage_migrate.py` copied to target host

## Quick Start

```bash
# Set environment
export SAGE_DSN="postgresql://sage_app:***@r740/sage_memory"

# Step 1: Dry run (always do this first)
python3 sage_migrate.py --dry-run --sage-dir ~/.hermes/sage --profile default

# Step 2: Execute migration
python3 sage_migrate.py --sage-dir ~/.hermes/sage --profile default
```

## Phase 7 Cutover (5-Minute Read-Only Window)

```bash
# 1. Set SAGE SQLite read-only
chmod 444 ~/.hermes/sage/*.db

# 2. Run migration (single-pass, no resume capability)
python3 sage_migrate.py --sage-dir ~/.hermes/sage --profile default

# 3. Verify checksums match in output report
#    Look for: "CHECKSUM: ALL MATCH"

# 4. Update Hermes config to point to PostgreSQL
#    (Modify SAGE backend configuration in Hermes settings)

# 5. Re-enable writes
#    ALTER DATABASE sage_memory SET default_transaction_read_only = 'off';
```

## Command-Line Options

| Option | Default | Description |
|:---|:---|:---|
| `--sage-dir` | `~/.hermes/sage` | Directory containing SQLite databases and `.npy` embeddings |
| `--dsn` | `postgresql://sage_app:***@localhost/sage_memory` | PostgreSQL connection string |
| `--profile` | `default` | Profile ID to migrate (creates if missing) |
| `--dry-run` | `False` | Count rows and checksums; do not write to PostgreSQL |

## What Gets Migrated

| Store | SQLite Tables | Embeddings |
|:---|:---|:---|
| Graph | `nodes`, `edges` | — |
| Semantic | `facts` | `.npy` files in `embeddings/` directory |
| Episodic | `conversations`, `messages` | — |
| Feedback | `feedback` | — |

## Verification

The migration script computes SHA-256 checksums for every row:
- **SQLite checksums:** Read from source database
- **PostgreSQL checksums:** Read back after insertion
- **Result:** `CHECKSUM: ALL MATCH` or `MISMATCH DETECTED`

If checksums mismatch, the script returns exit code 1 and lists affected tables.

## Limitations

- **Single-pass:** No resume capability. If interrupted, start over.
- **No rollback:** Once committed to PostgreSQL, rollback requires PITR restore.
- **Estimated downtime:** 5 minutes for typical datasets (<100k facts).
- **Embeddings:** Only `.npy` files in `embeddings/` directory are imported. Inline embeddings in SQLite are not supported.

## Troubleshooting

### "No SQLite files found"
Check `~/.hermes/sage/` exists and contains `.db`, `.sqlite`, or `.sqlite3` files.

### "Could not connect to PostgreSQL"
Verify `SAGE_DSN` and that `sage_app` role has `CONNECT` privilege on `sage_memory`.

### "Checksum mismatch"
Usually indicates encoding differences (SQLite `TEXT` vs PostgreSQL `text`). Check specific table errors in output.

## Safety

- Always run `--dry-run` first
- Backup SQLite files before migration (`cp -r ~/.hermes/sage ~/.hermes/sage.backup`)
- Test on a non-production profile first (`--profile test`)
