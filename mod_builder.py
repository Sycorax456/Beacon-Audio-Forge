"""
mod_builder.py - flujo unico "Crear mod" (sin GUI, se puede usar por consola).

  carpeta del juego (base/)  +  carpeta con tus WAVs  +  idioma  ->  carpeta de salida
  con los .streamed y .tangoresource ya reconstruidos, listos para copiar al juego.

Pasos por capitulo:
  1. Lee el .bsnd de cada audio desde el .tangoresource DEL JUEGO (si no esta, usa la base
     integrada, y si tampoco, lo crea desde cero).
  2. Convierte tu WAV a MS-ADPCM con el formato del original y calcula el .bsnd nuevo
     (tamaño, samples, sample rate) parcheando la seccion del idioma elegido.
  3. Reconstruye el .streamed (<cap>.streamed o <cap>_<idioma>.streamed) con el audio nuevo.
  4. Reconstruye el .tangoresource con los .bsnd nuevos.

Uso:  python mod_builder.py <carpeta_juego> <carpeta_wavs> <carpeta_salida> [idioma] [--force-rate]
"""
import collections
import json
import os
import re
import sys

import batch_convert
import bsnd_db
import bsnd_tools
import chapters as chapters_mod
from audio_injector import AudioInjector
from tango_container import TangoContainer
from tangoresource import TangoResource

HERE = os.path.dirname(os.path.abspath(__file__))
KNOWN_LANGS = {'en', 'es', 'fr', 'de', 'it', 'ja', 'jp', 'ru', 'pl', 'pt', 'br', 'ko', 'kr', 'zh', 'cs', 'hu'}


def load_languages():
    path = os.path.join(HERE, 'languages.json')
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        data = {'en': {'nombre': 'English', 'section': 1}}
    return {k: v for k, v in data.items() if not k.startswith('_')}


def split_lang(base_name):
    """'an_emergency_call_es' -> ('an_emergency_call', 'es'); 'common' -> ('common', None)"""
    m = re.match(r'^(.*)_([a-z]{2})$', base_name)
    if m and m.group(2) in KNOWN_LANGS:
        return m.group(1), m.group(2)
    return base_name, None


def scan_game(game_dir):
    """Idiomas disponibles y capitulos encontrados en la carpeta del juego."""
    chapters = collections.defaultdict(lambda: {'langs': {}, 'plain': None, 'tango': None})
    for fn in sorted(os.listdir(game_dir)):
        stem, ext = os.path.splitext(fn)
        full = os.path.join(game_dir, fn)
        if ext.lower() == '.streamed':
            chap, lang = split_lang(stem)
            if lang:
                chapters[chap]['langs'][lang] = full
            else:
                chapters[chap]['plain'] = full
        elif ext.lower() == '.tangoresource':
            chapters[stem]['tango'] = full
    langs = sorted({l for c in chapters.values() for l in c['langs']})
    return dict(chapters), langs


def load_manifest_multi(manifests_dir):
    """clave -> lista de (spec, capitulo). Una misma voz puede estar en varios capitulos."""
    multi = collections.defaultdict(list)
    for fn in sorted(os.listdir(manifests_dir)):
        if not fn.lower().endswith('.json'):
            continue
        chap = os.path.splitext(fn)[0]
        with open(os.path.join(manifests_dir, fn), encoding='utf-8') as f:
            data = json.load(f)
        for key, spec in data.items():
            if spec.get('error') or spec.get('format_tag') != 2:
                continue
            multi[key].append((spec, chap))
    return multi


def _entry_name(spec):
    rel = spec.get('relative_path', spec['file']).replace('\\', '/')
    return 'compressed/' + os.path.splitext(rel)[0] + '.msadpcm'


def _find_record(tre, rel_path, key):
    want = '/' + key.lower() + '_msadpcm.bsnd'
    d = os.path.dirname(rel_path.replace('\\', '/').lower())
    best = None
    for rec in tre.records:
        n = rec.name.replace('\\', '/').lower()
        if n.endswith(want):
            if d and n.endswith(d + want):
                return rec
            best = best or rec
    return best


def collect_wavs(wav_dir):
    """clave (nombre sin extension) -> ruta, buscando en cualquier subcarpeta."""
    wavs = {}
    for dp, _, fns in os.walk(wav_dir):
        for fn in fns:
            if fn.lower().endswith('.wav'):
                wavs[os.path.splitext(fn)[0]] = os.path.join(dp, fn)
    return wavs


def find_tangoresource(game_dir, chapter):
    """.tangoresource del capitulo: nombre exacto; si no, uno que lo contenga."""
    exact = os.path.join(game_dir, chapter + '.tangoresource')
    if os.path.isfile(exact):
        return exact
    for fn in sorted(os.listdir(game_dir)):
        if fn.lower().endswith('.tangoresource') and chapter.lower() in fn.lower():
            return os.path.join(game_dir, fn)
    return None


def scan_locations(game_dir, keys, lang='en', progress=None):
    """
    Revisa los bancos .streamed REALES de la carpeta del juego (los generales y los del idioma
    elegido) y devuelve en cuales aparece cada audio. Un banco sin ningun audio tuyo queda fuera.

    progress(done, total, etiqueta, encontrados)  se llama tras revisar cada banco.
    Devuelve una lista de filas:
      {'chapter','display','streamed','tango','hits': {clave: [nombres de entrada,...]}}
    (solo bancos con al menos un acierto, en orden de capitulo).
    """
    chapters, _ = scan_game(game_dir)
    want = {k.lower(): k for k in keys}
    banks = []
    for chap in sorted(chapters, key=chapters_mod.sort_key):
        info = chapters[chap]
        for path in (info['plain'], info['langs'].get(lang)):
            if path:
                banks.append((chap, path))
    rows = []
    for i, (chap, path) in enumerate(banks):
        hits = collections.defaultdict(list)
        try:
            cont = TangoContainer.load(path)
            for e in cont.entries:
                if e.name and e.name.lower().endswith('.msadpcm'):
                    k = os.path.splitext(os.path.basename(e.name))[0].lower()
                    if k in want:
                        hits[want[k]].append(e.name)
        except Exception as ex:
            hits = {}
            if progress:
                progress(i + 1, len(banks), f"{os.path.basename(path)} (error: {ex})", 0)
            continue
        label = f"{chapters_mod.display_name(chap)} ({os.path.basename(path)})"
        if progress:
            progress(i + 1, len(banks), label, len(hits))
        if hits:
            rows.append({'chapter': chap, 'display': chapters_mod.display_name(chap), 'streamed': path,
                         'tango': find_tangoresource(game_dir, chap), 'hits': dict(hits)})
    return rows


def _spec_for(multi, key, chap, entry_name):
    """spec del manifest (el del capitulo si existe) con la ruta real de la entrada; si el audio no
    esta en ningun manifest, un spec sintetico (necesita su .bsnd para saber el formato)."""
    rel = os.path.splitext(entry_name.replace('compressed/', '', 1))[0]      # sound/.../clave
    cands = multi.get(key, [])
    spec = next((sp for sp, c in cands if c == chap), cands[0][0] if cands else None)
    if spec is None:
        return {'file': key + '.wav', 'relative_path': rel + '.wav', 'channels': 1, 'sample_rate': 44100,
                'block_align': 134, '_synthetic': True}
    spec = dict(spec)
    spec['relative_path'] = rel + '.wav'
    return spec


def _convert_all(tasks, workers, on_result):
    """Convierte las tareas; con varias y varios nucleos usa procesos (el codificador es CPU puro)."""
    results = []
    n = len(tasks)
    if workers is None:
        workers = max(1, min(6, (os.cpu_count() or 2) - 1))
    if workers > 1 and n >= 4:
        try:
            from concurrent.futures import ProcessPoolExecutor
            with ProcessPoolExecutor(max_workers=min(workers, n)) as ex:
                for i, res in enumerate(ex.map(batch_convert.convert_one, tasks, chunksize=1)):
                    results.append(res)
                    on_result(i, res)
            return results
        except Exception:
            results = []          # si no se pueden crear procesos, se hace en serie
    for i, t in enumerate(tasks):
        res = batch_convert.convert_one(t)
        results.append(res)
        on_result(i, res)
    return results


def build_mod(game_dir, wav_dir, out_dir, lang='en', keep_rate=True, manifests_dir=None,
              log=print, progress=None, workers=None, padding=False, chapters=None,
              locations=None, keep_work=True):
    """
    chapters:  conjunto de capitulos (nombres base, ej. {'ulterior_motives'}) a los que aplicar; None = todos
               en los que aparezca algun audio.
    locations: resultado de scan_locations (si ya lo hiciste, evita volver a revisar los bancos).
    keep_work: conserva <salida>/_work con los .msadpcm y .bsnd generados (carpeta por capitulo).
    """
    langs_cfg = load_languages()
    if lang not in langs_cfg:
        raise ValueError(f"El idioma '{lang}' no esta en languages.json (hay: {', '.join(langs_cfg)}).")
    section = langs_cfg[lang].get('section')
    if section is None:
        raise ValueError(f"El idioma '{lang}' todavia no tiene seccion de .bsnd confirmada en languages.json.")
    if padding:
        keep_rate = False   # con padding el audio debe quedar con el formato original
    manifests_dir = manifests_dir or os.path.join(HERE, 'manifest')
    multi = load_manifest_multi(manifests_dir)
    wavs = collect_wavs(wav_dir)
    summary = {'ok': [], 'errors': [], 'unmatched': [], 'files': []}
    if not wavs:
        raise ValueError(f"No hay .wav en {wav_dir}.")

    if locations is None:
        log("Buscando tus audios en los bancos del juego...")
        locations = scan_locations(game_dir, wavs.keys(), lang)
    rows = [r for r in locations if chapters is None or r['chapter'] in chapters]
    found_keys = {k for r in rows for k in r['hits']}
    summary['unmatched'] = sorted(k for k in wavs if k not in found_keys)
    for k in summary['unmatched']:
        summary['errors'].append(f"{k}: no aparece en ninguno de los capitulos elegidos.")
    total = sum(len(names) for r in rows for names in r['hits'].values())
    log(f"Idioma: {lang} (seccion {section}). Modo: " + ("CON padding (mismo tamaño, parche en el lugar)" if padding else "SIN padding (repack + .bsnd nuevos)")
        + f". Audios: {len(wavs)}; capitulos con coincidencias: {len(rows)}; reemplazos: {total}.")
    if summary['unmatched']:
        log(f"Sin banco donde ir: {len(summary['unmatched'])} (ej. {', '.join(summary['unmatched'][:5])})")

    os.makedirs(out_dir, exist_ok=True)
    work = os.path.join(out_dir, '_work')
    by_chapter = collections.defaultdict(list)
    for r in rows:
        by_chapter[r['chapter']].append(r)
    done = 0

    for chap, chap_rows in by_chapter.items():
        tre = None
        tre_path = chap_rows[0]['tango'] or find_tangoresource(game_dir, chap)
        if padding:
            pass
        elif tre_path:
            try:
                tre = TangoResource(tre_path)
                log(f"[{chap}] tangoresource: {os.path.basename(tre_path)}")
            except Exception as e:
                log(f"[{chap}] no se pudo leer {os.path.basename(tre_path)} ({e}); se usara la base integrada.")
        else:
            log(f"[{chap}] no encontre su .tangoresource en la carpeta del juego; los .bsnd saldran sueltos.")

        bsnd_new = {}
        loose = []
        # fase 1: preparar una tarea por entrada (el .bsnd de cada una sale del tangoresource)
        prepared = []
        for row in chap_rows:
            sname = os.path.basename(row['streamed'])
            for key, entry_names in row['hits'].items():
                if len(entry_names) > 1:
                    log(f"  [aviso] {key}: aparece {len(entry_names)} veces en {sname}; se reemplazan todas.")
                for entry_name in entry_names:
                    spec = _spec_for(multi, key, chap, entry_name)
                    rel = spec['relative_path']
                    override = None
                    rec = _find_record(tre, rel, key) if tre else None
                    if rec is not None:
                        try:
                            override = tre.decompress_record(rec)
                        except Exception as e:
                            log(f"  [{key}] no se pudo leer su .bsnd del tangoresource ({e})")
                    if spec.get('_synthetic') and override is None and bsnd_db.get(rel, key) is None:
                        msg = f"{key}: no esta en el manifest ni tiene .bsnd conocido; no se puede saber su formato."
                        summary['errors'].append(msg); log('  [ERROR] ' + msg); done += 1
                        continue
                    prepared.append({'row': row, 'key': key, 'entry': entry_name, 'rec': rec,
                                     'task': (wavs[key], key, spec, chap, work, 8, None, keep_rate, True,
                                              override, section, True)})
        # fase 2: convertir (en paralelo si son varios audios)
        def _on_result(i, res):
            nonlocal done
            done += 1
            if progress:
                progress(done, total)
        results = _convert_all([p['task'] for p in prepared], workers, _on_result)

        # fase 3: ensamblar por banco
        for row in chap_rows:
            spath, sname = row['streamed'], os.path.basename(row['streamed'])
            replacements, name_key = {}, {}
            for p, res in zip(prepared, results):
                if p['row'] is not row:
                    continue
                key, entry_name, rec = p['key'], p['entry'], p['rec']
                if not res['ok']:
                    summary['errors'].append(res['error']); log('  [ERROR] ' + res['error']); continue
                for w in res['warnings']:
                    log('  [aviso] ' + w)
                with open(res['out_path'], 'rb') as f:
                    replacements[entry_name] = f.read()
                name_key[entry_name] = key
                if res.get('bsnd_path') and os.path.isfile(res['bsnd_path']):
                    with open(res['bsnd_path'], 'rb') as f:
                        data = f.read()
                    if rec is not None:
                        bsnd_new[rec.name] = data
                    else:
                        loose.append((res['bsnd_path'], key))
                if key not in summary['ok']:
                    summary['ok'].append(key)

            out_streamed = os.path.join(out_dir, sname)
            if padding:
                import shutil
                shutil.copy2(spath, out_streamed)
                target = TangoContainer.load(out_streamed)
                n_ok = 0
                for n, data in replacements.items():
                    entry = target.find_entry_by_name(n)
                    try:
                        target.patch_in_place(entry, data)
                        n_ok += 1
                    except ValueError as ex:
                        over = len(data) - entry.zsize
                        msg = (f"[{chap}] {os.path.basename(n)}: no entra en el hueco original "
                               f"({over} bytes de mas); recortalo o usa el modo SIN padding.") if over > 0 else f"[{chap}] {os.path.basename(n)}: {ex}"
                        log('  [ERROR] ' + msg); summary['errors'].append(msg)
                        if name_key.get(n) in summary['ok']:
                            summary['ok'].remove(name_key[n])
                summary['files'].append(out_streamed)
                log(f"[{chap}] {sname}: {n_ok} audio(s) parcheado(s) en el lugar -> {out_streamed}")
                continue
            cont = TangoContainer.load(spath)
            cont.repack_to(out_streamed, replacements)
            summary['files'].append(out_streamed)
            log(f"[{chap}] {sname}: {len(replacements)} audio(s) reemplazado(s) -> {out_streamed}")

        if tre and bsnd_new:
            out_tre = os.path.join(out_dir, os.path.basename(tre_path))
            tre.repack(bsnd_new, out_tre)
            summary['files'].append(out_tre)
            log(f"[{chap}] {os.path.basename(tre_path)}: {len(bsnd_new)} .bsnd actualizado(s) -> {out_tre}")
        elif loose and not padding:
            import shutil
            dst = os.path.join(out_dir, '_bsnd_sueltos', chap)
            os.makedirs(dst, exist_ok=True)
            for src, key in loose:
                shutil.copy2(src, os.path.join(dst, key + '_msadpcm.bsnd'))
            log(f"[{chap}] {len(loose)} .bsnd sueltos en {dst} (cargalos a mano en el tangoresource).")
    if not keep_work:
        __import__('shutil').rmtree(work, ignore_errors=True)
    log(f"Listo: {len(summary['ok'])} audio(s) OK, {len(summary['errors'])} error(es)."
        + (f" Intermedios (.msadpcm y .bsnd) en {work}" if keep_work else ""))
    return summary


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if len(args) < 3:
        print(__doc__); sys.exit(1)
    build_mod(args[0], args[1], args[2], args[3] if len(args) > 3 else 'en',
              keep_rate='--force-rate' not in sys.argv, padding='--padding' in sys.argv)
