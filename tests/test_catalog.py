from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ltfs_catalog import LTFSCatalogDB, format_bytes
from ltfs_catalog.cli import main as cli_main


class CatalogTests(unittest.TestCase):
    def test_import_search_and_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            db_path = base / 'db' / 'ltfs.sqlite3'
            mount = base / 'mnt' / 'ltfs1' / 'TAPE-001'
            (mount / 'Movies' / 'Alien (1979)').mkdir(parents=True, exist_ok=True)
            (mount / 'Movies' / 'Alien (1979)' / 'Alien.mkv').write_bytes(b'abc' * 1024)
            (mount / 'Docs').mkdir(parents=True, exist_ok=True)
            (mount / 'Docs' / 'readme.txt').write_text('hola', encoding='utf-8')

            db = LTFSCatalogDB(db_path)
            summary = db.import_tape(tape_label='TAPE-001', mount_path=mount, drive_name='ltfs1')

            self.assertEqual(summary.file_count, 2)
            self.assertGreater(summary.total_bytes, 0)

            results = db.search('Alien', limit=10)
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].tape_label, 'TAPE-001')
            self.assertTrue(results[0].full_path.endswith('Alien.mkv'))

            tapes = db.list_tapes(limit=10)
            self.assertEqual(len(tapes), 1)
            self.assertEqual(tapes[0]['label'], 'TAPE-001')
            self.assertEqual(tapes[0]['file_count'], 2)
            self.assertEqual(format_bytes(int(tapes[0]['total_bytes'])), format_bytes(summary.total_bytes))

    def test_cli_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            db_path = base / 'ltfs.sqlite3'
            mount = base / 'mnt' / 'ltfs2' / 'TAPE-002'
            (mount / 'Series' / 'Show').mkdir(parents=True, exist_ok=True)
            (mount / 'Series' / 'Show' / 'episode01.mkv').write_bytes(b'x' * 10)

            self.assertEqual(cli_main(['--db', str(db_path), 'import', '--label', 'TAPE-002', '--mount', str(mount), '--drive', 'ltfs2']), 0)
            self.assertEqual(cli_main(['--db', str(db_path), 'search', 'episode01']), 0)
            self.assertEqual(cli_main(['--db', str(db_path), 'tapes']), 0)


if __name__ == '__main__':
    unittest.main()
