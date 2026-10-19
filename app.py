"""
app.py - TEW Audio Manager (CustomTkinter). Tres pestañas simples:

  Extraer   : volcar audios/WAVs de un idioma (la carpeta 'english' pasa a 'spanish', etc.)
  Importar  : meter tus audios en el juego, CON padding (mismo tamaño) o SIN padding (duración libre)
  Batch     : convertir tus WAVs al formato del original

Todo va en paneles con scroll vertical y la ventana es redimensionable. El modo anterior
(muchas pestañas) sigue en "Modo avanzado".
"""
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

import mod_builder
import tew_core
import tew_style as style


class Panel(ctk.CTkFrame):
    """Panel con scroll, filas de carpeta, barra de progreso y log. Cada pestaña hereda de aqui."""

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.body = ctk.CTkScrollableFrame(self)
        self.body.grid(row=0, column=0, sticky="nsew")
        self.body.grid_columnconfigure(0, weight=1)
        self._r = 0
        self._wrap_labels = []
        self._q = queue.Queue()
        self._busy = False

    # ----- constructores de filas -----
    def title(self, text, sub=None):
        ctk.CTkLabel(self.body, text=text, font=style.title_font(26), anchor="w", text_color=style.PAL["text"]
                     ).grid(row=self._r, column=0, sticky="w", padx=8, pady=(2, 0)); self._r += 1
        if sub:
            self.note(sub)

    def note(self, text, pad=(0, 6)):
        lbl = ctk.CTkLabel(self.body, text=text, anchor="w", justify="left", text_color=style.PAL["dim"])
        lbl.grid(row=self._r, column=0, sticky="ew", padx=8, pady=pad); self._r += 1
        self._wrap_labels.append(lbl)
        return lbl

    def folder(self, label, var, title=None, on_pick=None):
        ctk.CTkLabel(self.body, text=label, anchor="w").grid(row=self._r, column=0, sticky="w", padx=8, pady=(8, 0))
        self._r += 1
        fr = ctk.CTkFrame(self.body, fg_color="transparent")
        fr.grid(row=self._r, column=0, sticky="ew", padx=8); self._r += 1
        fr.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(fr, textvariable=var).grid(row=0, column=0, sticky="ew")

        def pick():
            d = filedialog.askdirectory(title=title or label)
            if d:
                var.set(d)
                if on_pick:
                    on_pick(d)
        ctk.CTkButton(fr, text="Elegir...", width=90, command=pick).grid(row=0, column=1, padx=(6, 0))

    def widget(self, w, padx=8, pady=(6, 0), sticky="w"):
        w.grid(row=self._r, column=0, sticky=sticky, padx=padx, pady=pady); self._r += 1
        return w

    def action(self, text, command):
        self.btn = self.widget(ctk.CTkButton(self.body, text=text, height=40, command=command),
                               pady=(14, 4), sticky="ew")
        self.btn_text = text
        self.progress = self.widget(ctk.CTkProgressBar(self.body), pady=4, sticky="ew")
        self.progress.set(0)
        self.log_box = ctk.CTkTextbox(self.body, height=220, wrap="word", state="disabled", font=style.mono_font(12))
        try:
            tb = self.log_box._textbox
            tb.tag_config("err", foreground=style.PAL["err"])
            tb.tag_config("warn", foreground=style.PAL["warn"])
            tb.tag_config("ok", foreground=style.PAL["ok"])
        except Exception:
            pass
        self.widget(self.log_box, pady=(4, 8), sticky="ew")

    # ----- hilo de trabajo -----
    def log(self, msg):
        self._q.put(("log", msg))

    def run(self, fn):
        if self._busy:
            return
        self._busy = True
        self.btn.configure(state="disabled", text="Trabajando...")
        self.progress.set(0)

        def work():
            try:
                fn()
                self._q.put(("progress", 1.0))
            except Exception as ex:
                self.log(f"FALLO: {ex}")
            finally:
                self._q.put(("done", None))
        threading.Thread(target=work, daemon=True).start()

    def prog(self, done, total):
        self._q.put(("progress", done / max(1, total)))

    def poll(self):
        try:
            while True:
                kind, val = self._q.get_nowait()
                if kind == "log":
                    self.log_box.configure(state="normal")
                    low = val.lstrip().lower()
                    tag = ("err" if low.startswith(("[error", "fallo", "error")) else
                           "warn" if low.startswith(("[aviso", "aviso")) else
                           "ok" if low.startswith(("listo", "ok")) else None)
                    try:
                        self.log_box._textbox.insert("end", val + "\n", tag) if tag else self.log_box.insert("end", val + "\n")
                    except Exception:
                        self.log_box.insert("end", val + "\n")
                    self.log_box.see("end")
                    self.log_box.configure(state="disabled")
                elif kind == "progress":
                    self.progress.set(val)
                elif kind == "done":
                    self._busy = False
                    self.btn.configure(state="normal", text=self.btn_text)
                else:
                    self.on_msg(kind, val)
        except queue.Empty:
            pass

    def on_msg(self, kind, val):
        pass

    def rewrap(self, width):
        for lbl in self._wrap_labels:
            lbl.configure(wraplength=width)


class ExtractPanel(Panel):
    def __init__(self, master, app):
        super().__init__(master, app)
        self.out_var = tk.StringVar()
        self.wavs_only = tk.BooleanVar(value=False)
        self.title("Extraer", "Vuelca los audios de un idioma. La carpeta interna 'english' se llama como el idioma "
                              "elegido (spanish, french...), asi no se mezclan idiomas.")
        self.folder("Carpeta del juego (base)", app.game_var, on_pick=app.on_game_picked)
        self.widget(ctk.CTkLabel(self.body, text="Idioma", anchor="w"), pady=(10, 0))
        self.widget(app.make_lang_menu(self.body))
        self.folder("Carpeta de salida", self.out_var)
        self.widget(ctk.CTkCheckBox(self.body, text="Solo WAVs (borra el volcado crudo)", variable=self.wavs_only),
                    pady=(10, 0))
        self.action("Extraer", self.start)

    def start(self):
        game, out, lang = self.app.game_var.get(), self.out_var.get(), self.app.lang_code()
        if not (game and out):
            return messagebox.showwarning("Falta información", "Elige la carpeta del juego y la de salida.")
        self.run(lambda: tew_core.extract_game(game, out, lang, wavs_only=self.wavs_only.get(),
                                               log=self.log, progress=self.prog))


class ImportPanel(Panel):
    def __init__(self, master, app):
        super().__init__(master, app)
        self.mods_var = tk.StringVar()
        self.out_var = tk.StringVar()
        self.mode = tk.StringVar(value="nopad")
        self.keep_rate = tk.BooleanVar(value=True)
        self.keep_work = tk.BooleanVar(value=True)
        self.rows = []          # resultado de la búsqueda (capítulos donde aparecen tus audios)
        self.chap_vars = {}     # capítulo -> BooleanVar (casilla)
        self.title("Importar", "Pon tus audios (.wav, el nombre del archivo = nombre del audio original) y se "
                               "reconstruyen los .streamed. Funciona con cualquier subcarpeta.")
        self.folder("Carpeta del juego (base)", app.game_var, on_pick=app.on_game_picked)
        self.widget(ctk.CTkLabel(self.body, text="Idioma", anchor="w"), pady=(10, 0))
        self.widget(app.make_lang_menu(self.body))
        self.folder("Carpeta con tus audios", self.mods_var)
        self.folder("Carpeta de salida", self.out_var)

        # --- búsqueda por capítulo ---
        self.widget(ctk.CTkLabel(self.body, text="Capítulos donde aparecen tus audios", anchor="w",
                                 font=style.body_font(13, "bold")), pady=(14, 0))
        self.note("Pulsa Buscar: se revisan los bancos .streamed del juego. Los capítulos donde no aparece ninguno "
                  "de tus audios quedan fuera; en los demas puedes elegir uno por uno.", pad=(0, 2))
        self.find_btn = self.widget(ctk.CTkButton(self.body, text="Buscar en capítulos", command=self.start_find),
                                    sticky="ew")
        self.find_bar = self.widget(ctk.CTkProgressBar(self.body), pady=4, sticky="ew")
        self.find_bar.set(0)
        self.find_status = self.note("", pad=(0, 0))
        self.list_frame = ctk.CTkFrame(self.body, fg_color="transparent")
        self.widget(self.list_frame, sticky="ew", pady=(2, 0))
        self.list_frame.grid_columnconfigure(0, weight=1)

        self.widget(ctk.CTkRadioButton(self.body, variable=self.mode, value="nopad",
                                       text="SIN padding: duración libre (repack + .bsnd nuevos)"), pady=(14, 0))
        self.widget(ctk.CTkRadioButton(self.body, variable=self.mode, value="pad",
                                       text="CON padding: mismo tamaño, parche en el lugar (rápido)"), pady=(4, 0))
        self.note("Con padding el audio debe entrar en el hueco original (el sobrante se rellena con ceros); "
                  "se usa el sample rate original y no se toca ningún .bsnd. Sin padding, el .bsnd se actualiza "
                  "en el .tangoresource de cada capítulo (se busca solo).", pad=(2, 0))
        self.widget(ctk.CTkCheckBox(self.body, variable=self.keep_rate,
                                    text="Sin padding: conservar mi sample rate si es mayor al original"), pady=(8, 0))
        self.widget(ctk.CTkCheckBox(self.body, variable=self.keep_work,
                                    text="Conservar la carpeta _work (.msadpcm y .bsnd generados)"), pady=(4, 0))
        self.action("Importar", self.start)

    # ----- búsqueda -----
    def _check_inputs(self, need_out=False):
        game, mods, out = self.app.game_var.get(), self.mods_var.get(), self.out_var.get()
        if not (game and mods) or (need_out and not out):
            messagebox.showwarning("Falta información", "Completa las carpetas del juego, de tus audios y la de salida."
                                   if need_out else "Elige la carpeta del juego y la de tus audios.")
            return None
        return game, mods, out

    def start_find(self):
        vals = self._check_inputs()
        if not vals or self._busy:
            return
        game, mods, _ = vals
        lang = self.app.lang_code()
        self._busy = True
        self.find_btn.configure(state="disabled", text="Buscando...")
        self.find_bar.set(0)
        self.find_status.configure(text="Buscando...")
        for w in self.list_frame.winfo_children():
            w.destroy()
        self.chap_vars = {}

        def cb(done, total, label, found):
            self._q.put(("find_progress", (done, total, label, found)))

        def work():
            try:
                rows = tew_core.find_in_chapters(game, mods, lang, progress=cb)
                self._q.put(("find_done", rows))
            except Exception as ex:
                self._q.put(("find_error", str(ex)))
        threading.Thread(target=work, daemon=True).start()

    def on_msg(self, kind, val):
        if kind == "find_progress":
            done, total, label, found = val
            self.find_bar.set(done / max(1, total))
            mark = f"aparece ({found} audio(s))" if found else "no aparece, fuera"
            self.find_status.configure(text=f"[{done}/{total}] {label}: {mark}")
        elif kind == "find_done":
            self._busy = False
            self.find_btn.configure(state="normal", text="Buscar en capítulos")
            self.rows = val
            self.find_bar.set(1)
            by_chap = {}
            for r in val:
                by_chap.setdefault(r["chapter"], []).append(r)
            if not by_chap:
                self.find_status.configure(text="Ninguno de tus audios aparece en los bancos de esta carpeta/idioma.")
                return
            self.find_status.configure(
                text=f"Aparecen en {len(by_chap)} capítulo(s). Desmarca los que NO quieras modificar.")
            for i, (chap, rs) in enumerate(by_chap.items()):
                n = len({k for r in rs for k in r["hits"]})
                files = ", ".join(os.path.basename(r["streamed"]) for r in rs)
                tre = "con .tangoresource" if rs[0]["tango"] else "SIN .tangoresource"
                var = tk.BooleanVar(value=True)
                self.chap_vars[chap] = var
                ctk.CTkCheckBox(self.list_frame, variable=var,
                                text=f"{rs[0]['display']}  -  {n} audio(s)  -  {files}  ({tre})"
                                ).grid(row=i, column=0, sticky="w", pady=2)
        elif kind == "find_error":
            self._busy = False
            self.find_btn.configure(state="normal", text="Buscar en capítulos")
            self.find_status.configure(text=f"Error: {val}")

    # ----- importar -----
    def start(self):
        vals = self._check_inputs(need_out=True)
        if not vals:
            return
        game, mods, out = vals
        lang = self.app.lang_code()
        if mod_builder.load_languages().get(lang, {}).get("section") is None:
            return messagebox.showwarning("Idioma sin mapear", f"El idioma '{lang}' no tiene sección de .bsnd en languages.json.")
        if os.path.normcase(os.path.abspath(out)) == os.path.normcase(os.path.abspath(game)):
            return messagebox.showwarning("Salida", "La salida no puede ser la carpeta del juego.")
        chapters = None
        locations = None
        if self.chap_vars:      # ya se busco: se respeta la seleccion (los desmarcados quedan fuera)
            chapters = {c for c, v in self.chap_vars.items() if v.get()}
            locations = self.rows
            if not chapters:
                return messagebox.showwarning("Sin capítulos", "Marca al menos un capítulo.")

        def job():
            tew_core.import_mods(game, mods, out, lang, padding=self.mode.get() == "pad",
                                 keep_rate=self.keep_rate.get(), log=self.log, progress=self.prog,
                                 chapters=chapters, locations=locations, keep_work=self.keep_work.get())
            self.log("Copia los archivos de la salida a la carpeta del juego (haz un respaldo antes).")
        self.run(job)


class BatchPanel(Panel):
    def __init__(self, master, app):
        super().__init__(master, app)
        self.in_var = tk.StringVar()
        self.out_var = tk.StringVar()
        self.force_rate = tk.BooleanVar(value=False)
        self.title("Batch", "Convierte tus WAVs al formato exacto del original (MS-ADPCM) y crea los .bsnd.")
        self.folder("Carpeta con tus WAVs", self.in_var)
        self.folder("Carpeta de salida", self.out_var)
        self.widget(ctk.CTkCheckBox(self.body, variable=self.force_rate,
                                    text="Reconvertir al sample rate original"), pady=(12, 0))
        self.note("Desmarcado: si tu audio tiene mas sample rate que el original (ej. 48000) se conserva.", pad=(0, 0))
        self.action("Convertir", self.start)

    def start(self):
        src, out = self.in_var.get(), self.out_var.get()
        if not (src and out):
            return messagebox.showwarning("Falta información", "Elige la carpeta de WAVs y la de salida.")
        self.run(lambda: tew_core.batch(src, out, keep_rate=not self.force_rate.get(),
                                        log=self.log, progress=self.prog))


class ModApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("The Evil Within - Audio Manager")
        self.geometry("920x720")
        self.minsize(560, 460)
        self.game_var = tk.StringVar()
        self.lang_var = tk.StringVar(value="en - English")
        self._lang_menus = []
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # ---- cabecera: logo Mobius + titulo en la fuente del juego + filo rojo
        header = ctk.CTkFrame(self, corner_radius=0, fg_color=style.PAL["panel"])
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(2, weight=1)
        logo = style.logo_image(46)
        if logo:
            ctk.CTkLabel(header, text="", image=logo).grid(row=0, column=0, rowspan=2, padx=(14, 8), pady=8)
        ctk.CTkLabel(header, text="The Evil Within", font=style.title_font(34), anchor="w",
                     text_color=style.PAL["text"]).grid(row=0, column=1, sticky="sw", pady=(8, 0))
        ctk.CTkLabel(header, text="Audio Manager  \u00b7  extraer, importar y convertir", anchor="w",
                     font=style.body_font(12), text_color=style.PAL["blood_hover"]
                     ).grid(row=1, column=1, sticky="nw", pady=(0, 8))
        ctk.CTkFrame(self, height=2, corner_radius=0, fg_color=style.PAL["blood"]).grid(row=0, column=0, sticky="sew")

        self.tabs = ctk.CTkTabview(self, fg_color=style.PAL["bg"],
                                   segmented_button_fg_color=style.PAL["panel"])
        self.tabs.grid(row=1, column=0, sticky="nsew", padx=8, pady=(8, 4))
        try:
            self.tabs._segmented_button.configure(font=style.body_font(14, "bold"))
        except Exception:
            pass
        self.panels = []
        for name, cls in (("Extraer", ExtractPanel), ("Importar", ImportPanel), ("Batch", BatchPanel)):
            tab = self.tabs.add(name)
            tab.grid_columnconfigure(0, weight=1)
            tab.grid_rowconfigure(0, weight=1)
            p = cls(tab, self)
            p.grid(row=0, column=0, sticky="nsew")
            self.panels.append(p)
        ctk.CTkButton(self, text="Modo avanzado (interfaz clásica)", fg_color=style.PAL["surface2"],
                      hover_color=style.PAL["surface"], border_color=style.PAL["line"], height=26,
                      command=self._advanced).grid(row=2, column=0, sticky="e", padx=10, pady=(0, 8))
        self.bind("<Configure>", self._on_resize)
        self.after(100, self._poll)

    # ----- idioma compartido entre pestañas -----
    def make_lang_menu(self, parent):
        m = ctk.CTkOptionMenu(parent, variable=self.lang_var, values=self._lang_values())
        self._lang_menus.append(m)
        return m

    def _lang_values(self, found=None):
        cfg = mod_builder.load_languages()
        codes = sorted(found, key=lambda c: (c != "en", c)) if found else list(cfg)
        out = []
        for c in codes:
            nombre = cfg.get(c, {}).get("nombre", c)
            sin = "" if cfg.get(c, {}).get("section") is not None or c not in cfg else "  (sección .bsnd sin mapear)"
            out.append(f"{c} - {nombre}{sin}")
        return out or ["en - English"]

    def lang_code(self):
        return self.lang_var.get().split(" - ")[0].strip()

    def on_game_picked(self, path):
        _, langs = mod_builder.scan_game(path)
        vals = self._lang_values(langs)
        for m in self._lang_menus:
            m.configure(values=vals)
        self.lang_var.set(vals[0])

    # ----- ventana -----
    def _on_resize(self, event=None):
        w = max(300, self.winfo_width() - 90)
        for p in self.panels:
            p.rewrap(w)

    def _poll(self):
        for p in self.panels:
            p.poll()
        self.after(100, self._poll)

    def _advanced(self):
        self.destroy()
        import gui_app
        gui_app.main_classic()


def main():
    import multiprocessing
    multiprocessing.freeze_support()
    style.load_font()
    style.apply_theme()
    app = ModApp()
    style.apply_cursor(app)
    try:
        app.mainloop()
    finally:
        style.unload_font()


if __name__ == "__main__":
    main()
