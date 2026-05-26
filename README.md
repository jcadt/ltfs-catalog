# ltfs-catalog

Catálogo local para cintas LTO montadas como LTFS.

Objetivo:
- meter una cinta en una unidad fija, por ejemplo `/mnt/ltfs1` o `/mnt/ltfs2`
- indicar la etiqueta de la cinta
- recorrer todo el árbol LTFS y guardar rutas y metadatos en SQLite
- buscar después por nombre o ruta y saber en qué cinta está el archivo

## Qué incluye ahora

- motor SQLite con WAL e índices
- lectura recursiva del árbol LTFS
- búsqueda por nombre/ruta
- comandos CLI para importar, buscar, listar cintas y registrar unidades
- interfaz TUI con estilo parecido a media-manager

## Uso rápido

```bash
python -m pip install -r requirements.txt
python -m ltfs_catalog --db db/ltfs-catalog.sqlite3 init
python -m ltfs_catalog --db db/ltfs-catalog.sqlite3 add-drive --name ltfs1 --mount /mnt/ltfs1
python -m ltfs_catalog --db db/ltfs-catalog.sqlite3 import --label TAPE-001 --mount /mnt/ltfs1/TAPE-001 --drive ltfs1
python -m ltfs_catalog --db db/ltfs-catalog.sqlite3 search avatar
python -m ltfs_catalog --db db/ltfs-catalog.sqlite3 tapes
```

## Decisiones de diseño

- La cinta se identifica por la etiqueta que introduces tú.
- `/mnt/ltfs1` y `/mnt/ltfs2` son puntos de trabajo, no identidad.
- Cada importación queda como un scan independiente.
- SQLite es suficiente para cientos de cintas y millones de archivos si se indexa bien.
- FTS5 se usa cuando está disponible; si no, la búsqueda cae a `LIKE`.

## Siguientes pasos naturales

- leer serial/barcode desde el stack LTFS si el sistema lo expone
- añadir una interfaz más cómoda encima de la CLI
- decidir si conviene una vista de “último scan por cinta” y otra de histórico completo
