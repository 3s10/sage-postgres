# SAGE v1.0 → v2.0 Migration Guide

## Prerequisites

1. PostgreSQL 16 + pgvector provisioned
2. Schema deployed via `schema/deploy_schema.sh` (superuser or `sage_schema_owner`)
3. Login roles granted: `sage_app`, `sage_migrator` (member of `sage_migrator` NOLOGIN role)
4. SAGE v1.0 SQLite databases in `~/.hermes/sage/`
5. Optional: `.npy` embeddings in `~/.hermes/sage/embeddings/`

## Quick Start

```bash
export SAGE_MIGRATE_DSN="postgresql://sage_migrator@localhost/sage"
export SAGE_DIR="$HOME/.hermes/sage"

# Dry run (reads SQLite, no PostgreSQL writes)
python3 src/sage_migrate.py --dry-run --sage-dir "$SAGE_DIR" --profile <profile-uuid>

# Live migration
python3 src/sage_migrate.py --sage-dir "$SAGE_DIR" --profile <profile-uuid>
```

## Command-Line Options

| Option | Default | Description |
|:---|:---|:---|
| `--sage-dir` | `~/.hermes/sage` | Directory with SQLite stores + optional `embeddings/` |
| `--dsn` | `$SAGE_MIGRATE_DSN` or `postgresql://sage_migrator@localhost/sage` | Migrator connection |
| `--profile` | *(required)* | Target profile UUID or name |
| `--create-profile` | off | Create profile by name (requires `SAGE_SCHEMA_DSN`) |
| `--dry-run` | off | Count batches + checksums; no PostgreSQL writes |

## What Gets Migrated

| Store | SQLite source | PostgreSQL target |
|:---|:---|:---|
| Graph nodes/edges | `graph_store.db` | `nodes`, `edges` |
| Semantic facts | `semantic_store.db` | `facts` |
| Embeddings | `embeddings/*.npy` or `embeddings/index.json` | `fact_embeddings_384` |
| Episodic | `episodic_store.db` | `conversations`, `messages` |
| Feedback | `feedback.db` | `feedback` |

## Verification

On live runs the script prints per-store row counts and embedding counts.
Success ends with:

```
MIGRATION SUCCESSFUL — CHECKSUM: ALL MATCH
```

Exit code `1` on count mismatch.

## Resumable Checkpoints

Progress is stored in `migration_state` (writable by `sage_migrator` only).
Re-run the same command to resume from `last_checkpoint`.

## Rollback

PostgreSQL data is not auto-deleted. Roll back Hermes to SQLite and fix forward,
or restore PostgreSQL from PITR backup.
