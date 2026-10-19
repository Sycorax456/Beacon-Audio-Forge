"""
The Evil Within 1 - PC Audio Manager (edicion Tkinter, 100% independiente)
===========================================================================
Reemplaza a webview_app.py (pywebview) y a frontend.html: ya NO depende del
WebView2 Runtime de Windows ni de ningun navegador embebido. La interfaz es
Tkinter puro, que viene incluido con Python (y con el .exe que arma
PyInstaller), asi que el ejecutable final corre en cualquier Windows sin
instalar nada extra.

Requiere en la misma carpeta (igual que antes):
    - tango_extractor.py, audio_injector.py, tango_container.py, auto_encoder.py  (tuyos)
    - tangoresource.py, msadpcm_tango.py, batch_convert.py
    - assets/logo_mobius.png (opcional, se muestra en el header si esta)

pip install sounddevice soundfile numpy scipy
(Tkinter viene con Python; en Linux a veces hay que instalar el paquete
 "python3-tk" del sistema, en Windows ya viene siempre incluido.)
"""
import os
import sys
import glob
import shutil
import threading
import multiprocessing
import json
import time
import queue
import ctypes

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

# --- Tus modulos existentes (misma logica de negocio que antes) ---
from tango_extractor import TangoExtractor
from audio_injector import AudioInjector
from tango_container import TangoContainer
from tangoresource import TangoResource
from auto_encoder import auto_encode, find_ffmpeg
import batch_convert

try:
    import soundfile as sf
    import sounddevice as sd
    import numpy as np
    AUDIO_PLAYBACK_AVAILABLE = True
except Exception:
    AUDIO_PLAYBACK_AVAILABLE = False


# Orden y nombres de capitulo conocidos, para la extraccion en masa. La clave es
# el nombre base del archivo (sin sufijo _en ni extension). Los .streamed que se
# encuentren en la carpeta del juego pero NO esten en esta lista igual se extraen,
# solo que van al final (ordenados alfabeticamente) usando su propio nombre de
# archivo como etiqueta, ya que no tenemos como identificarlos de antemano.
from chapters import CHAPTER_ORDER
CHAPTER_ORDER_INDEX = {name: i for i, (name, _label) in enumerate(CHAPTER_ORDER)}
CHAPTER_DISPLAY = dict(CHAPTER_ORDER)

# Paleta (mismo tema rojo/oscuro que el frontend.html original)
BG = "#111014"
BG2 = "#18171c"
BG3 = "#201f26"
FG = "#e8e6ea"
FG_DIM = "#cbc8d1"
ACCENT = "#e0303f"
ACCENT_HOVER = "#ff4d5e"
OK_COLOR = "#3fd17d"
WARN_COLOR = "#e0a030"
ERR_COLOR = "#ff4d5e"


def app_dir():
    """Carpeta base: al lado del .exe si esta empaquetado, o del script si no."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


# Fuente custom usada en el titulo del header (misma que el frontend.html
# original via @font-face). El nombre de familia real embebido en el .ttf es
# "The Evil Within" (verificado con la tabla 'name' del archivo).
FONT_FAMILY = "The Evil Within"
FONT_FILE = os.path.join("assets", "fonts", "The_Evil_Within.ttf")

# Cursor custom usado en toda la app original (CSS .app{ cursor:url(...) 2 2, auto })
CURSOR_FILE = os.path.join("assets", "cursor_arrow.cur")

_FR_PRIVATE = 0x10  # AddFontResourceEx flag: la fuente solo la ve este proceso


def load_custom_font():
    """Carga el .ttf como fuente 'privada' del proceso via GDI (solo Windows),
    asi Tkinter puede referenciarla por nombre de familia sin necesidad de
    instalarla en el sistema del usuario. En otros SO (o si el archivo no
    esta) se ignora en silencio y se usa la fuente por defecto."""
    if sys.platform != "win32":
        return False
    ttf_path = os.path.join(app_dir(), FONT_FILE)
    if not os.path.isfile(ttf_path):
        return False
    try:
        added = ctypes.windll.gdi32.AddFontResourceExW(ttf_path, _FR_PRIVATE, 0)
        return added > 0
    except Exception:
        return False


def unload_custom_font():
    if sys.platform != "win32":
        return
    ttf_path = os.path.join(app_dir(), FONT_FILE)
    try:
        ctypes.windll.gdi32.RemoveFontResourceExW(ttf_path, _FR_PRIVATE, 0)
    except Exception:
        pass


class WavPlayer:
    """Wrapper fino sobre sounddevice/soundfile (misma logica que antes)."""

    def __init__(self):
        self.data = None
        self.samplerate = None

    def load(self, path):
        self.data, self.samplerate = sf.read(path, dtype="float32", always_2d=True)

    def play(self):
        if self.data is not None:
            sd.play(self.data, self.samplerate)

    def play_from(self, fraction):
        if self.data is not None:
            start = int(max(0, min(1, fraction)) * len(self.data))
            sd.play(self.data[start:], self.samplerate)

    def stop(self):
        sd.stop()


class SearchableList(ttk.Frame):
    """Cuadro de busqueda + Listbox con scrollbar, tal como los '.list-box'
    del frontend.html original. set_items() recibe strings a mostrar; si se
    pasan tuplas (display, value) el valor real (ej. nombre interno completo)
    se guarda aparte para no depender del texto visible al buscarlo."""

    def __init__(self, master, height=10, on_select=None, on_double_click=None, **kw):
        super().__init__(master, **kw)
        self._all_items = []          # lista de (display, value)
        self._on_select = on_select
        self._on_double_click = on_double_click

        self.search_var = tk.StringVar()
        search_entry = tk.Entry(self, textvariable=self.search_var, bg=BG3, fg=FG,
                                 insertbackground=FG, relief="flat", highlightthickness=1,
                                 highlightbackground="#33313a", highlightcolor=ACCENT)
        search_entry.insert(0, "")
        search_entry.pack(fill="x", pady=(0, 4))
        self.search_var.trace_add("write", lambda *_: self._refresh())

        list_frame = tk.Frame(self, bg=BG3)
        list_frame.pack(fill="both", expand=True)
        scroll = tk.Scrollbar(list_frame)
        scroll.pack(side="right", fill="y")
        self.listbox = tk.Listbox(
            list_frame, height=height, bg=BG3, fg=FG, relief="flat",
            selectbackground=ACCENT, selectforeground="#ffffff",
            highlightthickness=1, highlightbackground="#2a2830",
            yscrollcommand=scroll.set, activestyle="none", exportselection=False,
        )
        self.listbox.pack(side="left", fill="both", expand=True)
        scroll.config(command=self.listbox.yview)
        if on_select:
            self.listbox.bind("<<ListboxSelect>>", lambda e: on_select(self.get_selected()))
        if on_double_click:
            self.listbox.bind("<Double-Button-1>", lambda e: on_double_click(self.get_selected()))

    def set_items(self, items):
        """items: lista de strings, o lista de (display, value)."""
        norm = []
        for it in items:
            if isinstance(it, tuple):
                norm.append(it)
            else:
                norm.append((it, it))
        self._all_items = norm
        self._refresh()

    def _refresh(self):
        query = self.search_var.get().strip().lower()
        self.listbox.delete(0, "end")
        self._visible = []
        for display, value in self._all_items:
            if query and query not in display.lower():
                continue
            self.listbox.insert("end", display)
            self._visible.append((display, value))

    def get_selected(self):
        sel = self.listbox.curselection()
        if not sel:
            return None
        return self._visible[sel[0]][1]

    def count(self):
        return len(self._all_items)


class App(tk.Tk):
    """Ventana principal. Contiene toda la logica de negocio (portada 1:1
    desde la clase Api del webview_app.py anterior) mas la construccion de
    la interfaz Tkinter."""

    def __init__(self):
        super().__init__()
        self.title("The Evil Within 1 - PC Audio Manager")
        self.geometry("1400x880")
        self.minsize(1000, 640)
        self.configure(bg=BG)

        self._custom_font_loaded = load_custom_font()
        self._title_font_family = FONT_FAMILY if self._custom_font_loaded else "Segoe UI"

        self.player = WavPlayer()

        self._wav_files = {}                 # nombre visible -> path completo
        self._selected_wav_path = None
        self._selected_wav_name = None

        self._mappings = {"patch": {}}       # tab -> {entry_name: replacement_path}
        self._patch_entries_cache = []

        self._tre = None
        self._tre_pending = {}

        self._batch_combined = None

        self.prefs_path = os.path.join(app_dir(), "settings.json")
        self.prefs = {"wavs_only": False, "bulk_extract": False}
        if os.path.isfile(self.prefs_path):
            try:
                with open(self.prefs_path, "r", encoding="utf-8") as f:
                    self.prefs.update(json.load(f))
            except Exception:
                pass

        # --- infraestructura de log/progreso thread-safe ---
        self._log_lock = threading.Lock()
        self._pending_logs = {}      # key -> [[msg, tag], ...]
        self._pending_progress = {}  # key -> pct
        self._log_widgets = {}       # key -> tk.Text
        self._progress_widgets = {}  # key -> ttk.Progressbar

        # peaks de la onda actualmente mostrada (para redibujar en resize/seek)
        self._peaks_l = []
        self._peaks_r = []
        self._current_duration_sec = 0.0
        self._playing = False
        self._play_start_time = 0.0
        self._play_start_frac = 0.0
        self._playhead_frac = 0.0

        self._build_style()
        self._build_ui()
        self._after_flush()
        self._check_ffmpeg_async()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------- estilo ttk ----------------

    def _build_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=BG2, foreground=FG_DIM,
                         padding=(16, 8), font=("Segoe UI", 10))
        style.map("TNotebook.Tab",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", "#ffffff")])
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=BG2)
        style.configure("TLabel", background=BG, foreground=FG, font=("Segoe UI", 9))
        style.configure("Section.TLabel", background=BG, foreground=FG,
                         font=("Segoe UI", 10, "bold"))
        style.configure("Dim.TLabel", background=BG, foreground=FG_DIM, font=("Segoe UI", 8))
        style.configure("Info.TLabel", background=BG3, foreground=FG, font=("Segoe UI", 9))
        style.configure("TProgressbar", troughcolor=BG3, background=ACCENT,
                         bordercolor=BG3, lightcolor=ACCENT, darkcolor=ACCENT)
        style.configure("TCheckbutton", background=BG, foreground=FG_DIM, font=("Segoe UI", 9))
        style.map("TCheckbutton", background=[("active", BG)])

    # ---------------- helpers UI: log / progreso / status (thread-safe) ----------------

    def _ui(self, fn):
        """Ejecuta fn en el hilo principal de Tkinter."""
        self.after(0, fn)

    def _log(self, key, msg, tag="plain"):
        with self._log_lock:
            self._pending_logs.setdefault(key, []).append([str(msg), tag])

    def _progress(self, key, pct):
        with self._log_lock:
            self._pending_progress[key] = pct

    def _clear_log(self, key):
        widget = self._log_widgets.get(key)
        if widget:
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            widget.configure(state="disabled")

    def _after_flush(self):
        """Corre cada ~90ms: aplica todo lo acumulado en una sola tanda por
        widget, igual que el _flush_loop() de la version pywebview (evita que
        extraer contenedores de 1000+ entradas se sienta lento)."""
        with self._log_lock:
            logs = self._pending_logs
            progress = self._pending_progress
            self._pending_logs = {}
            self._pending_progress = {}
        for key, items in logs.items():
            widget = self._log_widgets.get(key)
            if not widget or not items:
                continue
            widget.configure(state="normal")
            for msg, tag in items:
                widget.insert("end", msg + "\n", tag)
            widget.see("end")
            widget.configure(state="disabled")
        for key, pct in progress.items():
            bar = self._progress_widgets.get(key)
            if bar is not None:
                bar["value"] = pct
        self.after(90, self._after_flush)

    def _set_status(self, text, ok=True):
        self.status_text.set(text)
        self.status_dot.configure(fg=OK_COLOR if ok else ERR_COLOR)

    def _on_close(self):
        try:
            if AUDIO_PLAYBACK_AVAILABLE:
                self.player.stop()
        except Exception:
            pass
        if self._custom_font_loaded:
            unload_custom_font()
        self.destroy()

    def _apply_custom_cursor(self):
        """Aplica el cursor personalizado (.cur) a toda la ventana, igual que
        el 'cursor:url(...) 2 2, auto' del CSS original. Tk en Windows soporta
        archivos .cur/.ico via la sintaxis '@ruta'; en otros SO no hay
        equivalente directo asi que se deja el cursor por defecto del sistema."""
        if sys.platform != "win32":
            return
        cur_path = os.path.join(app_dir(), CURSOR_FILE)
        if not os.path.isfile(cur_path):
            return
        try:
            # Tk interpreta el valor de 'cursor' como una lista separada por
            # espacios (fuente, mascara, color, color); si la carpeta de la
            # app tiene un espacio en el camino (usuario de Windows, OneDrive,
            # "Program Files", etc.) el nombre de archivo queda cortado ahi y
            # el cursor se ignora en silencio. Se pasa con '/' (Tk los traduce
            # bien en Windows) y se escapan los espacios como pide la sintaxis
            # de listas de Tcl.
            tk_safe_path = cur_path.replace("\\", "/").replace(" ", "\\ ")
            self.config(cursor="@" + tk_safe_path)
        except Exception as ex:
            self._log("ex-log", f"No se pudo aplicar el cursor personalizado: {ex}", "warn")

    # ---------------- settings ----------------

    def set_setting(self, key, value):
        self.prefs[key] = value
        try:
            with open(self.prefs_path, "w", encoding="utf-8") as f:
                json.dump(self.prefs, f)
        except Exception:
            pass

    # ---------------- dialogos de archivo/carpeta ----------------

    FILE_FILTERS = {
        "streamed": [("Streamed files", "*.streamed"), ("Todos", "*.*")],
        "tangoresource": [("TangoResource files", "*.tangoresource"), ("Todos", "*.*")],
        "container": [("Streamed", "*.streamed"), ("TangoResource", "*.tangoresource"), ("Todos", "*.*")],
        "replacement": [("WAV", "*.wav"), ("BSND", "*.bsnd"), ("Todos", "*.*")],
    }

    def pick_file(self, kind):
        filetypes = self.FILE_FILTERS.get(kind, [("Todos", "*.*")])
        path = filedialog.askopenfilename(filetypes=filetypes, parent=self)
        return path or None

    def pick_folder(self):
        path = filedialog.askdirectory(parent=self)
        return path or None

    def tre_pick_save(self):
        path = filedialog.asksaveasfilename(
            filetypes=[("TangoResource", "*.tangoresource")],
            defaultextension=".tangoresource", parent=self,
        )
        return path or None

    def check_ffmpeg(self):
        try:
            return bool(find_ffmpeg())
        except Exception:
            return False

    def _check_ffmpeg_async(self):
        def worker():
            ok = self.check_ffmpeg()
            self._ui(lambda: self.ffmpeg_status_var.set("OK" if ok else "no encontrado"))
            self._ui(lambda: self.ffmpeg_status_label.configure(fg=OK_COLOR if ok else ERR_COLOR))
        threading.Thread(target=worker, daemon=True).start()

    # ---------------- TAB 1: Extract & Preview ----------------

    def on_select_streamed(self, path):
        """Recorta el sufijo _en para encontrar el .tangoresource hermano,
        y sugiere una carpeta de salida (misma logica que la version pywebview)."""
        if not path:
            return {}
        base_name = os.path.splitext(os.path.basename(path))[0]
        base_no_suffix = base_name[:-3] if base_name.lower().endswith(('_en','_es','_fr','_de','_it','_ja','_jp','_ru','_pl','_pt','_br','_ko','_kr','_zh','_cs','_hu')) else base_name
        directory = os.path.dirname(path)
        candidate = os.path.join(directory, base_no_suffix + ".tangoresource")

        result = {}
        if os.path.exists(candidate):
            result["tangoresource"] = candidate
            self._log("ex-log", "Se encontro el .tangoresource correspondiente.", "ok")
        result["output_suggestion"] = os.path.join(directory, base_name + "_Extracted")
        return result

    def on_select_tangoresource(self, path):
        """Busca primero <base>_en.streamed y despues <base>.streamed."""
        if not path:
            return {}
        directory = os.path.dirname(path)
        base_name = os.path.splitext(os.path.basename(path))[0]

        result = {}
        for candidate in [os.path.join(directory, f"{base_name}{sfx}.streamed")
                          for sfx in ("_en", "_es", "_fr", "_de", "_it", "_ja", "_jp", "_ru", "_pl", "_pt", "_br")] + \
                         [os.path.join(directory, f"{base_name}.streamed")]:
            if os.path.exists(candidate):
                result["streamed"] = candidate
                self._log("ex-log", "Se encontro el .streamed correspondiente.", "ok")
                break
        result["output_suggestion"] = os.path.join(directory, "Extracted")
        return result

    def _select_streamed_ui(self):
        path = self.pick_file("streamed")
        if not path:
            return
        self.ex_streamed_var.set(path)
        result = self.on_select_streamed(path)
        if result.get("tangoresource"):
            self.ex_tango_var.set(result["tangoresource"])
        if result.get("output_suggestion") and self.ex_output_var.get() == "(sin seleccionar)":
            self.ex_output_var.set(result["output_suggestion"])

    def _select_tango_ui(self):
        path = self.pick_file("tangoresource")
        if not path:
            return
        self.ex_tango_var.set(path)
        result = self.on_select_tangoresource(path)
        if result.get("streamed"):
            self.ex_streamed_var.set(result["streamed"])
        if result.get("output_suggestion") and self.ex_output_var.get() == "(sin seleccionar)":
            self.ex_output_var.set(result["output_suggestion"])

    def _select_output_ui(self):
        path = self.pick_folder()
        if path:
            self.ex_output_var.set(path)

    def _select_bulk_folder_ui(self):
        path = self.pick_folder()
        if path:
            self.ex_bulk_folder_var.set(path)

    def _select_bulk_output_ui(self):
        path = self.pick_folder()
        if path:
            self.ex_bulk_output_var.set(path)

    def _extract_convert_ui(self):
        self._clear_log("ex-log")
        self._set_status("Extrayendo...", True)
        self.extract_convert(self.ex_streamed_var.get(), self.ex_tango_var.get(), self.ex_output_var.get())

    def extract_convert(self, streamed, tango, output):
        has_streamed = streamed and streamed != "(sin seleccionar)"
        has_tango = tango and tango != "(sin seleccionar)"
        if not has_streamed and not has_tango:
            self._log("ex-log", "Selecciona al menos un archivo (.streamed o .tangoresource).", "err")
            return

        def log_fn(m):
            self._log("ex-log", m, "plain")

        self._ex_progress_max = 1

        def max_progress_fn(v):
            self._ex_progress_max = max(1, v)

        def progress_fn(v):
            pct = int(v / self._ex_progress_max * 100)
            self._progress("ex-progress", pct)

        def worker():
            try:
                extractor = TangoExtractor(
                    log_callback=log_fn,
                    progress_callback=progress_fn,
                    max_progress_callback=max_progress_fn,
                )
                if has_streamed:
                    real_output_dir = extractor.extract_streamed(streamed)
                elif has_tango:
                    real_output_dir = output if output != "(sin seleccionar)" else os.path.join(
                        os.path.dirname(tango), os.path.splitext(os.path.basename(tango))[0] + "_extracted"
                    )
                    extractor.extract(tango, real_output_dir)

                if self.prefs.get("wavs_only"):
                    real_output_dir = self._keep_only_wavs(real_output_dir, "ex-log")

                self._log("ex-log", "Extraccion completada con exito.", "ok")
                self._progress("ex-progress", 100)
                self._ui(lambda: self.ex_output_var.set(real_output_dir))
                self._ui(lambda: self._set_status("Ready", True))
                self._refresh_wav_list_internal(real_output_dir)
            except Exception as ex:
                self._log("ex-log", f"FALLO: {ex}", "err")
                self._ui(lambda: self._set_status("Error", False))

        threading.Thread(target=worker, daemon=True).start()

    def _keep_only_wavs(self, extracted_dir, log_key):
        """Se queda solo con la subcarpeta WAVs/ y borra el resto del volcado
        crudo, para minimizar el tamaño final en disco."""
        wavs_src = os.path.join(extracted_dir, "WAVs")
        if not os.path.isdir(wavs_src):
            self._log(log_key, "AVISO: no se encontro carpeta WAVs para conservar (se deja todo tal cual).", "warn")
            return extracted_dir
        removed = 0
        for name in os.listdir(extracted_dir):
            full = os.path.join(extracted_dir, name)
            if full == wavs_src:
                continue
            try:
                if os.path.isdir(full):
                    shutil.rmtree(full, ignore_errors=True)
                else:
                    os.remove(full)
                removed += 1
            except Exception:
                pass
        self._log(log_key, f"Solo WAVs: se borraron {removed} elemento(s) de la extraccion cruda.", "ok")
        return extracted_dir

    def _bulk_extract_ui(self):
        folder = self.ex_bulk_folder_var.get()
        output = self.ex_bulk_output_var.get()
        if not folder or folder == "(sin seleccionar)":
            messagebox.showwarning("Falta info", "Selecciona la carpeta del juego primero.")
            return
        if not output or output == "(sin seleccionar)":
            messagebox.showwarning("Falta info", "Selecciona la carpeta de salida primero.")
            return
        self._clear_log("ex-log")
        self._progress("ex-progress", 0)
        self._set_status("Extrayendo...", True)
        self.bulk_extract(folder, output)

    def bulk_extract(self, game_folder, output_root):
        if not game_folder or not os.path.isdir(game_folder):
            self._log("ex-log", "Selecciona una carpeta de juego valida.", "err")
            return
        if not output_root or output_root == "(sin seleccionar)":
            self._log("ex-log", "Selecciona una carpeta de salida primero.", "err")
            return

        def worker():
            streamed_files = []
            for dirpath, _, filenames in os.walk(game_folder):
                for fn in filenames:
                    if fn.lower().endswith(".streamed"):
                        streamed_files.append(os.path.join(dirpath, fn))

            if not streamed_files:
                self._log("ex-log", f"No se encontraron archivos .streamed en {game_folder}", "err")
                return

            def base_of(path):
                base = os.path.splitext(os.path.basename(path))[0]
                return base[:-3] if base.lower().endswith(('_en','_es','_fr','_de','_it','_ja','_jp','_ru','_pl','_pt','_br','_ko','_kr','_zh','_cs','_hu')) else base

            def sort_key(path):
                base = base_of(path)
                return (CHAPTER_ORDER_INDEX.get(base, 10_000), base)

            streamed_files.sort(key=sort_key)
            total = len(streamed_files)
            self._log("ex-log", f"Encontrados {total} archivo(s) .streamed. Extrayendo en orden de capitulo...", "ok")

            ok_count = 0
            for i, streamed_path in enumerate(streamed_files, start=1):
                base = base_of(streamed_path)
                display_name = CHAPTER_DISPLAY.get(base, base)
                self._log("ex-log", f"[{i}/{total}] {display_name} ...")

                def log_fn(m, dn=display_name):
                    self._log("ex-log", f"  [{dn}] {m}")

                def noop(v):
                    pass

                try:
                    extractor = TangoExtractor(
                        log_callback=log_fn,
                        progress_callback=noop,
                        max_progress_callback=noop,
                    )
                    real_dir = extractor.extract_streamed(streamed_path)

                    # idioma distinto de ingles -> carpeta propia (las rutas internas siguen diciendo
                    # "english", asi que mezclarlos pisaria los archivos del ingles)
                    _stem = os.path.splitext(os.path.basename(streamed_path))[0].lower()
                    _lang = _stem[-2:] if _stem[-3:-2] == "_" and _stem[-2:] in (
                        "es", "fr", "de", "it", "ja", "jp", "ru", "pl", "pt", "br", "ko", "kr", "zh", "cs", "hu") else None
                    folder_name = f"{display_name} [{_lang}]" if _lang else display_name
                    final_dir = os.path.join(output_root, "Extracted", folder_name)
                    if self.prefs.get("wavs_only"):
                        real_dir = self._keep_only_wavs(real_dir, "ex-log")

                    if os.path.normcase(os.path.abspath(real_dir)) != os.path.normcase(os.path.abspath(final_dir)):
                        os.makedirs(os.path.dirname(final_dir), exist_ok=True)
                        # Cada capitulo tiene DOS .streamed (<base>.streamed = ambiente/SFX y
                        # <base>_en.streamed = dialogos) que comparten carpeta final. Antes el
                        # segundo borraba al primero; ahora se FUSIONAN en la misma carpeta.
                        if os.path.isdir(final_dir):
                            self._log("ex-log", f"  [{folder_name}] la carpeta ya existe (otro .streamed del mismo capitulo/idioma) -> se fusiona.", "warn")
                            shutil.copytree(real_dir, final_dir, dirs_exist_ok=True)
                            shutil.rmtree(real_dir, ignore_errors=True)
                        else:
                            shutil.move(real_dir, final_dir)

                    self._log("ex-log", f"  [{display_name}] listo -> {final_dir}", "ok")
                    ok_count += 1
                except Exception as ex:
                    self._log("ex-log", f"  [{display_name}] FALLO: {ex}", "err")

                self._progress("ex-progress", int(i / total * 100))

            self._log("ex-log", f"Extraccion en masa completada: {ok_count} de {total} capitulo(s) OK.", "ok")
            self._ui(lambda: self._set_status("Ready", True))

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- TAB 1: WAV player / waveform ----------------

    def _refresh_wav_list_internal(self, output):
        wavs_folder = os.path.join(output, "WAVs")
        found = []
        if os.path.isdir(wavs_folder):
            for dirpath, _, filenames in os.walk(wavs_folder):
                for fn in filenames:
                    if fn.lower().endswith(".wav"):
                        found.append(os.path.join(dirpath, fn))
        found.sort()
        self._wav_files = {os.path.basename(p): p for p in found}
        names = list(self._wav_files.keys())
        self._ui(lambda: self.ex_wav_list.set_items(names))

    def _refresh_wav_list_ui(self):
        output = self.ex_output_var.get()
        if not output or output == "(sin seleccionar)":
            messagebox.showinfo("Sin salida", "Selecciona/completa primero una carpeta de salida (Output).")
            return
        self._refresh_wav_list_internal(output)

    def get_wav_preview(self, name):
        path = self._wav_files.get(name)
        if not path or not os.path.isfile(path):
            return None
        self._selected_wav_path = path
        try:
            data, sr = sf.read(path, dtype="float32", always_2d=True)
            duration_s = len(data) / sr
            mm, ss = divmod(duration_s, 60)
            duration_str = f"{int(mm):02d}:{ss:05.2f}"

            def peaks(channel_data, buckets=300):
                n = len(channel_data)
                if n == 0:
                    return [0.0] * buckets
                step = max(1, n // buckets)
                out = []
                for i in range(0, n, step):
                    chunk = channel_data[i:i + step]
                    out.append(float(max(abs(chunk.min()), abs(chunk.max()))))
                return out[:buckets]

            peaks_l = peaks(data[:, 0])
            peaks_r = peaks(data[:, 1]) if data.shape[1] > 1 else peaks_l

            try:
                self.player.load(path)
            except Exception:
                pass

            return {
                "file": name,
                "channels": data.shape[1],
                "sample_rate": sr,
                "duration": duration_str,
                "duration_sec": duration_s,
                "peaks_l": peaks_l,
                "peaks_r": peaks_r,
            }
        except Exception as ex:
            self._log("ex-log", f"No se pudo leer '{name}' para preview: {ex}", "err")
            return None

    def _on_wav_selected(self, name):
        if not name:
            return
        self._selected_wav_name = name
        self._stop_playhead_anim()
        self.ex_nowplaying_var.set(name)

        def worker():
            info = self.get_wav_preview(name)
            if not info:
                return

            def apply():
                self.ex_info_var.set(
                    f"CANALES: {info['channels']}    SAMPLE RATE: {info['sample_rate']} Hz    "
                    f"DURACION: {info['duration']}"
                )
                self._current_duration_sec = info["duration_sec"] or 0
                self._peaks_l = info["peaks_l"]
                self._peaks_r = info["peaks_r"]
                self._draw_waveform(0.0)

            self._ui(apply)

        threading.Thread(target=worker, daemon=True).start()

    def play_selected(self):
        if not AUDIO_PLAYBACK_AVAILABLE:
            self._log("ex-log", "Instala 'sounddevice' y 'soundfile' para reproducir.", "warn")
            return
        try:
            self.player.play()
            self._start_playhead_anim(0.0)
        except Exception as ex:
            self._log("ex-log", f"Error al reproducir: {ex}", "err")

    def play_selected_from(self, fraction):
        if not AUDIO_PLAYBACK_AVAILABLE:
            self._log("ex-log", "Instala 'sounddevice' y 'soundfile' para reproducir.", "warn")
            return
        try:
            self.player.play_from(fraction)
            self._start_playhead_anim(fraction)
        except Exception as ex:
            self._log("ex-log", f"Error al reproducir: {ex}", "err")

    def stop_playback(self):
        if AUDIO_PLAYBACK_AVAILABLE:
            self.player.stop()
        self._stop_playhead_anim()
        self._draw_waveform(0.0)

    # --- forma de onda / playhead (equivalente a drawWaveform() del JS) ---

    def _draw_waveform(self, playhead_frac):
        self._playhead_frac = playhead_frac
        for canvas, peaks in ((self.wave_canvas_l, self._peaks_l), (self.wave_canvas_r, self._peaks_r)):
            canvas.delete("all")
            w = canvas.winfo_width()
            h = canvas.winfo_height()
            if w <= 1 or h <= 1 or not peaks:
                continue
            mid = h / 2
            n = len(peaks)
            play_x = playhead_frac * w
            for i, p in enumerate(peaks):
                x = (i / n) * w
                amp = p * (mid - 4)
                color = "#ff7882" if x <= play_x else "#8a2530"
                canvas.create_line(x, mid - amp, x, mid + amp, fill=color)
            if playhead_frac > 0:
                canvas.create_line(play_x, 0, play_x, h, fill="#ffffff", width=2)

    def _start_playhead_anim(self, start_frac):
        self._stop_playhead_anim()
        self._playing = True
        self._play_start_time = time.monotonic()
        self._play_start_frac = start_frac
        self._tick_playhead()

    def _tick_playhead(self):
        if not self._playing or self._current_duration_sec <= 0:
            return
        elapsed = time.monotonic() - self._play_start_time
        frac = self._play_start_frac + (elapsed / self._current_duration_sec)
        if frac >= 1:
            self._playing = False
            self._draw_waveform(0.0)
            return
        self._draw_waveform(frac)
        self.after(60, self._tick_playhead)

    def _stop_playhead_anim(self):
        self._playing = False

    def _on_waveform_click(self, event, canvas):
        if not self._peaks_l:
            return
        w = canvas.winfo_width() or 1
        frac = max(0.0, min(1.0, event.x / w))
        self._draw_waveform(frac)
        self.play_selected_from(frac)

    def _on_waveform_resize(self, _event=None):
        self._draw_waveform(self._playhead_frac)

    # ---------------- TAB 2 / 3: auto-mapeo compartido ----------------

    def _auto_map_folder(self, names, folder_path, pending_dict, log_key, progress_key, on_done=None):
        """Logica compartida de auto-mapeo exhaustivo (usada por Patch In-Place
        y por TangoResource Editor). 3 niveles de prioridad:
          1) ruta relativa exacta (folder/<mismo path que el nombre>)
          2) nombre de archivo exacto (mismo nombre+extension, en cualquier subcarpeta)
          3) nombre de archivo sin extension (por si el moddeo cambio el formato)
        No pisa asignaciones que ya existan en pending_dict."""
        self._log(log_key, f"Analizando carpeta: {folder_path} ...")

        all_files = []
        for dirpath, _, filenames in os.walk(folder_path):
            for fn in filenames:
                all_files.append(os.path.join(dirpath, fn))
        self._log(log_key, f"Encontrados {len(all_files)} archivo(s) en la carpeta.")

        by_basename = {}
        by_stem = {}
        for f in all_files:
            bn = os.path.basename(f)
            by_basename.setdefault(bn.lower(), []).append(f)
            stem = os.path.splitext(bn)[0].lower()
            by_stem.setdefault(stem, []).append(f)

        matched_path = matched_name = matched_stem = 0
        ambiguous = 0
        used_files = set()
        total = max(1, len(names))

        for i, name in enumerate(names):
            if name in pending_dict:
                continue  # no pisar lo que ya asignaste a mano

            rel_candidate = os.path.join(folder_path, name.replace("/", os.sep).replace("\\", os.sep))
            found = None

            if os.path.isfile(rel_candidate):
                found = rel_candidate
                matched_path += 1
            else:
                basename = os.path.basename(name).lower()
                candidates = by_basename.get(basename)
                if candidates:
                    if len(candidates) > 1:
                        ambiguous += 1
                        self._log(log_key, f"[AMBIGUO] '{name}' matchea {len(candidates)} archivos por nombre, se uso el primero.", "warn")
                    found = candidates[0]
                    matched_name += 1
                else:
                    stem = os.path.splitext(basename)[0]
                    candidates = by_stem.get(stem)
                    if candidates:
                        if len(candidates) > 1:
                            ambiguous += 1
                            self._log(log_key, f"[AMBIGUO] '{name}' matchea {len(candidates)} archivos por nombre sin extension, se uso el primero.", "warn")
                        found = candidates[0]
                        matched_stem += 1

            if found:
                pending_dict[name] = found
                used_files.add(os.path.normcase(found))
                self._log(log_key, f"[OK] {name} -> {os.path.basename(found)}")

            if (i + 1) % 100 == 0 or (i + 1) == total:
                self._progress(progress_key, int((i + 1) / total * 100))

        total_matched = matched_path + matched_name + matched_stem
        unused = [f for f in all_files if os.path.normcase(f) not in used_files]

        self._log(log_key,
                   f"Auto-mapeo completado: {total_matched} de {len(names)} registros mapeados "
                   f"({matched_path} por ruta exacta, {matched_name} por nombre, {matched_stem} por nombre sin extension).",
                   "ok")
        if ambiguous:
            self._log(log_key, f"AVISO: {ambiguous} coincidencia(s) ambigua(s) (revisa arriba).", "warn")
        if unused:
            self._log(log_key, f"{len(unused)} archivo(s) de la carpeta no matchearon con ningun registro (revisa nombres/typos).", "warn")
        if on_done:
            self._ui(on_done)

    # ---------------- TAB 2: Patch In-Place ----------------

    def _patch_select_container_ui(self):
        path = self.pick_file("container")
        if path:
            self.patch_container_var.set(path)

    def list_entries(self, container_path):
        if not container_path or container_path == "(sin seleccionar)":
            return []
        try:
            container = TangoContainer.load(container_path)
            names = sorted(e.name for e in container.entries if e.name)
            return names
        except Exception as ex:
            self._log("patch-log", f"No se pudo leer el contenedor: {ex}", "err")
            return []

    def _patch_list_entries_ui(self):
        path = self.patch_container_var.get()
        entries = self.list_entries(path)
        self._patch_entries_cache = entries
        self.patch_entries_list.set_items(entries)
        self.patch_count_var.set(f"{len(entries)} entradas")

    def _patch_select_replacement_ui(self):
        path = self.pick_file("replacement")
        if path:
            self.patch_replacement_var.set(path)

    def auto_encode_dialog(self):
        try:
            find_ffmpeg()
        except FileNotFoundError as ex:
            self._log("patch-log", f"ffmpeg no encontrado: {ex}", "err")
            return None

        bsnd_path = filedialog.askopenfilename(
            filetypes=[("BSND", "*.bsnd"), ("Todos", "*.*")], parent=self,
        )
        if not bsnd_path:
            return None

        input_audio = filedialog.askopenfilename(
            filetypes=[("Audio", "*.wav;*.mp3;*.flac;*.ogg;*.m4a"), ("Todos", "*.*")], parent=self,
        )
        if not input_audio:
            return None

        out_dir = os.path.join(os.path.dirname(bsnd_path), "auto_encoded")
        try:
            result = auto_encode(bsnd_path, input_audio, out_dir, log=lambda m: self._log("patch-log", m))
            return result["encoded_msadpcm_path"]
        except Exception as ex:
            self._log("patch-log", f"Auto-Encode fallo: {ex}", "err")
            return None

    def _patch_auto_encode_ui(self):
        out = self.auto_encode_dialog()
        if out:
            self.patch_replacement_var.set(out)

    def add_mapping(self, tab, entry_name, replacement_path):
        self._mappings[tab][entry_name] = replacement_path
        return self.get_mappings(tab)

    def remove_mapping(self, tab, entry_name):
        self._mappings[tab].pop(entry_name, None)
        return self.get_mappings(tab)

    def get_mappings(self, tab):
        return [[k, os.path.basename(v)] for k, v in self._mappings[tab].items()]

    def _refresh_mappings_ui(self, tab, listbox_widget):
        items = [(f"{name}  \u2192  {fname}", name) for name, fname in self.get_mappings(tab)]
        listbox_widget.set_items(items)

    def _patch_add_mapping_ui(self):
        entry_name = self.patch_entries_list.get_selected()
        file = self.patch_replacement_var.get()
        if not entry_name or not file or file == "(sin seleccionar)":
            messagebox.showinfo("Falta info", "Selecciona una entrada de la lista y un archivo de reemplazo.")
            return
        self.add_mapping("patch", entry_name, file)
        self._refresh_mappings_ui("patch", self.patch_mappings_list)

    def _patch_remove_mapping_ui(self, entry_name):
        if not entry_name:
            return
        self.remove_mapping("patch", entry_name)
        self._refresh_mappings_ui("patch", self.patch_mappings_list)

    def _patch_select_scan_folder_ui(self):
        path = self.pick_folder()
        if path:
            self.patch_scan_folder_var.set(path)

    def patch_scan_folder(self, container_path, folder_path):
        if not container_path or container_path == "(sin seleccionar)":
            self._log("patch-log", "Selecciona el contenedor primero.", "err")
            return
        if not folder_path or not os.path.isdir(folder_path):
            self._log("patch-log", "Selecciona una carpeta valida primero.", "err")
            return

        def worker():
            try:
                container = TangoContainer.load(container_path)
                names = [e.name for e in container.entries if e.name]
            except Exception as ex:
                self._log("patch-log", f"No se pudo leer el contenedor: {ex}", "err")
                return
            self._auto_map_folder(names, folder_path, self._mappings["patch"], "patch-log", "patch-progress",
                                   on_done=lambda: self._refresh_mappings_ui("patch", self.patch_mappings_list))

        threading.Thread(target=worker, daemon=True).start()

    def _patch_scan_folder_ui(self):
        container = self.patch_container_var.get()
        folder = self.patch_scan_folder_var.get()
        if not container or container == "(sin seleccionar)":
            messagebox.showwarning("Falta info", "Selecciona el contenedor primero.")
            return
        if not folder or folder == "(sin seleccionar)":
            messagebox.showwarning("Falta info", "Selecciona la carpeta moddeada primero.")
            return
        self._progress("patch-progress", 0)
        self.patch_scan_folder(container, folder)

    def patch_all(self, container_path):
        mappings = self._mappings["patch"]
        if not mappings:
            self._log("patch-log", "No hay mappings en la cola.", "warn")
            return

        def worker():
            injector = AudioInjector(log_callback=lambda m: self._log("patch-log", m))
            for entry_name, replacement_path in list(mappings.items()):
                try:
                    injector.patch_in_place(container_path, entry_name, replacement_path)
                    self._log("patch-log", f"{entry_name}: parcheado OK.", "ok")
                except Exception as ex:
                    self._log("patch-log", f"{entry_name}: fallo ({ex})", "err")
            self._log("patch-log", "Patch completado.", "ok")

        threading.Thread(target=worker, daemon=True).start()

    def _patch_all_ui(self):
        if not self._mappings["patch"]:
            messagebox.showinfo("Sin mappings", "No agregaste ningun reemplazo a la cola.")
            return
        if not messagebox.askyesno(
            "Confirmar",
            "Esto modifica el archivo original directamente (in-place). \u00bfContinuar?",
        ):
            return
        self.patch_all(self.patch_container_var.get())

    # ---------------- TAB 3: TangoResource Editor ----------------

    def _tre_select_file_ui(self):
        path = self.pick_file("tangoresource")
        if path:
            self.tre_file_var.set(path)

    def tre_load(self, path):
        try:
            self._tre = TangoResource(path)
            self._tre_pending = {}
            size_bytes = os.path.getsize(path)
            size_human = f"{size_bytes / (1024*1024):.2f} MB" if size_bytes > 1024*1024 else f"{size_bytes / 1024:.1f} KB"
            self._log("repack-log", f"Cargado: {self._tre.footer_files2} archivos.", "ok")
            return {
                "files": self._tre.files,
                "records": self._tre.footer_files2,
                "size_human": size_human,
            }
        except Exception as ex:
            self._tre = None
            self._log("repack-log", f"Error al leer el archivo: {ex}", "err")
            return {"error": str(ex)}

    def _tre_load_ui(self):
        path = self.tre_file_var.get()
        if not path or path == "(sin seleccionar)":
            messagebox.showwarning("Falta info", "Selecciona un archivo .tangoresource primero.")
            return
        info = self.tre_load(path)
        if not info or info.get("error"):
            return
        self.tre_info_var.set(
            f"ARCHIVOS: {info['files']}    REGISTROS: {info['records']}    TAMA\u00d1O: {info['size_human']}"
        )
        self._tre_filter("")
        self._tre_refresh_pending()

    def tre_list_records(self, query):
        if not self._tre:
            return []
        query = (query or "").strip().lower()
        out = []
        for rec in self._tre.records:
            if query and query not in rec.name.lower():
                continue
            out.append(rec.name)
            if len(out) >= 500:  # mismo limite que la version pywebview, evita tildar la UI
                break
        return out

    def _tre_filter(self, query):
        records = self.tre_list_records(query)
        self.tre_entries_list.set_items(records)
        self.tre_count_var.set(f"{len(records)} registros")

    def tre_assign_replacement(self, name, path):
        self._tre_pending[name] = path
        return self.tre_get_pending()

    def tre_remove_pending(self, name):
        self._tre_pending.pop(name, None)
        return self.tre_get_pending()

    def tre_get_pending(self):
        return [[name, os.path.basename(p)] for name, p in self._tre_pending.items()]

    def _tre_refresh_pending(self):
        items = [(f"{name}  \u2192  {fname}", name) for name, fname in self.tre_get_pending()]
        self.tre_pending_list.set_items(items)

    def _tre_assign_replacement_ui(self):
        selected = self.tre_entries_list.get_selected()
        if not selected:
            messagebox.showinfo("Falta info", "Selecciona un registro interno de la lista primero.")
            return
        path = self.pick_file("replacement")
        if not path:
            return
        self.tre_assign_replacement(selected, path)
        self._tre_refresh_pending()

    def _tre_remove_pending_ui(self, name):
        if not name:
            return
        self.tre_remove_pending(name)
        self._tre_refresh_pending()

    def _tre_select_scan_folder_ui(self):
        path = self.pick_folder()
        if path:
            self.tre_scan_folder_var.set(path)

    def tre_scan_folder(self, folder_path):
        if not self._tre:
            self._log("repack-log", "Primero carga un archivo .tangoresource.", "err")
            return
        if not folder_path or not os.path.isdir(folder_path):
            self._log("repack-log", "Selecciona una carpeta valida primero.", "err")
            return

        def worker():
            names = [rec.name for rec in self._tre.records]
            self._auto_map_folder(names, folder_path, self._tre_pending, "repack-log", "tre-progress",
                                   on_done=self._tre_refresh_pending)

        threading.Thread(target=worker, daemon=True).start()

    def _tre_scan_folder_ui(self):
        folder = self.tre_scan_folder_var.get()
        if not folder or folder == "(sin seleccionar)":
            messagebox.showwarning("Falta info", "Selecciona la carpeta moddeada primero.")
            return
        self._progress("tre-progress", 0)
        self.tre_scan_folder(folder)

    def _tre_select_save_ui(self):
        path = self.tre_pick_save()
        if path:
            self.tre_output_var.set(path)

    def tre_repack(self, out_path):
        if not self._tre:
            self._log("repack-log", "Primero carga un archivo .tangoresource.", "err")
            return
        if not self._tre_pending:
            self._log("repack-log", "No agregaste ningun reemplazo.", "warn")
            return

        pending = dict(self._tre_pending)

        def worker():
            try:
                replacements = {}
                for name, path in pending.items():
                    with open(path, "rb") as f:
                        replacements[name] = f.read()
                self._log("repack-log", f"Recomprimiendo {len(replacements)} archivo(s)...")
                footer_off, footer_size = self._tre.repack(replacements, out_path)
                self._log("repack-log", f"Listo -> {out_path}", "ok")
                self._log("repack-log", f"footer_offset=0x{footer_off:x} footer_size={footer_size}")
            except Exception as ex:
                self._log("repack-log", f"FALLO: {ex}", "err")

        threading.Thread(target=worker, daemon=True).start()

    def _tre_repack_ui(self):
        out = self.tre_output_var.get()
        if not out or out == "(sin seleccionar)":
            messagebox.showwarning("Falta info", "Elegi donde guardar el nuevo archivo.")
            return
        if not messagebox.askyesno(
            "Confirmar",
            "Esto genera un archivo .tangoresource nuevo con los reemplazos aplicados. \u00bfContinuar?",
        ):
            return
        self._clear_log("repack-log")
        self.tre_repack(out)

    # ---------------- TAB 4: Batch Dialogue Convert ----------------

    def _batch_select_manifests_ui(self):
        path = self.pick_folder()
        if path:
            self.batch_manifests_var.set(path)

    def batch_load_manifests(self, manifests_dir):
        if not manifests_dir or manifests_dir == "(sin seleccionar)":
            self._log("batch-log", "Selecciona una carpeta de manifests primero.", "err")
            return
        try:
            combined, conflicts = batch_convert.load_manifests(manifests_dir)
            self._batch_combined = combined
            self._log("batch-log", f"Manifests cargados: {len(combined)} entradas unicas.", "ok")
            if conflicts:
                self._log("batch-log", f"AVISO: {len(conflicts)} claves con specs distintas.", "warn")
        except Exception as ex:
            self._log("batch-log", f"Error cargando manifests: {ex}", "err")

    def _batch_load_manifests_ui(self):
        self.batch_load_manifests(self.batch_manifests_var.get())

    def _batch_select_input_ui(self):
        path = self.pick_folder()
        if path:
            self.batch_input_var.set(path)

    def _batch_select_output_ui(self):
        path = self.pick_folder()
        if path:
            self.batch_output_var.set(path)

    def _batch_select_bsnd_ui(self):
        path = self.pick_folder()
        if path:
            self.batch_bsnd_var.set(path)

    def batch_convert_run(self, manifests_dir, input_dir, output_dir, workers, bsnd_dir=None, keep_rate=True):
        if not all([manifests_dir, input_dir, output_dir]) or "(sin seleccionar)" in (manifests_dir, input_dir, output_dir):
            self._log("batch-log", "Completa las 3 carpetas primero.", "err")
            return

        os.makedirs(output_dir, exist_ok=True)

        def log_fn(m):
            self._log("batch-log", m)

        def progress_fn(done, total):
            pct = int(done / max(1, total) * 100)
            self._progress("batch-progress", pct)

        def add_result(text, tag):
            self._log("batch-results", text, tag)

        def worker():
            try:
                result = batch_convert.process(
                    manifests_dir, input_dir, output_dir,
                    log_fn=log_fn, progress_fn=progress_fn, max_workers=workers,
                    bsnd_dir=bsnd_dir, keep_rate=keep_rate,
                )
                for k in result["matched"]:
                    add_result("[OK] " + k, "ok")
                for k in result["unmatched"]:
                    add_result("[SIN MATCH] " + k, "warn")
                for e in result["errors"]:
                    add_result("[ERROR] " + e, "err")
                for key, n, max_run in result["glitches"]:
                    tag_label = "GLITCH SEVERO" if max_run >= 20 else "glitch leve"
                    add_result(f"[{tag_label}] {key} (corrida max {max_run} bytes)", "warn")
                self._progress("batch-progress", 100)
            except Exception as ex:
                self._log("batch-log", f"FALLO: {ex}", "err")

        threading.Thread(target=worker, daemon=True).start()

    def _batch_convert_ui(self):
        self._clear_log("batch-log")
        self._clear_log("batch-results")
        bsnd_dir = self.batch_bsnd_var.get()
        if not bsnd_dir or bsnd_dir == "(sin seleccionar)":
            bsnd_dir = None
        try:
            workers = int(self.batch_workers_var.get())
        except (TypeError, ValueError):
            workers = 1
        self.batch_convert_run(
            self.batch_manifests_var.get(),
            self.batch_input_var.get(),
            self.batch_output_var.get(),
            workers,
            bsnd_dir=bsnd_dir,
            keep_rate=not self.batch_force_rate_var.get(),
        )

    # ================================================================
    # Construccion de la interfaz
    # ================================================================

    def _build_ui(self):
        self._build_header()

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=10, pady=(4, 0))

        tab_extract = ttk.Frame(self.notebook, style="TFrame")
        tab_patch = ttk.Frame(self.notebook, style="TFrame")
        tab_repack = ttk.Frame(self.notebook, style="TFrame")
        tab_batch = ttk.Frame(self.notebook, style="TFrame")

        self.notebook.add(tab_extract, text="Extract & Preview")
        self.notebook.add(tab_patch, text="Patch In-Place (Test)")
        self.notebook.add(tab_repack, text="TangoResource Editor")
        self.notebook.add(tab_batch, text="Batch Dialogue Convert")

        self._build_tab_extract(tab_extract)
        self._build_tab_patch(tab_patch)
        self._build_tab_repack(tab_repack)
        self._build_tab_batch(tab_batch)

        self._build_footer()
        self._apply_custom_cursor()

    def _build_header(self):
        header = tk.Frame(self, bg=BG, pady=8, padx=10)
        header.pack(fill="x")

        logo_path = os.path.join(app_dir(), "assets", "logo_mobius.png")
        if os.path.isfile(logo_path):
            try:
                self._logo_img = tk.PhotoImage(file=logo_path)
                # Si el logo es muy grande, lo subsampleamos para que quepa en el header.
                w, h = self._logo_img.width(), self._logo_img.height()
                if h > 48:
                    factor = max(1, h // 48)
                    self._logo_img = self._logo_img.subsample(factor, factor)
                tk.Label(header, image=self._logo_img, bg=BG).pack(side="left", padx=(0, 10))
            except Exception:
                pass

        titles = tk.Frame(header, bg=BG)
        titles.pack(side="left")
        tk.Label(titles, text="The Evil Within 1 - PC Audio Manager", bg=BG, fg=FG,
                 font=(self._title_font_family, 17)).pack(anchor="w")
        tk.Label(titles, text="Extrae, previsualiza y (experimentalmente) re-inyecta audio .streamed/.tangoresource",
                 bg=BG, fg=FG_DIM, font=("Segoe UI", 9)).pack(anchor="w")

        gear = tk.Label(header, text="\u2699 Configuraci\u00f3n", bg=BG2, fg=FG, cursor="hand2",
                         font=("Segoe UI", 9), padx=10, pady=6)
        gear.pack(side="right")
        gear.bind("<Button-1>", lambda e: self._open_settings_modal())

    def _build_footer(self):
        footer = tk.Frame(self, bg=BG2, pady=4, padx=10)
        footer.pack(fill="x", side="bottom")

        self.status_dot = tk.Label(footer, text="\u25cf", bg=BG2, fg=OK_COLOR, font=("Segoe UI", 10))
        self.status_dot.pack(side="left")
        self.status_text = tk.StringVar(value="Ready")
        tk.Label(footer, textvariable=self.status_text, bg=BG2, fg=FG_DIM, font=("Segoe UI", 9)).pack(
            side="left", padx=(4, 20))

        tk.Label(footer, text="ffmpeg:", bg=BG2, fg=FG_DIM, font=("Segoe UI", 9)).pack(side="left")
        self.ffmpeg_status_var = tk.StringVar(value="verificando...")
        self.ffmpeg_status_label = tk.Label(footer, textvariable=self.ffmpeg_status_var, bg=BG2,
                                             fg=WARN_COLOR, font=("Segoe UI", 9))
        self.ffmpeg_status_label.pack(side="left", padx=(4, 0))

    def _open_settings_modal(self):
        modal = tk.Toplevel(self)
        modal.title("Configuraci\u00f3n")
        modal.configure(bg=BG2)
        modal.geometry("420x160")
        modal.transient(self)
        modal.grab_set()

        wavs_var = tk.BooleanVar(value=bool(self.prefs.get("wavs_only")))
        bulk_var = tk.BooleanVar(value=bool(self.prefs.get("bulk_extract")))

        def on_wavs_change():
            self.set_setting("wavs_only", wavs_var.get())

        def on_bulk_change():
            self.set_setting("bulk_extract", bulk_var.get())
            self._apply_extract_mode()

        tk.Checkbutton(
            modal, text="Solo extraer WAVs (minimiza el tama\u00f1o de la extracci\u00f3n)",
            variable=wavs_var, command=on_wavs_change, bg=BG2, fg=FG_DIM,
            selectcolor=BG3, activebackground=BG2, activeforeground=FG,
            wraplength=380, justify="left", anchor="w",
        ).pack(fill="x", padx=14, pady=(20, 8))

        tk.Checkbutton(
            modal, text="Extraer en masa (todos los cap\u00edtulos)",
            variable=bulk_var, command=on_bulk_change, bg=BG2, fg=FG_DIM,
            selectcolor=BG3, activebackground=BG2, activeforeground=FG,
            wraplength=380, justify="left", anchor="w",
        ).pack(fill="x", padx=14, pady=8)

        tk.Button(modal, text="Cerrar", command=modal.destroy, bg=BG3, fg=FG,
                  relief="flat", padx=14, pady=4).pack(pady=10)

    def _apply_extract_mode(self):
        if self.prefs.get("bulk_extract"):
            self.ex_single_frame.pack_forget()
            self.ex_bulk_frame.pack(fill="x", pady=(0, 8))
        else:
            self.ex_bulk_frame.pack_forget()
            self.ex_single_frame.pack(fill="x", pady=(0, 8))

    # ---------------- helpers de construccion reutilizables ----------------

    def _path_row(self, parent, label, textvar, on_select):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=2)
        tk.Label(row, text=label, bg=BG, fg=FG_DIM, font=("Segoe UI", 9), width=16, anchor="w").pack(side="left")
        entry = tk.Entry(row, textvariable=textvar, bg=BG3, fg=FG, insertbackground=FG,
                          relief="flat", highlightthickness=1, highlightbackground="#33313a",
                          highlightcolor=ACCENT)
        entry.pack(side="left", fill="x", expand=True, padx=6)
        btn = tk.Button(row, text="Seleccionar", command=on_select, bg=BG3, fg=FG,
                         activebackground="#2a2830", relief="flat", padx=10)
        btn.pack(side="left")
        return entry

    def _accent_button(self, parent, text, command):
        btn = tk.Button(parent, text=text, command=command, bg=ACCENT, fg="#ffffff",
                         activebackground=ACCENT_HOVER, activeforeground="#ffffff",
                         relief="flat", font=("Segoe UI", 10, "bold"), pady=8, cursor="hand2")
        return btn

    def _ghost_button(self, parent, text, command):
        btn = tk.Button(parent, text=text, command=command, bg=BG3, fg=FG,
                         activebackground="#2a2830", relief="flat", font=("Segoe UI", 9),
                         pady=6, cursor="hand2", highlightthickness=1, highlightbackground=ACCENT)
        return btn

    def _make_progress(self, parent, key):
        bar = ttk.Progressbar(parent, style="TProgressbar", maximum=100, value=0)
        bar.pack(fill="x", pady=4)
        self._progress_widgets[key] = bar
        return bar

    def _make_log_console(self, parent, key, height=8):
        frame = tk.Frame(parent, bg=BG)
        frame.pack(fill="both", expand=True, pady=(4, 0))
        tk.Label(frame, text="3. Log", bg=BG, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        text_frame = tk.Frame(frame, bg=BG3)
        text_frame.pack(fill="both", expand=True)
        scroll = tk.Scrollbar(text_frame)
        scroll.pack(side="right", fill="y")
        text = tk.Text(text_frame, height=height, bg=BG3, fg=FG_DIM, relief="flat",
                        wrap="word", state="disabled", font=("Consolas", 9),
                        yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.config(command=text.yview)
        text.tag_configure("plain", foreground=FG_DIM)
        text.tag_configure("ok", foreground=OK_COLOR)
        text.tag_configure("warn", foreground=WARN_COLOR)
        text.tag_configure("err", foreground=ERR_COLOR)
        self._log_widgets[key] = text
        return text

    # ---------------- Tab 1: Extract & Preview ----------------

    def _build_tab_extract(self, parent):
        cols = tk.Frame(parent, bg=BG)
        cols.pack(fill="both", expand=True, padx=10, pady=10)
        left = tk.Frame(cols, bg=BG)
        left.pack(side="left", fill="both", expand=True, padx=(0, 10))
        right = tk.Frame(cols, bg=BG)
        right.pack(side="left", fill="both", expand=True)

        # --- modo single ---
        self.ex_single_frame = tk.Frame(left, bg=BG)
        tk.Label(self.ex_single_frame, text="1. Origen y salida", bg=BG, fg=FG,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 4))
        self.ex_streamed_var = tk.StringVar(value="(sin seleccionar)")
        self.ex_tango_var = tk.StringVar(value="(sin seleccionar)")
        self.ex_output_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(self.ex_single_frame, ".streamed:", self.ex_streamed_var, self._select_streamed_ui)
        self._path_row(self.ex_single_frame, ".tangoresource:", self.ex_tango_var, self._select_tango_ui)
        self._path_row(self.ex_single_frame, "Output:", self.ex_output_var, self._select_output_ui)
        self._accent_button(self.ex_single_frame, "Extraer y Convertir", self._extract_convert_ui).pack(
            fill="x", pady=(6, 0))

        # --- modo bulk ---
        self.ex_bulk_frame = tk.Frame(left, bg=BG)
        tk.Label(self.ex_bulk_frame, text="1. Carpeta del juego (todos los cap\u00edtulos)", bg=BG, fg=FG,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 4))
        tk.Label(self.ex_bulk_frame,
                 text="Escanea toda la carpeta buscando el .streamed/.tangoresource de cada cap\u00edtulo, "
                      "extrae cada uno en orden y los guarda en Extracted/<cap\u00edtulo>/WAVs/.",
                 bg=BG, fg=FG_DIM, font=("Segoe UI", 8), wraplength=420, justify="left").pack(anchor="w", pady=(0, 6))
        self.ex_bulk_folder_var = tk.StringVar(value="(sin seleccionar)")
        self.ex_bulk_output_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(self.ex_bulk_frame, "Carpeta juego:", self.ex_bulk_folder_var, self._select_bulk_folder_ui)
        self._path_row(self.ex_bulk_frame, "Output:", self.ex_bulk_output_var, self._select_bulk_output_ui)
        self._accent_button(self.ex_bulk_frame, "Escanear y Extraer Todos los Cap\u00edtulos",
                             self._bulk_extract_ui).pack(fill="x", pady=(6, 0))

        self._apply_extract_mode()  # muestra el frame correcto segun prefs

        self._make_progress(left, "ex-progress")

        wav_header = tk.Frame(left, bg=BG)
        wav_header.pack(fill="x", pady=(10, 4))
        tk.Label(wav_header, text="Reproductor WAV", bg=BG, fg=FG, font=("Segoe UI", 10, "bold")).pack(side="left")
        self._ghost_button(wav_header, "Actualizar Lista", self._refresh_wav_list_ui).pack(side="right")

        self.ex_wav_list = SearchableList(left, height=14, on_select=self._on_wav_selected)
        self.ex_wav_list.pack(fill="both", expand=True)

        # --- columna derecha: preview ---
        tk.Label(right, text="2. Preview", bg=BG, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.ex_nowplaying_var = tk.StringVar(value="\u2014")
        tk.Label(right, textvariable=self.ex_nowplaying_var, bg=BG, fg=FG, font=("Segoe UI", 11, "bold")).pack(
            anchor="w", pady=(2, 4))
        self.ex_info_var = tk.StringVar(value="FILE: \u2014")
        tk.Label(right, textvariable=self.ex_info_var, bg=BG3, fg=FG, font=("Consolas", 9), anchor="w",
                 padx=8, pady=6).pack(fill="x", pady=(0, 8))

        wave_frame = tk.Frame(right, bg=BG2)
        wave_frame.pack(fill="both", expand=True)
        tk.Label(wave_frame, text="L", bg=BG2, fg=FG_DIM, width=2).pack(anchor="w")
        self.wave_canvas_l = tk.Canvas(wave_frame, bg=BG3, height=90, highlightthickness=0)
        self.wave_canvas_l.pack(fill="x", pady=(0, 4))
        tk.Label(wave_frame, text="R", bg=BG2, fg=FG_DIM, width=2).pack(anchor="w")
        self.wave_canvas_r = tk.Canvas(wave_frame, bg=BG3, height=90, highlightthickness=0)
        self.wave_canvas_r.pack(fill="x")

        for canvas in (self.wave_canvas_l, self.wave_canvas_r):
            canvas.bind("<Button-1>", lambda e, c=canvas: self._on_waveform_click(e, c))
            canvas.bind("<Configure>", self._on_waveform_resize)

        play_row = tk.Frame(right, bg=BG)
        play_row.pack(fill="x", pady=8)
        self._accent_button(play_row, "\u25b6 Play", self.play_selected).pack(side="left", padx=(0, 6))
        self._ghost_button(play_row, "\u23f9 Stop", self.stop_playback).pack(side="left")
        if not AUDIO_PLAYBACK_AVAILABLE:
            tk.Label(play_row, text="(instala sounddevice/soundfile para reproducir)",
                     bg=BG, fg=WARN_COLOR, font=("Segoe UI", 8)).pack(side="left", padx=10)

        self._make_log_console(right, "ex-log", height=10)

    # ---------------- Tab 2: Patch In-Place ----------------

    def _build_tab_patch(self, parent):
        cols = tk.Frame(parent, bg=BG)
        cols.pack(fill="both", expand=True, padx=10, pady=10)
        left = tk.Frame(cols, bg=BG)
        left.pack(side="left", fill="both", expand=True, padx=(0, 10))
        right = tk.Frame(cols, bg=BG)
        right.pack(side="left", fill="both", expand=True)

        tk.Label(left, text="1. Contenedor", bg=BG, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.patch_container_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(left, ".streamed/.tango:", self.patch_container_var, self._patch_select_container_ui)
        self._ghost_button(left, "Listar Entradas", self._patch_list_entries_ui).pack(fill="x", pady=6)

        self.patch_entries_list = SearchableList(left, height=14)
        self.patch_entries_list.pack(fill="both", expand=True)
        self.patch_count_var = tk.StringVar(value="0 entradas")
        tk.Label(left, textvariable=self.patch_count_var, bg=BG, fg=FG_DIM, font=("Segoe UI", 8)).pack(anchor="e")

        tk.Label(right, text="2. Mapeo", bg=BG, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.patch_scan_folder_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(right, "Carpeta moddeada:", self.patch_scan_folder_var, self._patch_select_scan_folder_ui)
        self._ghost_button(right, "\U0001f50d Analizar y Auto-Mapear", self._patch_scan_folder_ui).pack(
            fill="x", pady=4)
        self._make_progress(right, "patch-progress")

        self.patch_replacement_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(right, "Reemplazo:", self.patch_replacement_var, self._patch_select_replacement_ui)
        self._ghost_button(right, "\U0001fa84 Auto-Encode desde BSND", self._patch_auto_encode_ui).pack(
            fill="x", pady=4)
        self._ghost_button(right, "+ Agregar Mapping (seleccionado \u2192 archivo)", self._patch_add_mapping_ui).pack(
            fill="x", pady=4)

        tk.Label(right, text="Cola de parches (doble clic para quitar)", bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(6, 2))
        self.patch_mappings_list = SearchableList(right, height=5, on_double_click=self._patch_remove_mapping_ui)
        self.patch_mappings_list.pack(fill="x")

        self._accent_button(right, "Parchear Todo (In-Place)", self._patch_all_ui).pack(fill="x", pady=(10, 0))

        self._make_log_console(parent, "patch-log", height=8)

    # ---------------- Tab 3: TangoResource Editor ----------------

    def _build_tab_repack(self, parent):
        tk.Label(
            parent,
            text="Carga un .tangoresource directamente, permite asignar archivos de reemplazo a cualquier "
                 "registro interno por nombre, y reempaqueta un archivo nuevo con los offsets corregidos.",
            bg=BG, fg=FG_DIM, font=("Segoe UI", 8), wraplength=1200, justify="left",
        ).pack(anchor="w", padx=10, pady=(10, 0))

        cols = tk.Frame(parent, bg=BG)
        cols.pack(fill="both", expand=True, padx=10, pady=10)
        left = tk.Frame(cols, bg=BG)
        left.pack(side="left", fill="both", expand=True, padx=(0, 10))
        right = tk.Frame(cols, bg=BG)
        right.pack(side="left", fill="both", expand=True)

        tk.Label(left, text="1. Contenedor", bg=BG, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.tre_file_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(left, ".tangoresource:", self.tre_file_var, self._tre_select_file_ui)
        self._ghost_button(left, "Cargar", self._tre_load_ui).pack(fill="x", pady=4)

        self.tre_info_var = tk.StringVar(value="")
        tk.Label(left, textvariable=self.tre_info_var, bg=BG3, fg=FG, font=("Consolas", 9), anchor="w",
                 padx=8, pady=6).pack(fill="x", pady=(0, 6))

        self.tre_entries_list = SearchableList(left, height=14)
        self.tre_entries_list.pack(fill="both", expand=True)
        # el buscador de SearchableList filtra localmente; ademas reflejamos la query en el motor real
        self.tre_entries_list.search_var.trace_add("write", lambda *_: self._tre_filter(self.tre_entries_list.search_var.get()))
        self.tre_count_var = tk.StringVar(value="0 registros")
        tk.Label(left, textvariable=self.tre_count_var, bg=BG, fg=FG_DIM, font=("Segoe UI", 8)).pack(anchor="e")

        tk.Label(right, text="2. Reemplazos", bg=BG, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.tre_scan_folder_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(right, "Carpeta moddeada:", self.tre_scan_folder_var, self._tre_select_scan_folder_ui)
        self._ghost_button(right, "\U0001f50d Analizar y Auto-Mapear", self._tre_scan_folder_ui).pack(
            fill="x", pady=4)
        self._make_progress(right, "tre-progress")

        self._ghost_button(right, "Asignar archivo de reemplazo al seleccionado",
                            self._tre_assign_replacement_ui).pack(fill="x", pady=4)

        tk.Label(right, text="Reemplazos pendientes (doble clic para quitar)", bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(6, 2))
        self.tre_pending_list = SearchableList(right, height=5, on_double_click=self._tre_remove_pending_ui)
        self.tre_pending_list.pack(fill="x")

        self.tre_output_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(right, "Guardar como:", self.tre_output_var, self._tre_select_save_ui)
        self._accent_button(right, "Reempaquetar", self._tre_repack_ui).pack(fill="x", pady=(10, 0))

        self._make_log_console(parent, "repack-log", height=8)

    # ---------------- Tab 4: Batch Dialogue Convert ----------------

    def _build_tab_batch(self, parent):
        tk.Label(
            parent, text="Convierte en lote tus WAVs de doblaje a MS-ADPCM usando los .json de \"manifest\" "
                         "como plantilla.",
            bg=BG, fg=FG_DIM, font=("Segoe UI", 8), wraplength=1200, justify="left",
        ).pack(anchor="w", padx=10, pady=(10, 0))

        cols = tk.Frame(parent, bg=BG)
        cols.pack(fill="both", expand=True, padx=10, pady=10)
        left_wrap = tk.Frame(cols, bg=BG)
        left_wrap.pack(side="left", fill="both", expand=True, padx=(0, 10))
        left_canvas = tk.Canvas(left_wrap, bg=BG, highlightthickness=0)
        left_scroll = ttk.Scrollbar(left_wrap, orient="vertical", command=left_canvas.yview)
        left_canvas.configure(yscrollcommand=left_scroll.set)
        left_scroll.pack(side="right", fill="y")
        left_canvas.pack(side="left", fill="both", expand=True)
        left = tk.Frame(left_canvas, bg=BG)
        left_win = left_canvas.create_window((0, 0), window=left, anchor="nw")
        left.bind("<Configure>", lambda e: left_canvas.configure(scrollregion=left_canvas.bbox("all")))
        left_canvas.bind("<Configure>", lambda e: left_canvas.itemconfigure(left_win, width=e.width))
        right = tk.Frame(cols, bg=BG)
        right.pack(side="left", fill="both", expand=True)

        tk.Label(left, text="1. Configuraci\u00f3n", bg=BG, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.batch_manifests_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(left, "Manifests:", self.batch_manifests_var, self._batch_select_manifests_ui)
        self._ghost_button(left, "Cargar Manifests", self._batch_load_manifests_ui).pack(fill="x", pady=4)

        self.batch_input_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(left, "WAVs doblaje:", self.batch_input_var, self._batch_select_input_ui)
        self.batch_output_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(left, "Salida:", self.batch_output_var, self._batch_select_output_ui)

        self.batch_bsnd_var = tk.StringVar(value="(sin seleccionar)")
        self._path_row(left, ".bsnd (opcional):", self.batch_bsnd_var, self._batch_select_bsnd_ui)
        tk.Label(left, text="Ya no hace falta: la herramienta trae los .bsnd integrados (bsnd_db.bin) y, si un audio "
                            "no existe all\u00ed, crea el .bsnd desde cero con el formato del manifest. Esta carpeta "
                            "solo sirve para forzar tus propios .bsnd (tienen prioridad).", bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 8), wraplength=420, justify="left").pack(anchor="w", pady=(0, 4))

        self.batch_force_rate_var = tk.BooleanVar(value=False)
        tk.Checkbutton(left, text="Reconvertir al sample rate original",
                       variable=self.batch_force_rate_var, bg=BG, fg=FG, selectcolor=BG3,
                       activebackground=BG, activeforeground=FG, anchor="w").pack(fill="x", pady=(2, 0))
        tk.Label(left, text="Desmarcado: si tu audio tiene un sample rate MAYOR al original (ej. 48000) se conserva. "
                            "Marcado: siempre se resamplea al original.", bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 8), wraplength=420, justify="left").pack(anchor="w", pady=(0, 4))

        workers_row = tk.Frame(left, bg=BG)
        workers_row.pack(fill="x", pady=4)
        tk.Label(workers_row, text="Paralelo:", bg=BG, fg=FG_DIM, width=16, anchor="w").pack(side="left")
        self.batch_workers_var = tk.StringVar(value="4")
        tk.Entry(workers_row, textvariable=self.batch_workers_var, bg=BG3, fg=FG, insertbackground=FG,
                  relief="flat", width=6, highlightthickness=1, highlightbackground="#33313a").pack(side="left")

        self._accent_button(left, "Convertir Todas las Coincidencias", self._batch_convert_ui).pack(
            fill="x", pady=(8, 0))
        self._make_progress(left, "batch-progress")

        tk.Label(right, text="2. Resultados", bg=BG, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self._make_log_console(right, "batch-results", height=14)

        self._make_log_console(parent, "batch-log", height=8)


def main_classic():
    """Interfaz anterior (pestañas)."""
    multiprocessing.freeze_support()
    app = App()
    app.mainloop()


def main():
    """Abre la interfaz NUEVA (app.py, CustomTkinter). Con --classic abre la de pestañas."""
    import sys
    multiprocessing.freeze_support()
    if "--classic" in sys.argv:
        return main_classic()
    try:
        import app as new_app
    except ImportError as ex:
        from tkinter import messagebox
        root = tk.Tk(); root.withdraw()
        messagebox.showwarning(
            "Falta customtkinter",
            f"No se pudo abrir la interfaz nueva ({ex}).\n\nInstala con:  pip install customtkinter\n\n"
            "Se abre la interfaz clasica.")
        root.destroy()
        return main_classic()
    new_app.main()


if __name__ == "__main__":
    main()
