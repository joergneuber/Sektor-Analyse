#!/usr/bin/env python3
"""Read-only SQLite structural and logical fingerprint diagnostic."""
from __future__ import annotations
import argparse, hashlib, json, sqlite3, struct, sys
from pathlib import Path


def put(h, value):
    if value is None:
        h.update(b'N')
    elif isinstance(value, int):
        raw = str(value).encode(); h.update(b'I' + struct.pack('>Q', len(raw)) + raw)
    elif isinstance(value, float):
        raw = value.hex().encode(); h.update(b'F' + struct.pack('>Q', len(raw)) + raw)
    elif isinstance(value, str):
        raw = value.encode('utf-8'); h.update(b'T' + struct.pack('>Q', len(raw)) + raw)
    elif isinstance(value, bytes):
        h.update(b'B' + struct.pack('>Q', len(value)) + value)
    else:
        raise TypeError(f'Unsupported SQLite value type: {type(value)!r}')


def logical_fingerprint(conn, table):
    info = conn.execute(f'PRAGMA table_info({json.dumps(table)})').fetchall()
    cols = [r[1] for r in info]
    if not cols:
        return {'rows': 0, 'sha256': hashlib.sha256(b'').hexdigest(), 'order': 'none'}
    quoted = ','.join('"' + c.replace('"', '""') + '"' for c in cols)
    pk = [r[1] for r in sorted((r for r in info if r[5]), key=lambda r: r[5])]
    order_cols = pk or cols
    order = ','.join('"' + c.replace('"', '""') + '"' for c in order_cols)
    table_sql = '"' + table.replace('"', '""') + '"'
    h = hashlib.sha256(); count = 0
    if pk:
        cur = conn.execute(f'SELECT {quoted} FROM {table_sql} ORDER BY {order}')
        order_mode = 'primary_key'
    else:
        try:
            cur = conn.execute(f'SELECT {quoted} FROM {table_sql} ORDER BY rowid')
            order_mode = 'rowid'
        except sqlite3.OperationalError:
            cur = conn.execute(f'SELECT {quoted} FROM {table_sql} ORDER BY {order}')
            order_mode = 'all_columns_fallback'
    for row in cur:
        h.update(b'R')
        for value in row: put(h, value)
        count += 1
    return {'rows': count, 'sha256': h.hexdigest(), 'order': order_mode}


def file_sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def inspect(path: Path):
    uri = f'file:{path.resolve()}?mode=ro&immutable=1'
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.execute('PRAGMA query_only=ON')
        integrity = [r[0] for r in conn.execute('PRAGMA integrity_check')]
        fk = [list(r) for r in conn.execute('PRAGMA foreign_key_check')]
        pragmas = {}
        for key in ('page_size','page_count','freelist_count','journal_mode','user_version','application_id','schema_version','auto_vacuum','encoding'):
            pragmas[key] = conn.execute(f'PRAGMA {key}').fetchone()[0]
        objects = [dict(type=r[0], name=r[1], tbl_name=r[2], sql=r[3]) for r in conn.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name")]
        tables = {}
        for obj in objects:
            if obj['type'] == 'table' and not obj['name'].startswith('sqlite_'):
                tables[obj['name']] = logical_fingerprint(conn, obj['name'])
        return {'path': path.name, 'file_size': path.stat().st_size,
                'file_sha256': file_sha256(path),
                'sqlite_version': sqlite3.sqlite_version, 'integrity_check': integrity,
                'foreign_key_violations': fk, 'pragmas': pragmas,
                'schema_objects': objects, 'tables': tables}
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('database', type=Path)
    ap.add_argument('--output', type=Path, required=True)
    args = ap.parse_args()
    result = inspect(args.database)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({'database': args.database.name, 'integrity_check': result['integrity_check'],
                      'tables': len(result['tables']), 'file_sha256': result['file_sha256']}, ensure_ascii=False))
    if result['integrity_check'] != ['ok'] or result['foreign_key_violations']:
        raise SystemExit(2)

if __name__ == '__main__':
    main()
