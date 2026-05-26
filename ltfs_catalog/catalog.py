from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing
import json
import os
import sqlite3
from typing import Any, Iterable, Iterator


class CatalogError(RuntimeError):
    pass


@dataclass(frozen=True)
class Drive:
    name: str
    mount_path: str
    kind: str


@dataclass(frozen=True)
class ScanSummary:
    tape_label: str
    scan_id: int
    mount_path: str
    drive_name: str | None
    file_count: int
    total_bytes: int
    status: str
    error: str | None = None


@dataclass(frozen=True)
class SearchHit:
    tape_label: str
    drive_name: str | None
    mount_path: str
    scan_started_at: str
    scan_finished_at: str | None
    full_path: str
    file_name: str
    directory: str
    extension: str
    size_bytes: int
    entry_type: str
    scan_id: int
    tape_id: int


class LTFSCatalogDB:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fts_enabled = False
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys = ON')
        conn.execute('PRAGMA journal_mode = WAL')
        conn.execute('PRAGMA synchronous = NORMAL')
        conn.execute('PRAGMA busy_timeout = 5000')
        return conn

    def _ensure_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(
                '''
                CREATE TABLE IF NOT EXISTS tapes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    label TEXT NOT NULL UNIQUE,
                    barcode TEXT,
                    serial TEXT,
                    notes TEXT,
                    first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    active INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS drives (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    mount_path TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL DEFAULT 'ltfs',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS scans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tape_id INTEGER NOT NULL,
                    drive_id INTEGER,
                    mount_path TEXT NOT NULL,
                    source_label TEXT NOT NULL,
                    source_serial TEXT,
                    ltfs_volume TEXT,
                    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    finished_at TEXT,
                    status TEXT NOT NULL,
                    file_count INTEGER NOT NULL DEFAULT 0,
                    total_bytes INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    FOREIGN KEY(tape_id) REFERENCES tapes(id) ON DELETE RESTRICT,
                    FOREIGN KEY(drive_id) REFERENCES drives(id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scan_id INTEGER NOT NULL,
                    tape_id INTEGER NOT NULL,
                    full_path TEXT NOT NULL,
                    directory TEXT NOT NULL DEFAULT '',
                    file_name TEXT NOT NULL,
                    stem TEXT NOT NULL DEFAULT '',
                    extension TEXT NOT NULL DEFAULT '',
                    entry_type TEXT NOT NULL DEFAULT 'file',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    mtime_epoch INTEGER,
                    mode INTEGER,
                    link_target TEXT,
                    checksum TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(scan_id) REFERENCES scans(id) ON DELETE CASCADE,
                    FOREIGN KEY(tape_id) REFERENCES tapes(id) ON DELETE RESTRICT,
                    UNIQUE(scan_id, full_path)
                );

                CREATE INDEX IF NOT EXISTS idx_scans_tape_id ON scans(tape_id);
                CREATE INDEX IF NOT EXISTS idx_scans_status ON scans(status);
                CREATE INDEX IF NOT EXISTS idx_scans_finished_at ON scans(finished_at);
                CREATE INDEX IF NOT EXISTS idx_files_tape_id ON files(tape_id);
                CREATE INDEX IF NOT EXISTS idx_files_scan_id ON files(scan_id);
                CREATE INDEX IF NOT EXISTS idx_files_full_path ON files(full_path);
                CREATE INDEX IF NOT EXISTS idx_files_file_name ON files(file_name);
                CREATE INDEX IF NOT EXISTS idx_files_directory ON files(directory);
                CREATE INDEX IF NOT EXISTS idx_files_extension ON files(extension);
                CREATE INDEX IF NOT EXISTS idx_files_checksum ON files(checksum);
                '''
            )
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(full_path, file_name, directory, extension, content='')"
                )
                self._fts_enabled = True
            except sqlite3.OperationalError:
                self._fts_enabled = False
            conn.commit()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec='seconds')

    @staticmethod
    def _resolve_path(path: str | Path) -> str:
        return str(Path(path))

    def _upsert_drive(self, conn: sqlite3.Connection, name: str, mount_path: str | Path, kind: str = 'ltfs') -> int:
        mount = self._resolve_path(mount_path)
        conn.execute(
            '''
            INSERT INTO drives (name, mount_path, kind, updated_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(name) DO UPDATE SET
                mount_path = excluded.mount_path,
                kind = excluded.kind,
                updated_at = CURRENT_TIMESTAMP
            ''',
            (name, mount, kind),
        )
        row = conn.execute('SELECT id FROM drives WHERE name = ?', (name,)).fetchone()
        assert row is not None
        return int(row['id'])

    def register_drive(self, name: str, mount_path: str | Path, *, kind: str = 'ltfs') -> int:
        with closing(self._connect()) as conn:
            drive_id = self._upsert_drive(conn, name, mount_path, kind)
            conn.commit()
            return drive_id

    def _upsert_tape(
        self,
        conn: sqlite3.Connection,
        label: str,
        *,
        barcode: str | None = None,
        serial: str | None = None,
        notes: str | None = None,
    ) -> int:
        now = self._now()
        conn.execute(
            '''
            INSERT INTO tapes (label, barcode, serial, notes, first_seen_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(label) DO UPDATE SET
                barcode = COALESCE(excluded.barcode, tapes.barcode),
                serial = COALESCE(excluded.serial, tapes.serial),
                notes = COALESCE(excluded.notes, tapes.notes),
                last_seen_at = excluded.last_seen_at,
                active = 1
            ''',
            (label, barcode, serial, notes, now, now),
        )
        row = conn.execute('SELECT id FROM tapes WHERE label = ?', (label,)).fetchone()
        assert row is not None
        return int(row['id'])

    def register_tape(self, label: str, *, barcode: str | None = None, serial: str | None = None, notes: str | None = None) -> int:
        with closing(self._connect()) as conn:
            tape_id = self._upsert_tape(conn, label, barcode=barcode, serial=serial, notes=notes)
            conn.commit()
            return tape_id

    def _drive_by_mount(self, conn: sqlite3.Connection, mount_path: str | Path) -> sqlite3.Row | None:
        return conn.execute('SELECT * FROM drives WHERE mount_path = ?', (self._resolve_path(mount_path),)).fetchone()

    def _file_rows(self, root: Path) -> Iterator[dict[str, Any]]:
        root = root.resolve()
        stack: list[Path] = [root]
        while stack:
            current = stack.pop()
            try:
                entries = sorted(current.iterdir(), key=lambda item: item.name.lower())
            except FileNotFoundError as exc:
                raise CatalogError(f'La ruta montada desapareció mientras se escaneaba: {current}') from exc
            for entry in entries:
                try:
                    rel = entry.relative_to(root).as_posix()
                except ValueError:
                    continue
                try:
                    stat_result = entry.lstat()
                except FileNotFoundError:
                    continue
                if entry.is_dir():
                    stack.append(entry)
                    continue
                file_name = entry.name
                directory = Path(rel).parent.as_posix()
                if directory == '.':
                    directory = ''
                is_symlink = entry.is_symlink()
                yield {
                    'full_path': rel,
                    'directory': directory,
                    'file_name': file_name,
                    'stem': Path(file_name).stem,
                    'extension': Path(file_name).suffix.lower(),
                    'entry_type': 'symlink' if is_symlink else 'file',
                    'size_bytes': 0 if is_symlink else int(stat_result.st_size),
                    'mtime_epoch': int(stat_result.st_mtime),
                    'mode': int(stat_result.st_mode),
                    'link_target': os.readlink(entry) if is_symlink else None,
                    'checksum': None,
                }

    def _insert_file_rows(
        self,
        conn: sqlite3.Connection,
        scan_id: int,
        tape_id: int,
        rows: list[dict[str, Any]],
    ) -> None:
        for row in rows:
            cursor = conn.execute(
                '''
                INSERT INTO files (
                    scan_id, tape_id, full_path, directory, file_name, stem, extension,
                    entry_type, size_bytes, mtime_epoch, mode, link_target, checksum
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (
                    scan_id,
                    tape_id,
                    row['full_path'],
                    row['directory'],
                    row['file_name'],
                    row['stem'],
                    row['extension'],
                    row['entry_type'],
                    row['size_bytes'],
                    row['mtime_epoch'],
                    row['mode'],
                    row['link_target'],
                    row['checksum'],
                ),
            )
            if self._fts_enabled:
                conn.execute(
                    'INSERT INTO files_fts(rowid, full_path, file_name, directory, extension) VALUES (?, ?, ?, ?, ?)',
                    (cursor.lastrowid, row['full_path'], row['file_name'], row['directory'], row['extension']),
                )

    def import_tape(
        self,
        *,
        tape_label: str,
        mount_path: str | Path,
        drive_name: str | None = None,
        barcode: str | None = None,
        serial: str | None = None,
        notes: str | None = None,
        ltfs_volume: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ScanSummary:
        root = Path(mount_path)
        if not root.exists():
            raise CatalogError(f'La ruta montada no existe: {root}')
        if not root.is_dir():
            raise CatalogError(f'La ruta de montaje no es un directorio: {root}')

        metadata_json = json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True)

        with closing(self._connect()) as conn:
            conn.execute('BEGIN IMMEDIATE')
            tape_id = self._upsert_tape(conn, tape_label, barcode=barcode, serial=serial, notes=notes)
            drive_id = None
            if drive_name is not None:
                drive_id = self._upsert_drive(conn, drive_name, root)
            else:
                drive_row = self._drive_by_mount(conn, root)
                if drive_row is not None:
                    drive_id = int(drive_row['id'])

            scan_started_at = self._now()
            cursor = conn.execute(
                '''
                INSERT INTO scans (
                    tape_id, drive_id, mount_path, source_label, source_serial, ltfs_volume,
                    started_at, status, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (
                    tape_id,
                    drive_id,
                    self._resolve_path(root),
                    tape_label,
                    serial,
                    ltfs_volume,
                    scan_started_at,
                    'running',
                    metadata_json,
                ),
            )
            scan_id = int(cursor.lastrowid)

            file_count = 0
            total_bytes = 0
            batch: list[dict[str, Any]] = []
            for row in self._file_rows(root):
                batch.append(row)
                file_count += 1
                total_bytes += int(row['size_bytes'])
                if len(batch) >= 1000:
                    self._insert_file_rows(conn, scan_id, tape_id, batch)
                    batch.clear()
            if batch:
                self._insert_file_rows(conn, scan_id, tape_id, batch)

            finished_at = self._now()
            conn.execute(
                '''
                UPDATE scans
                SET status = ?, file_count = ?, total_bytes = ?, finished_at = ?, error = NULL
                WHERE id = ?
                ''',
                ('success', file_count, total_bytes, finished_at, scan_id),
            )
            conn.execute('UPDATE tapes SET last_seen_at = ? WHERE id = ?', (finished_at, tape_id))
            conn.commit()

        return ScanSummary(
            tape_label=tape_label,
            scan_id=scan_id,
            mount_path=self._resolve_path(root),
            drive_name=drive_name,
            file_count=file_count,
            total_bytes=total_bytes,
            status='success',
        )

    def search(self, query: str, *, limit: int = 50, latest_only: bool = True) -> list[SearchHit]:
        query = query.strip()
        if not query:
            return []

        with closing(self._connect()) as conn:
            base_sql = '''
                SELECT
                    tapes.label AS tape_label,
                    drives.name AS drive_name,
                    scans.mount_path AS mount_path,
                    scans.started_at AS scan_started_at,
                    scans.finished_at AS scan_finished_at,
                    files.full_path AS full_path,
                    files.file_name AS file_name,
                    files.directory AS directory,
                    files.extension AS extension,
                    files.size_bytes AS size_bytes,
                    files.entry_type AS entry_type,
                    files.scan_id AS scan_id,
                    files.tape_id AS tape_id
                FROM files
                JOIN scans ON scans.id = files.scan_id
                JOIN tapes ON tapes.id = files.tape_id
                LEFT JOIN drives ON drives.id = scans.drive_id
            '''
            params: tuple[Any, ...]
            if latest_only:
                base_sql = '''
                    WITH latest_scans AS (
                        SELECT tape_id, MAX(id) AS scan_id
                        FROM scans
                        WHERE status = 'success'
                        GROUP BY tape_id
                    )
                    SELECT
                        tapes.label AS tape_label,
                        drives.name AS drive_name,
                        scans.mount_path AS mount_path,
                        scans.started_at AS scan_started_at,
                        scans.finished_at AS scan_finished_at,
                        files.full_path AS full_path,
                        files.file_name AS file_name,
                        files.directory AS directory,
                        files.extension AS extension,
                        files.size_bytes AS size_bytes,
                        files.entry_type AS entry_type,
                        files.scan_id AS scan_id,
                        files.tape_id AS tape_id
                    FROM files
                    JOIN latest_scans ON latest_scans.scan_id = files.scan_id
                    JOIN scans ON scans.id = files.scan_id
                    JOIN tapes ON tapes.id = files.tape_id
                    LEFT JOIN drives ON drives.id = scans.drive_id
                '''

            if self._fts_enabled and self._fts_queryable(query):
                sql = base_sql + '''
                    JOIN files_fts ON files_fts.rowid = files.id
                    WHERE files_fts MATCH ?
                    ORDER BY scans.started_at DESC, files.full_path ASC
                    LIMIT ?
                '''
                params = (self._to_fts_query(query), limit)
            else:
                sql = base_sql + '''
                    WHERE (
                        lower(files.full_path) LIKE ? OR
                        lower(files.file_name) LIKE ? OR
                        lower(files.directory) LIKE ? OR
                        lower(tapes.label) LIKE ?
                    )
                    ORDER BY scans.started_at DESC, files.full_path ASC
                    LIMIT ?
                '''
                needle = f'%{query.lower()}%'
                params = (needle, needle, needle, needle, limit)

            rows = conn.execute(sql, params).fetchall()

        return [self._row_to_hit(row) for row in rows]

    def list_tapes(self, *, limit: int = 200) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                '''
                WITH latest_scans AS (
                    SELECT tape_id, MAX(id) AS scan_id
                    FROM scans
                    WHERE status = 'success'
                    GROUP BY tape_id
                )
                SELECT
                    tapes.label,
                    tapes.barcode,
                    tapes.serial,
                    tapes.notes,
                    tapes.first_seen_at,
                    tapes.last_seen_at,
                    tapes.active,
                    scans.mount_path,
                    scans.file_count,
                    scans.total_bytes,
                    scans.started_at AS scan_started_at,
                    scans.finished_at AS scan_finished_at,
                    scans.status AS scan_status
                FROM tapes
                LEFT JOIN latest_scans ON latest_scans.tape_id = tapes.id
                LEFT JOIN scans ON scans.id = latest_scans.scan_id
                ORDER BY tapes.last_seen_at DESC, tapes.label ASC
                LIMIT ?
                ''',
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def tape_files_count(self, tape_label: str) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute(
                'SELECT COUNT(*) AS count FROM files JOIN tapes ON tapes.id = files.tape_id WHERE tapes.label = ?',
                (tape_label,),
            ).fetchone()
        return int(row['count']) if row is not None else 0

    @staticmethod
    def _row_to_hit(row: sqlite3.Row) -> SearchHit:
        return SearchHit(
            tape_label=str(row['tape_label']),
            drive_name=row['drive_name'],
            mount_path=str(row['mount_path']),
            scan_started_at=str(row['scan_started_at']),
            scan_finished_at=str(row['scan_finished_at']) if row['scan_finished_at'] is not None else None,
            full_path=str(row['full_path']),
            file_name=str(row['file_name']),
            directory=str(row['directory']),
            extension=str(row['extension']),
            size_bytes=int(row['size_bytes']),
            entry_type=str(row['entry_type']),
            scan_id=int(row['scan_id']),
            tape_id=int(row['tape_id']),
        )

    @staticmethod
    def _fts_queryable(query: str) -> bool:
        return not any(ch in query for ch in ('/', '\\', ':'))

    @staticmethod
    def _to_fts_query(query: str) -> str:
        tokens = [token for token in query.replace('.', ' ').replace('-', ' ').split() if token]
        if not tokens:
            return query
        return ' '.join(f'{token}*' for token in tokens)


def format_bytes(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f'{num_bytes} B'
    value = float(num_bytes)
    for unit in ('KiB', 'MiB', 'GiB', 'TiB', 'PiB'):
        value /= 1024.0
        if value < 1024.0:
            return f'{value:.2f} {unit}'
    return f'{value:.2f} EiB'
