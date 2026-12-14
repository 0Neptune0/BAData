"""Content-addressed replay analysis and persistent user annotations."""

from contextlib import closing, contextmanager
import json
import os
import sqlite3

from badata.core.storage_paths import packaged_state_directory


# Bump when the analysis payload changes, independently of the game's version.
_ANALYSIS_VERSION = 2
_FIELDS = {'favorite', 'tags', 'note', 'group'}


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


class Store:
    def __init__(self):
        directory = packaged_state_directory()
        directory.mkdir(parents=True, exist_ok=True)
        self._path = directory / 'replay_analytics.sqlite3'
        with self._connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS analyses (
                    digest TEXT PRIMARY KEY NOT NULL,
                    path TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS annotations (
                    digest TEXT PRIMARY KEY NOT NULL,
                    favorite INTEGER NOT NULL DEFAULT 0,
                    tags TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    "group" TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS preferences (
                    key TEXT PRIMARY KEY NOT NULL,
                    value TEXT NOT NULL
                );
            ''')

    @contextmanager
    def _connect(self):
        # A Store can be shared by the UI and import workers, but connections cannot.
        with closing(sqlite3.connect(self._path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def save(self, path, digest, data):
        summary = {key: data.get(key) for key in ('map', 'date', 'version', 'duration_ms')}
        with self._connect() as db:
            db.execute('''
                INSERT INTO analyses (digest, path, revision, summary, payload)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(digest) DO UPDATE SET
                    path = excluded.path, revision = excluded.revision,
                    summary = excluded.summary, payload = excluded.payload
            ''', (digest, os.fspath(path), _ANALYSIS_VERSION, _encode(summary), _encode(data)))

    def rows(self) -> list[dict]:
        with self._connect() as db:
            records = db.execute('''
                SELECT a.digest, a.path, a.summary, m.favorite, m.tags, m.note, m."group"
                FROM analyses AS a LEFT JOIN annotations AS m USING (digest)
                WHERE a.revision = ? ORDER BY a.rowid DESC
            ''', (_ANALYSIS_VERSION,)).fetchall()
        return [
            dict(json.loads(row['summary']), digest=row['digest'], path=row['path'],
                 favorite=bool(row['favorite']), tags=row['tags'] or '',
                 note=row['note'] or '', group=row['group'] or '')
            for row in records
        ]

    def load(self, digest) -> dict:
        """Return an empty dict for a missing or outdated analysis."""
        with self._connect() as db:
            row = db.execute('''
                SELECT payload FROM analyses WHERE digest = ? AND revision = ?
            ''', (digest, _ANALYSIS_VERSION)).fetchone()
        return json.loads(row['payload']) if row else {}

    def update(self, digest, **fields):
        if not fields:
            return
        unknown = fields.keys() - _FIELDS
        if unknown:
            raise ValueError(f'Unknown annotation fields: {sorted(unknown)}')
        # Only update supplied columns so concurrent edits to other fields survive.
        assignments = ', '.join(f'"{name}" = ?' for name in fields)
        with self._connect() as db:
            db.execute('''
                INSERT INTO annotations (digest) VALUES (?) ON CONFLICT(digest) DO NOTHING
            ''', (digest,))
            db.execute(f'UPDATE annotations SET {assignments} WHERE digest = ?',
                       (*fields.values(), digest))

    def remove(self, digest):
        """Forget the analysis only. Reimporting the digest restores its annotations."""
        with self._connect() as db:
            db.execute('DELETE FROM analyses WHERE digest = ?', (digest,))

    def get(self, key, default=None):
        with self._connect() as db:
            row = db.execute('SELECT value FROM preferences WHERE key = ?', (key,)).fetchone()
        return json.loads(row['value']) if row else default

    def put(self, key, value):
        with self._connect() as db:
            db.execute('''
                INSERT INTO preferences (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
            ''', (key, _encode(value)))
