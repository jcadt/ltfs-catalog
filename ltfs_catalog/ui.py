from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from .catalog import LTFSCatalogDB, format_bytes


def run(db_path: str | Path = 'db/ltfs-catalog.sqlite3') -> None:
    try:
        from textual.app import App, ComposeResult
        from textual.containers import Horizontal, Vertical
        from textual.widgets import Button, DataTable, Footer, Header, Input, Static
    except ImportError as exc:  # pragma: no cover - runtime dependency guard
        raise RuntimeError(
            'Textual no está instalado. Instálalo con `python3 -m pip install -r requirements.txt` y vuelve a ejecutar.'
        ) from exc

    db = LTFSCatalogDB(db_path)

    class LTFSCatalogApp(App):
        TITLE = 'LTFS-CATALOG'
        CSS = '''
        Screen {
            layout: vertical;
        }

        #status_bar {
            height: 3;
            max-height: 3;
            padding: 0 1;
            margin: 0 0 1 0;
            border: round $primary;
            background: $surface;
        }

        #controls {
            height: auto;
            margin: 0 0 1 0;
        }

        .controls Button {
            margin-right: 1;
        }

        #main {
            height: 1fr;
        }

        #tapes_panel {
            width: 1fr;
        }

        #results_panel {
            width: 2fr;
        }

        .panel {
            border: round $secondary;
            padding: 1;
        }

        DataTable {
            height: 1fr;
            border: round $primary;
        }

        Input {
            width: 1fr;
        }
        '''

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            yield Static('', id='status_bar')
            with Horizontal(id='controls', classes='controls'):
                yield Input(placeholder='Buscar archivo o ruta…', id='search_input')
                yield Button('Buscar', id='search_button', variant='primary')
                yield Button('Refrescar', id='refresh_button')
                yield Button('Importar cinta', id='import_button', variant='success')
            with Horizontal(id='main'):
                with Vertical(id='tapes_panel', classes='panel'):
                    yield Static('Cintas', classes='hint')
                    yield DataTable(id='tapes_table')
                with Vertical(id='results_panel', classes='panel'):
                    yield Static('Resultados', classes='hint')
                    yield DataTable(id='results_table')
            yield Footer()

        def on_mount(self) -> None:
            tapes = self.query_one('#tapes_table', DataTable)
            tapes.add_columns('Etiqueta', 'Montaje', 'Estado', 'Archivos', 'Tamaño', 'Último scan')
            results = self.query_one('#results_table', DataTable)
            results.add_columns('Cinta', 'Ruta', 'Tamaño', 'Scan')
            self._set_status('Listo. Carga una cinta o busca archivos.')
            self.refresh_tables()

        def _set_status(self, text: str) -> None:
            self.query_one('#status_bar', Static).update(text)

        def refresh_tables(self) -> None:
            self._refresh_tapes()
            self._refresh_results([])

        def _refresh_tapes(self) -> None:
            table = self.query_one('#tapes_table', DataTable)
            table.clear()
            for row in db.list_tapes(limit=250):
                table.add_row(
                    row['label'],
                    row['mount_path'] or '—',
                    row['scan_status'] or '—',
                    str(row['file_count'] or 0),
                    format_bytes(int(row['total_bytes'] or 0)),
                    row['scan_finished_at'] or row['last_seen_at'],
                )

        def _refresh_results(self, results: list[Any]) -> None:
            table = self.query_one('#results_table', DataTable)
            table.clear()
            for hit in results:
                table.add_row(
                    hit.tape_label,
                    hit.full_path,
                    format_bytes(hit.size_bytes),
                    hit.scan_started_at,
                )
            if not results:
                table.add_row('—', 'Sin resultados', '—', '—')

        def _search(self) -> None:
            query = self.query_one('#search_input', Input).value.strip()
            if not query:
                self._set_status('Escribe algo para buscar.')
                self._refresh_results([])
                return
            results = db.search(query, limit=200, latest_only=True)
            self._refresh_results(results)
            self._set_status(f'{len(results)} resultado(s) para {query!r}.')

        def _import_dialog(self) -> None:
            self._set_status('Importación por CLI: usa el comando import en la terminal para ahora.')

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == 'search_button':
                self._search()
            elif event.button.id == 'refresh_button':
                self._refresh_tapes()
                self._set_status('Tablas refrescadas.')
            elif event.button.id == 'import_button':
                self._import_dialog()

        def on_input_submitted(self, event: Input.Submitted) -> None:
            if event.input.id == 'search_input':
                self._search()

    LTFSCatalogApp().run()
