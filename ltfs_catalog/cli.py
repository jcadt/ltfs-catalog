from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from .catalog import CatalogError, LTFSCatalogDB, format_bytes
from .ui import run as run_gui


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='Catálogo local para cintas LTFS')
    parser.add_argument('--db', default='db/ltfs-catalog.sqlite3', help='Ruta a la base de datos SQLite')
    sub = parser.add_subparsers(dest='command')

    sub.add_parser('gui', help='Abrir la interfaz TUI')
    sub.add_parser('init', help='Crea el esquema de la base de datos')

    add_drive = sub.add_parser('add-drive', help='Registra o actualiza una unidad LTFS')
    add_drive.add_argument('--name', required=True, help='Nombre estable, por ejemplo ltfs1')
    add_drive.add_argument('--mount', required=True, help='Punto de montaje, por ejemplo /mnt/ltfs1')
    add_drive.add_argument('--kind', default='ltfs', help='Tipo de unidad, por defecto ltfs')

    import_cmd = sub.add_parser('import', help='Escanea una cinta montada y la guarda en la base de datos')
    import_cmd.add_argument('--label', required=True, help='Etiqueta de la cinta')
    import_cmd.add_argument('--mount', required=True, help='Ruta montada del LTFS')
    import_cmd.add_argument('--drive', default=None, help='Nombre de la unidad, por ejemplo ltfs1')
    import_cmd.add_argument('--barcode', default=None, help='Barcode externo, si lo conoces')
    import_cmd.add_argument('--serial', default=None, help='Serial o ID auxiliar, si existe')
    import_cmd.add_argument('--notes', default=None, help='Notas libres sobre la cinta')
    import_cmd.add_argument('--volume', default=None, help='Nombre/volumen LTFS, si quieres guardarlo')

    search = sub.add_parser('search', help='Busca por nombre o ruta')
    search.add_argument('query', help='Texto a buscar')
    search.add_argument('--limit', type=int, default=50, help='Máximo de resultados')
    search.add_argument('--all-scans', action='store_true', help='Buscar en todos los scans, no solo el último por cinta')

    tapes = sub.add_parser('tapes', help='Lista cintas catalogadas')
    tapes.add_argument('--limit', type=int, default=200, help='Máximo de cintas a listar')

    return parser


def cmd_init(db: LTFSCatalogDB) -> int:
    print(f'Base de datos lista: {db.path}')
    return 0


def cmd_add_drive(db: LTFSCatalogDB, args: argparse.Namespace) -> int:
    drive_id = db.register_drive(args.name, args.mount, kind=args.kind)
    print(f'{args.name} -> {args.mount} (id={drive_id})')
    return 0


def cmd_import(db: LTFSCatalogDB, args: argparse.Namespace) -> int:
    summary = db.import_tape(
        tape_label=args.label,
        mount_path=args.mount,
        drive_name=args.drive,
        barcode=args.barcode,
        serial=args.serial,
        notes=args.notes,
        ltfs_volume=args.volume,
    )
    print(f'Cinta: {summary.tape_label}')
    print(f'Unidad: {summary.drive_name or "(desconocida)"}')
    print(f'Montaje: {summary.mount_path}')
    print(f'Scan: {summary.scan_id}')
    print(f'Archivos: {summary.file_count}')
    print(f'Tamaño: {format_bytes(summary.total_bytes)}')
    print(f'Estado: {summary.status}')
    return 0


def cmd_search(db: LTFSCatalogDB, args: argparse.Namespace) -> int:
    results = db.search(args.query, limit=args.limit, latest_only=not args.all_scans)
    if not results:
        print('Sin resultados')
        return 0
    for hit in results:
        drive = hit.drive_name or '—'
        print(f'{hit.tape_label} | {drive} | {hit.full_path} | {format_bytes(hit.size_bytes)} | {hit.scan_started_at}')
    return 0


def cmd_tapes(db: LTFSCatalogDB, args: argparse.Namespace) -> int:
    rows = db.list_tapes(limit=args.limit)
    if not rows:
        print('No hay cintas catalogadas')
        return 0
    for row in rows:
        mount = row['mount_path'] or '—'
        status = row['scan_status'] or '—'
        size = format_bytes(int(row['total_bytes'] or 0)) if row['total_bytes'] is not None else '0 B'
        print(f"{row['label']} | {mount} | {status} | {size} | {row['last_seen_at']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db = LTFSCatalogDB(args.db)

    try:
        if args.command == 'gui' or args.command is None:
            run_gui(args.db)
            return 0
        if args.command == 'init':
            return cmd_init(db)
        if args.command == 'add-drive':
            return cmd_add_drive(db, args)
        if args.command == 'import':
            return cmd_import(db, args)
        if args.command == 'search':
            return cmd_search(db, args)
        if args.command == 'tapes':
            return cmd_tapes(db, args)
        parser.error(f'Comando desconocido: {args.command}')
    except (CatalogError, OSError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
