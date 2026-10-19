"""
bsnd_tools.py

Lectura y parcheo de los .bsnd ("bsnf") de The Evil Within 1 (PC) para audios de
DURACION y/o SAMPLE RATE distintos al original.

Hay dos layouts (verificados contra los 9523 .bsnd del 0.zip: 7229 de 91 bytes
y 2294 de voice_talk):

  v1  (91 bytes, musica / ambiente / SFX)
      0   "bsnf"
      4   version (BE) = 1
      8   00, 9: ff ff ff ff
      13  data_size                 (BE)   <- tamaño del .msadpcm
      17  8 bytes de id             (no se tocan)
      25  00 00 00 00
      29  sample_count - 1          (BE)
      33  campo extra               (BE)   (se conserva; se pone 0 si queda fuera de rango)
      37  data_size                 (BE)   <- repetido
      41  WAVEFORMATEX (50 bytes, little-endian)

  v5 / v6  (voice_talk: dialogos)   largo = 9 + 82 * N     (N = 5 o 6 secciones)
      0   "bsnf", 4 version (BE), 8 = 01
      9   N registros de 12 bytes:  (indice, data_size, offset_de_la_seccion)   (BE)
      ..  N secciones de 70 bytes, en 'offset':
            +0  id (4)   +4  00 00 00 00
            +8  sample_count - 1 (BE)   +12 campo extra (BE)
            +16 data_size (BE)          +20 WAVEFORMATEX (50 bytes, LE)
      Cada seccion es una variante (idioma) del mismo dialogo. El .msadpcm de la
      carpeta english corresponde a la seccion de indice 1 (coincide con el
      data_size del manifest en el 99% de los casos y es la unica que coincide
      cuando los tamaños difieren), asi que por defecto solo se parchea esa.
"""

import struct

ENGLISH_SECTION = 1
SECTION_LEN = 70
REC_LEN = 12


def _u32(d, o):
    return struct.unpack_from(">I", d, o)[0]


def msadpcm_total_samples(data_size, block_align, samples_per_block, channels):
    """Samples por canal que contiene un stream MS-ADPCM crudo de data_size bytes."""
    full, rem = divmod(data_size, block_align)
    total = full * samples_per_block
    if rem > 7 * channels:  # ultimo bloque parcial
        total += ((rem - 7 * channels) * 2) // channels + 2
    return total


def _read_fmt(d, off):
    ch, sr, avg, ba, bits, cb, spb = struct.unpack_from("<HIIHHHH", d, off + 2)
    return {"channels": ch, "sample_rate": sr, "byte_rate": avg, "block_align": ba,
            "bits": bits, "samples_per_block": spb}


def parse(data):
    """Devuelve {'layout','version','sections':[{...}]}. Cada seccion trae los offsets
    de sus campos para poder parchearlos. Lanza ValueError si no es un bsnd conocido."""
    if data[:4] != b"bsnf":
        raise ValueError("No es un .bsnd (falta la firma 'bsnf').")
    ver = _u32(data, 4)

    if len(data) == 91 and ver == 1:
        fmt_off = 41
        sec = {"index": 0, "size_offs": [13, 37], "count_off": 29, "extra_off": 33,
               "fmt_off": fmt_off, "data_size": _u32(data, 13),
               "sample_count": _u32(data, 29) + 1, "extra": _u32(data, 33)}
        sec.update(_read_fmt(data, fmt_off))
        return {"layout": "v1", "version": ver, "sections": [sec]}

    if ver in (5, 6) and len(data) > 9 and (len(data) - 9) % (REC_LEN + SECTION_LEN) == 0:
        n = (len(data) - 9) // (REC_LEN + SECTION_LEN)
        sections = []
        for k in range(n):
            rec = 9 + REC_LEN * k
            off = _u32(data, rec + 8)
            if off != 9 + REC_LEN * n + SECTION_LEN * k:
                raise ValueError("Tabla de secciones inesperada en el .bsnd.")
            sec = {"index": k, "size_offs": [rec + 4, off + 16], "count_off": off + 8,
                   "extra_off": off + 12, "fmt_off": off + 20,
                   "data_size": _u32(data, off + 16),
                   "sample_count": _u32(data, off + 8) + 1, "extra": _u32(data, off + 12)}
            sec.update(_read_fmt(data, off + 20))
            sections.append(sec)
        return {"layout": "table", "version": ver, "sections": sections}

    raise ValueError(f".bsnd no soportado (largo {len(data)} bytes, version {ver}).")


def read_format(path, section=None):
    """Formato (sample_rate, channels, block_align, ...) de la seccion que corresponde al
    audio: la unica en v1, la indice ENGLISH_SECTION en voice_talk."""
    with open(path, "rb") as f:
        info = parse(f.read())
    secs = info["sections"]
    if section is None:
        section = 0 if info["layout"] == "v1" else ENGLISH_SECTION
    return secs[section]


def patch_bytes(original, data_size, total_samples=None, sample_rate=None, all_sections=False, section=None):
    """Igual que patch_duration pero en memoria: recibe los bytes del .bsnd original y
    devuelve (bytes_nuevos, reporte)."""
    data = bytearray(original)
    info = parse(bytes(data))

    if info["layout"] == "v1" or all_sections:
        targets = info["sections"]
    else:
        targets = [info["sections"][ENGLISH_SECTION if section is None else section]]

    report = []
    for sec in targets:
        ts = total_samples
        if ts is None:
            ts = msadpcm_total_samples(data_size, sec["block_align"],
                                       sec["samples_per_block"], sec["channels"])
        extra = sec["extra"] if sec["extra"] < ts else 0
        for off in sec["size_offs"]:
            struct.pack_into(">I", data, off, data_size)
        struct.pack_into(">I", data, sec["count_off"], max(0, ts - 1))
        struct.pack_into(">I", data, sec["extra_off"], extra)

        new_sr = sec["sample_rate"]
        if sample_rate:
            new_sr = int(sample_rate)
            byte_rate = (new_sr * sec["block_align"]) // sec["samples_per_block"]
            struct.pack_into("<I", data, sec["fmt_off"] + 4, new_sr)
            struct.pack_into("<I", data, sec["fmt_off"] + 8, byte_rate)

        report.append({"section": sec["index"], "old_size": sec["data_size"], "new_size": data_size,
                       "old_samples": sec["sample_count"], "new_samples": ts,
                       "old_rate": sec["sample_rate"], "new_rate": new_sr, "extra": extra})
    return bytes(data), {"layout": info["layout"], "sections": report}


def patch_duration(original_path, data_size, output_path, total_samples=None,
                   sample_rate=None, all_sections=False):
    """
    Escribe en output_path una copia del .bsnd original adaptada a un .msadpcm de
    'data_size' bytes. Siempre actualiza el tamaño (todas las veces que aparece) y la
    cantidad de samples. Si se da 'sample_rate', tambien el sample rate y los bytes por
    segundo del WAVEFORMATEX (block_align, samples_per_block y canales no cambian).

    total_samples: samples reales por canal del audio nuevo (si es None se calcula a
                   partir de data_size, redondeando al ultimo bloque).
    all_sections:  en voice_talk, aplica el cambio a TODAS las secciones en vez de solo
                   a la del ingles.
    """
    with open(original_path, "rb") as f:
        original = f.read()
    out, report = patch_bytes(original, data_size, total_samples, sample_rate, all_sections)
    with open(output_path, "wb") as f:
        f.write(out)
    return report


# ---------------------------------------------------------------------------
# Construccion DESDE CERO (sin .bsnd original)
# ---------------------------------------------------------------------------

_COEFS = [(256, 0), (512, -256), (0, 0), (192, 64), (240, 0), (460, -208), (392, -232)]


def build_fmt(sample_rate, channels, block_align):
    """WAVEFORMATEX de 50 bytes (MS-ADPCM estandar, 4 bits, 7 coeficientes)."""
    spb = (block_align - 7 * channels) * 2 // channels + 2
    byte_rate = (sample_rate * block_align) // spb
    out = struct.pack("<HHIIHHHHH", 2, channels, sample_rate, byte_rate, block_align, 4, 32, spb, 7)
    for c1, c2 in _COEFS:
        out += struct.pack("<hh", c1, c2)
    return out


def build_from_scratch(layout, data_size, total_samples, sample_rate, channels, block_align,
                       asset_id=0x545C0000, extra=0, sections=6):
    """
    Crea un .bsnd nuevo sin necesitar ninguno existente.
      layout = 'v1'    -> 91 bytes (musica/ambiente/SFX)
      layout = 'table' -> voice_talk (version 6, 'sections' secciones identicas; la del
                          ingles es la 1 y las demas repiten el mismo audio)
    asset_id: id de 32 bits del asset. En el juego son correlativos por build; el motor
              parece no validarlo contra el contenido (ver README), pero no esta probado.
    """
    fmt = build_fmt(sample_rate, channels, block_align)
    cnt = max(0, total_samples - 1)
    extra = extra if extra < total_samples else 0
    if layout == "v1":
        return (b"bsnf" + struct.pack(">I", 1) + b"\x00" + b"\xff\xff\xff\xff"
                + struct.pack(">I", data_size) + struct.pack(">II", 21, asset_id)
                + struct.pack(">I", 0) + struct.pack(">II", cnt, extra)
                + struct.pack(">I", data_size) + fmt)
    if layout == "table":
        n = sections
        head = b"bsnf" + struct.pack(">I", 6) + b"\x01"
        for k in range(n):
            head += struct.pack(">III", k, data_size, 9 + REC_LEN * n + SECTION_LEN * k)
        body = b""
        for k in range(n):
            body += (struct.pack(">I", asset_id + k) + struct.pack(">I", 0)
                     + struct.pack(">II", cnt, extra) + struct.pack(">I", data_size) + fmt)
        return head + body
    raise ValueError("layout debe ser 'v1' o 'table'")
