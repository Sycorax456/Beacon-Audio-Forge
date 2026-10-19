"""
bsnd_db.py - base de .bsnd integrada (bsnd_db.bin) para no depender de .bsnd externos.

Contiene los 9609 .bsnd conocidos (los del 0.zip + los de la carpeta sound del capitulo
"An Emergency Call"; si un mismo archivo esta en ambos, gana el de Emergency Call).
Clave: ruta desde 'sound/' en minusculas, ej. 'sound/bgm/system/ui_title_ambient01_01_msadpcm.bsnd'.

Para compilar a .exe con PyInstaller agrega el archivo:  --add-data "bsnd_db.bin;."
"""
import json
import os
import struct
import sys
import zlib

_DB = None


def _db_path():
    here = os.path.dirname(os.path.abspath(__file__))
    for base in (getattr(sys, '_MEIPASS', None), here, os.getcwd()):
        if base:
            p = os.path.join(base, 'bsnd_db.bin')
            if os.path.isfile(p):
                return p
    return None


def load():
    global _DB
    if _DB is None:
        p = _db_path()
        if not p:
            _DB = {}
        else:
            with open(p, 'rb') as f:
                raw = json.loads(zlib.decompress(f.read()))
            _DB = {k: bytes.fromhex(v) for k, v in raw.items()}
    return _DB


def count():
    return len(load())


def _norm(rel_path, key):
    rel = rel_path.replace('\\', '/').lower()
    d = os.path.dirname(rel)
    return (d + '/' if d else '') + key.lower() + '_msadpcm.bsnd'


def get(rel_path, key):
    """bsnd integrado para un audio (por ruta exacta; si no, por nombre unico)."""
    db = load()
    want = _norm(rel_path, key)
    if want in db:
        return db[want]
    tail = '/' + key.lower() + '_msadpcm.bsnd'
    cands = [k for k in db if k.endswith(tail)]
    return db[cands[0]] if len(cands) == 1 else None


def neighbor_asset_id(rel_path):
    """id de asset de algun bsnd de la misma carpeta (para bsnd creados desde cero)."""
    db = load()
    d = os.path.dirname(rel_path.replace('\\', '/').lower())
    for k in sorted(db):
        if os.path.dirname(k) == d:
            data = db[k]
            if len(data) == 91:
                return struct.unpack_from('>I', data, 21)[0]
            return struct.unpack_from('>I', data, 9 + 12 * ((len(data) - 9) // 82))[0]
    return 0x545C0000
