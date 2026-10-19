"""
batch_convert.py

Pipeline automatico de conversion:

  1. Lee todos los manifest .json de una carpeta (los que genera wav_manifest.py,
     uno por capitulo/contenedor extraido, ej: COMMON.json, an_emergency_call_en.json...)
  2. Escanea una carpeta con tus WAVs de reemplazo (Erik, Brasil, lo que sea),
     PCM 16-bit, cualquier sample rate / mono o estereo.
  3. Por cada WAV de reemplazo, busca coincidencia por NOMBRE (sin extension)
     contra todos los manifests cargados.
  4. Si hay match: toma de ahi channels/sample_rate/block_align EXACTOS de ese
     archivo especifico (ojo: en este juego varian bastante file a file, no asumas
     un valor global) y encodea con msadpcm_tango al formato correcto.
  5. Escribe la salida en una carpeta espejada por capitulo/relative_path, lista
     para reinyectar con tu pipeline de Tango.exe.
  6. Genera un reporte: matcheados, no encontrados, warnings de canal/sr
     distinto, y advierte si el resultado tiene corridas de bytes sospechosas
     (posible glitch, mismo chequeo que 'check' de msadpcm_tango).

Uso:
    python batch_convert.py --manifests ./manifests --input ./reemplazos --output ./convertidos

Estructura esperada:
    ./manifests/COMMON.json
    ./manifests/an_emergency_call_en.json
    ./manifests/...
    ./reemplazos/sb1_ip001a_002a_seba.wav
    ./reemplazos/ui_title_ambient01_01.wav
    ./reemplazos/...
"""

import argparse
import collections
import json
import os
import sys
import wave
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np

import msadpcm_tango as m
import bsnd_tools
import bsnd_db


def load_manifests(manifests_dir):
    """Devuelve dict: key(basename) -> (spec_dict, chapter_name)."""
    combined = {}
    conflicts = []

    for fn in sorted(os.listdir(manifests_dir)):
        if not fn.lower().endswith('.json'):
            continue
        chapter = os.path.splitext(fn)[0]
        path = os.path.join(manifests_dir, fn)
        with open(path, encoding='utf-8') as f:
            manifest = json.load(f)

        for key, spec in manifest.items():
            if spec.get('error'):
                continue
            if spec.get('format_tag') != 2:
                continue  # solo nos interesan entradas MS ADPCM como referencia de formato
            if key in combined:
                prev_spec, prev_chapter = combined[key]
                same = (prev_spec.get('channels') == spec.get('channels') and
                        prev_spec.get('sample_rate') == spec.get('sample_rate') and
                        prev_spec.get('block_align') == spec.get('block_align'))
                if not same:
                    conflicts.append((key, prev_chapter, chapter))
                continue  # nos quedamos con la primera ocurrencia
            combined[key] = (spec, chapter)

    return combined, conflicts


def read_pcm_wav(path):
    with wave.open(path, 'rb') as w:
        channels = w.getnchannels()
        sr = w.getframerate()
        sampwidth = w.getsampwidth()
        n = w.getnframes()
        raw = w.readframes(n)
    if sampwidth != 2:
        raise ValueError(f"no es PCM 16-bit (es {sampwidth*8}-bit)")
    pcm = np.frombuffer(raw, dtype=np.int16)
    if channels == 2:
        pcm = pcm.reshape(-1, 2)
    return pcm, sr, channels


def adapt_channels(pcm, src_channels, target_channels, warnings, key):
    if src_channels == target_channels:
        return pcm
    if src_channels == 1 and target_channels == 2:
        warnings.append(f"{key}: reemplazo es MONO pero el original es ESTEREO -> duplicado a 2 canales")
        return np.repeat(pcm.reshape(-1, 1), 2, axis=1)
    if src_channels == 2 and target_channels == 1:
        warnings.append(f"{key}: reemplazo es ESTEREO pero el original es MONO -> downmix a 1 canal")
        return pcm.mean(axis=1).astype(np.int16)
    raise ValueError(f"combinacion de canales no soportada: {src_channels} -> {target_channels}")


def adapt_sample_rate(pcm, src_sr, target_sr, warnings, key):
    if src_sr == target_sr:
        return pcm
    from scipy.signal import resample_poly
    from math import gcd
    g = gcd(target_sr, src_sr)
    pcm_f = pcm.astype(np.float64)
    axis = 0
    pcm_f = resample_poly(pcm_f, target_sr // g, src_sr // g, axis=axis)
    pcm_out = np.clip(pcm_f, -32768, 32767).astype(np.int16)
    warnings.append(f"{key}: resampleado {src_sr}Hz -> {target_sr}Hz (usar el sr exacto del original si podes evitarlo)")
    return pcm_out


def check_bytes_for_glitches(data_bytes, min_run=8):
    """Devuelve lista de corridas sospechosas de bytes NO-cero repetidos (posible glitch real).
    Vectorizado con numpy (mismo resultado que el bucle byte a byte original)."""
    n = len(data_bytes)
    if n == 0:
        return []
    arr = np.frombuffer(data_bytes, dtype=np.uint8)
    change = np.flatnonzero(arr[1:] != arr[:-1]) + 1
    starts = np.concatenate(([0], change))
    ends = np.concatenate((change, [n]))
    lengths = ends - starts
    sel = np.flatnonzero((lengths >= min_run) & (arr[starts] != 0))
    return [(int(starts[i]), int(arr[starts[i]]), int(lengths[i])) for i in sel]


def build_bsnd_index(bsnd_dir):
    """Indexa todos los *_msadpcm.bsnd de una carpeta (ej. la carpeta 'generated' o '0' del
    juego). Devuelve (por_ruta, por_nombre): por_ruta usa la ruta desde 'sound/' en minusculas."""
    by_path, by_name = {}, {}
    for dirpath, _, filenames in os.walk(bsnd_dir):
        for fn in filenames:
            if not fn.lower().endswith('_msadpcm.bsnd'):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, bsnd_dir).replace('\\', '/').lower()
            i = rel.find('sound/')
            by_path[rel[i:] if i >= 0 else rel] = full
            by_name.setdefault(fn.lower(), []).append(full)
    return by_path, by_name


def find_bsnd(index, rel_path, key):
    """bsnd original de un audio a partir del relative_path del manifest."""
    by_path, by_name = index
    rel = rel_path.replace('\\', '/').lower()
    d = os.path.dirname(rel)
    want = (d + '/' if d else '') + key.lower() + '_msadpcm.bsnd'
    if want in by_path:
        return by_path[want]
    cands = by_name.get(key.lower() + '_msadpcm.bsnd', [])
    return cands[0] if len(cands) == 1 else None


def convert_one(task):
    """task: (wav_path, key, spec, chapter, output_dir, min_glitch_run).
    Se ejecuta en un proceso worker aparte -> nada de callbacks aca, solo
    valores serializables. Devuelve un dict con el resultado."""
    wav_path, key, spec, chapter, output_dir, min_glitch_run, bsnd_path, keep_rate, use_scratch = task[:9]
    bsnd_override = task[9] if len(task) > 9 else None   # bytes del .bsnd sacados del tangoresource del juego
    section = task[10] if len(task) > 10 else None         # seccion (idioma) a parchear en voice_talk
    raw_out = bool(task[11]) if len(task) > 11 else False  # True: guarda el .msadpcm crudo (carpeta compressed/) en vez del WAV

    target_channels = spec['channels']
    target_sr = spec['sample_rate']
    target_ba = spec['block_align']
    rel_path = spec.get('relative_path', spec['file']).replace('\\', '/')

    warns_here = []

    # Fuente del .bsnd: (1) archivo de la carpeta del usuario, (2) base integrada,
    # (3) construido desde cero con el formato del manifest. El .bsnd es la fuente de verdad
    # del formato cuando existe (en voice_talk el manifest trae el sample rate de la ULTIMA
    # seccion, no el del ingles).
    bsnd_orig = None
    bsnd_origin = None
    if bsnd_override:
        bsnd_orig, bsnd_origin = bsnd_override, 'juego'
    if bsnd_orig is None and bsnd_path:
        try:
            with open(bsnd_path, 'rb') as f:
                bsnd_orig = f.read()
            bsnd_origin = 'carpeta'
        except Exception as e:
            warns_here.append(f"{key}: no se pudo leer {bsnd_path} ({e})")
    if bsnd_orig is None:
        bsnd_orig = bsnd_db.get(rel_path, key)
        if bsnd_orig is not None:
            bsnd_origin = 'integrado'
    if bsnd_orig is not None:
        try:
            bf = bsnd_tools.parse(bsnd_orig)
            sec = bf['sections'][0 if bf['layout'] == 'v1' else (bsnd_tools.ENGLISH_SECTION if section is None else section)]
            target_channels, target_sr, target_ba = sec['channels'], sec['sample_rate'], sec['block_align']
        except Exception as e:
            warns_here.append(f"{key}: .bsnd original ilegible ({e}); se construye uno nuevo")
            bsnd_orig = None
    if bsnd_orig is None and use_scratch:
        bsnd_origin = 'desde cero'

    try:
        pcm, src_sr, src_channels = read_pcm_wav(wav_path)
    except Exception as e:
        return dict(key=key, ok=False, error=f"{key}: no se pudo leer como PCM16 ({e})")

    try:
        pcm = adapt_channels(pcm, src_channels, target_channels, warns_here, key)
        if keep_rate and src_sr > target_sr:
            out_sr = src_sr  # se respeta el sample rate mas alto del audio
            warns_here.append(f"{key}: se conserva {src_sr}Hz (el original era {target_sr}Hz)")
        else:
            out_sr = target_sr
            pcm = adapt_sample_rate(pcm, src_sr, target_sr, warns_here, key)
        n_frames = int(pcm.shape[0])
        data_bytes = m.encode_ms_adpcm_multich(pcm, block_align=target_ba, channels=target_channels)
    except Exception as e:
        return dict(key=key, ok=False, error=f"{key}: fallo al encodear ({e})")

    glitch = None
    glitches = check_bytes_for_glitches(data_bytes, min_glitch_run)
    if glitches:
        max_run = max(g[2] for g in glitches)
        glitch = (key, len(glitches), max_run)

    if raw_out:
        out_path = os.path.join(output_dir, chapter, 'compressed', os.path.dirname(rel_path), key + '.msadpcm')
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, 'wb') as f:
            f.write(data_bytes)
    else:
        out_path = os.path.join(output_dir, chapter, rel_path)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        m.write_wav_msadpcm(out_path, data_bytes, out_sr, block_align=target_ba, channels=target_channels)

    bsnd_out = None
    if bsnd_origin:
        try:
            rel_dir = os.path.dirname(rel_path)
            bsnd_out = os.path.join(output_dir, chapter, 'generated', rel_dir, key + '_msadpcm.bsnd')
            os.makedirs(os.path.dirname(bsnd_out), exist_ok=True)
            if bsnd_orig is not None:
                new_bytes, _ = bsnd_tools.patch_bytes(
                    bsnd_orig, len(data_bytes), total_samples=n_frames,
                    sample_rate=out_sr if out_sr != target_sr else None, section=section)
            else:
                layout = 'table' if '/voice_talk/' in ('/' + rel_path.lower()) else 'v1'
                new_bytes = bsnd_tools.build_from_scratch(
                    layout, len(data_bytes), n_frames, out_sr, target_channels, target_ba,
                    asset_id=bsnd_db.neighbor_asset_id(rel_path))
                warns_here.append(f"{key}: no habia .bsnd original -> se creo uno desde cero")
            with open(bsnd_out, 'wb') as f:
                f.write(new_bytes)
        except Exception as e:
            warns_here.append(f"{key}: no se pudo generar el .bsnd ({e})")
            bsnd_out = None

    return dict(key=key, ok=True, chapter=chapter, warnings=warns_here, glitch=glitch, bsnd=bsnd_origin if bsnd_out else None, bsnd_path=bsnd_out, out_path=out_path)


def process(manifests_dir, input_dir, output_dir, min_glitch_run=8, log_fn=print, progress_fn=None,
            max_workers=None, bsnd_dir=None, keep_rate=True, make_bsnd=True):
    """log_fn: callback(str) para reportar progreso linea a linea (default: print).
    progress_fn: callback(done, total) opcional, llamado por cada WAV procesado.
    max_workers: cantidad de procesos en paralelo (default: todos los nucleos disponibles).
    Poner max_workers=1 corre todo secuencial en el proceso actual (util para debug)."""
    combined, conflicts = load_manifests(manifests_dir)
    log_fn(f"Manifests cargados: {len(combined)} entradas unicas.")
    bsnd_index = None
    bsnd_ok = collections.Counter()
    if bsnd_dir:
        bsnd_index = build_bsnd_index(bsnd_dir)
        log_fn(f".bsnd de tu carpeta indexados: {len(bsnd_index[0])}.")
    if make_bsnd:
        log_fn(f".bsnd integrados disponibles: {bsnd_db.count()} (se generan .bsnd con la duracion nueva).")
    log_fn("Sample rate: " + ("se conserva el del audio si es MAYOR al original." if keep_rate
                              else "se reconvierte siempre al sample rate original."))
    if conflicts:
        log_fn(f"AVISO: {len(conflicts)} claves con specs distintas entre capitulos (se uso la primera encontrada):")
        for key, c1, c2 in conflicts[:10]:
            log_fn(f"   {key}: definido distinto en {c1} y {c2}")

    matched, unmatched, errors = [], [], []
    warnings_all = []
    glitch_flags = []

    wav_files = []
    for dirpath, _, filenames in os.walk(input_dir):
        for fn in filenames:
            if fn.lower().endswith('.wav'):
                wav_files.append(os.path.join(dirpath, fn))

    log_fn(f"WAVs de reemplazo encontrados: {len(wav_files)}")

    tasks = []
    for wav_path in wav_files:
        key = os.path.splitext(os.path.basename(wav_path))[0]
        if key not in combined:
            unmatched.append(key)
            continue
        spec, chapter = combined[key]
        bsnd_path = None
        if bsnd_index:
            bsnd_path = find_bsnd(bsnd_index, spec.get('relative_path', spec['file']), key)
        tasks.append((wav_path, key, spec, chapter, output_dir, min_glitch_run, bsnd_path, keep_rate, make_bsnd))

    total = len(tasks)
    if total == 0:
        log_fn("Nada para convertir (0 coincidencias).")
    else:
        workers = max_workers or os.cpu_count() or 1
        workers = max(1, min(workers, total))
        log_fn(f"Convirtiendo {total} archivo(s) con {workers} proceso(s) en paralelo...")

        done = 0
        if workers == 1:
            # secuencial, sin overhead de multiprocessing (util si max_workers=1 explicito)
            results_iter = (convert_one(t) for t in tasks)
        else:
            executor = ProcessPoolExecutor(max_workers=workers)
            futures = [executor.submit(convert_one, t) for t in tasks]
            results_iter = (f.result() for f in as_completed(futures))

        try:
            for res in results_iter:
                done += 1
                if progress_fn:
                    progress_fn(done, total)
                if not res["ok"]:
                    errors.append(res["error"])
                    log_fn(f"[ERROR] {res['error']}")
                    continue
                matched.append(res["key"])
                if res.get("bsnd"):
                    bsnd_ok[res["bsnd"]] += 1
                warnings_all.extend(res["warnings"])
                if res["glitch"]:
                    glitch_flags.append(res["glitch"])
                log_fn(f"[OK] {res['key']}  ({res['chapter']})")
        finally:
            if workers != 1:
                executor.shutdown(wait=True)

    log_fn("")
    log_fn(f"OK: {len(matched)} convertidos correctamente.")
    if make_bsnd:
        log_fn(".bsnd generados: " + (", ".join(f"{v} ({k})" for k, v in bsnd_ok.items()) or "0") + ".")
    if unmatched:
        log_fn(f"Sin coincidencia en ningun manifest ({len(unmatched)}):")
        for k in unmatched:
            log_fn(f"   - {k}")
    if errors:
        log_fn(f"Errores ({len(errors)}):")
        for e in errors:
            log_fn(f"   - {e}")
    if warnings_all:
        log_fn(f"Avisos de conversion ({len(warnings_all)}):")
        for w in warnings_all:
            log_fn(f"   - {w}")
    if glitch_flags:
        severe = [g for g in glitch_flags if g[2] >= 20]
        mild = [g for g in glitch_flags if g[2] < 20]
        if severe:
            log_fn(f"POSIBLES GLITCHES SERIOS (corrida larga de bytes repetidos, revisar el WAV fuente):")
            for key, n, max_run in severe:
                log_fn(f"   - {key}: corrida mas larga = {max_run} bytes ({n} corrida(s) totales)")
        if mild:
            log_fn(f"Corridas cortas detectadas (probablemente normales, tonos sostenidos) en {len(mild)} archivo(s):")
            for key, n, max_run in mild:
                log_fn(f"   - {key}: corrida mas larga = {max_run} bytes")

    return dict(matched=matched, unmatched=unmatched, errors=errors,
                warnings=warnings_all, glitches=glitch_flags)


def main():
    ap = argparse.ArgumentParser(description="Batch-convierte WAVs de reemplazo usando manifests por capitulo")
    ap.add_argument('--manifests', required=True, help="Carpeta con los .json generados por wav_manifest.py")
    ap.add_argument('--input', required=True, help="Carpeta con tus WAVs de reemplazo (PCM 16-bit)")
    ap.add_argument('--output', required=True, help="Carpeta donde se escriben los WAVs ya convertidos")
    ap.add_argument('--min-glitch-run', type=int, default=8, help="Bytes minimos para registrar una corrida (default 8; se separan como 'severas' las >=20)")
    ap.add_argument('--workers', type=int, default=None, help="Procesos en paralelo (default: todos los nucleos de la CPU). Usa 1 para modo secuencial/debug.")
    args = ap.parse_args()

    process(args.manifests, args.input, args.output, args.min_glitch_run, max_workers=args.workers)


if __name__ == '__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    main()
