"""
tew_core.py - las tres operaciones de la herramienta, sin interfaz:

  extract_game(...)  Extraer  : volcar audios (y WAVs) de un idioma; la carpeta interna
                                'english' se renombra al idioma elegido ('spanish', ...).
  import_mods(...)   Importar : meter tus audios en los .streamed
                                  padding=True  -> mismo tamaño, parche en el lugar (rapido)
                                  padding=False -> repack con duracion libre + .bsnd nuevos
  batch_convert      Batch    : convertir WAVs al formato del original (batch_convert.process)
"""
import os
import shutil

import batch_convert
import chapters as chapters_mod
import mod_builder
from tango_extractor import TangoExtractor


def extract_game(game_dir, out_dir, lang='en', wavs_only=False, only_chapters=None,
                 log=print, progress=None):
    cfg = mod_builder.load_languages()
    if lang not in cfg:
        raise ValueError(f"Idioma '{lang}' desconocido (languages.json).")
    folder, section = cfg[lang]['folder'], cfg[lang].get('section')
    found, _ = mod_builder.scan_game(game_dir)
    order = sorted(found, key=chapters_mod.sort_key)
    if only_chapters:
        order = [c for c in order if c in only_chapters]
    jobs = []
    for chap in order:
        info = found[chap]
        files = [f for f in (info['plain'], info['langs'].get(lang)) if f]
        if files:
            jobs.append((chap, files))
    if not jobs:
        raise ValueError(f"No hay .streamed del idioma '{lang}' (ni generales) en {game_dir}.")
    os.makedirs(out_dir, exist_ok=True)
    log(f"Extrayendo idioma '{lang}' -> carpeta '{folder}'. Capitulos: {len(jobs)}.")
    results = []
    for i, (chap, files) in enumerate(jobs):
        name = chapters_mod.display_name(chap)
        final = os.path.join(out_dir, name)
        log(f"[{name}] {', '.join(os.path.basename(f) for f in files)}")
        for f in files:
            tmp = os.path.join(out_dir, '_tmp_' + os.path.splitext(os.path.basename(f))[0])
            ex = TangoExtractor(log_callback=lambda m: None, lang_folder=folder, lang_section=section)
            try:
                ex.extract_streamed(f, output_dir=tmp)
            except Exception as e:
                log(f"  [ERROR] {os.path.basename(f)}: {e}")
                shutil.rmtree(tmp, ignore_errors=True)
                continue
            shutil.copytree(tmp, final, dirs_exist_ok=True)   # <cap> y <cap>_<idioma> comparten carpeta
            shutil.rmtree(tmp, ignore_errors=True)
        if wavs_only and os.path.isdir(os.path.join(final, 'WAVs')):
            for n in os.listdir(final):
                if n != 'WAVs':
                    p = os.path.join(final, n)
                    shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.remove(p)
        results.append(final)
        if progress:
            progress(i + 1, len(jobs))
    log(f"Listo. Extraido en {out_dir}")
    return results


def find_in_chapters(game_dir, mods_dir, lang='en', progress=None):
    """Busca tus audios en los bancos del juego. progress(hechos, total, etiqueta, encontrados).
    Devuelve las filas (capitulo, banco, audios que aparecen) para elegir a cual aplicar."""
    wavs = mod_builder.collect_wavs(mods_dir)
    return mod_builder.scan_locations(game_dir, wavs.keys(), lang, progress=progress)


def import_mods(game_dir, mods_dir, out_dir, lang='en', padding=False, keep_rate=True,
                log=print, progress=None, chapters=None, locations=None, keep_work=True):
    return mod_builder.build_mod(game_dir, mods_dir, out_dir, lang=lang, keep_rate=keep_rate,
                                 padding=padding, log=log, progress=progress, chapters=chapters,
                                 locations=locations, keep_work=keep_work)


def batch(wavs_dir, out_dir, keep_rate=True, log=print, progress=None, manifests_dir=None):
    return batch_convert.process(manifests_dir or os.path.join(mod_builder.HERE, 'manifest'),
                                 wavs_dir, out_dir, log_fn=log, progress_fn=progress,
                                 max_workers=None, keep_rate=keep_rate)
