"""
tew_style.py - identidad visual "The Evil Within" para la interfaz CustomTkinter.

  * paleta oscura (negro azulado, hueso, rojo sangre)
  * fuente The_Evil_Within.ttf para los titulos (solo trae A-Z, a-z, 0-9 y - : ; sin acentos ni ñ,
    por eso se usa unicamente en titulos cortos sin tildes)
  * logo Mobius en la cabecera
  * cursor propio (assets/cursor_arrow.cur) en Windows
  * tema CustomTkinter generado a partir del 'blue' de la libreria con los colores de arriba
"""
import json
import os
import sys
import tempfile
import tkinter as tk

import customtkinter as ctk

HERE = os.path.dirname(os.path.abspath(__file__))

PAL = {
    "bg": "#0b0a0d",          # fondo
    "panel": "#131216",       # paneles
    "surface": "#1a191f",     # campos, botones secundarios
    "surface2": "#232129",
    "line": "#2c2a33",        # bordes finos
    "text": "#e4ded8",        # hueso
    "dim": "#8d8892",
    "blood": "#8a0f22",       # rojo sangre (acciones)
    "blood_hover": "#b3162b",
    "blood_deep": "#4a0812",
    "ok": "#5aa779",
    "warn": "#c98a2b",
    "err": "#e0475b",
}

FONT_FILE = os.path.join("assets", "fonts", "The_Evil_Within.ttf")
FONT_FAMILY = "The Evil Within"
_FR_PRIVATE = 0x10
_font_loaded = False
_font_path = None


def res_path(rel):
    """Ruta de un recurso: junto al script, o dentro del paquete PyInstaller (_MEIPASS)."""
    for base in (getattr(sys, "_MEIPASS", None), HERE, os.getcwd()):
        if base:
            p = os.path.join(base, rel)
            if os.path.exists(p):
                return p
    return os.path.join(HERE, rel)


def load_font():
    """Registra el .ttf solo para este proceso (Windows). Devuelve True si quedo disponible."""
    global _font_loaded, _font_path
    if _font_loaded or sys.platform != "win32":
        return _font_loaded
    try:
        import ctypes
        _font_path = res_path(FONT_FILE)
        _font_loaded = bool(ctypes.windll.gdi32.AddFontResourceExW(_font_path, _FR_PRIVATE, 0))
    except Exception:
        _font_loaded = False
    return _font_loaded


def unload_font():
    if _font_loaded and _font_path and sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.gdi32.RemoveFontResourceExW(_font_path, _FR_PRIVATE, 0)
        except Exception:
            pass


# ----------------------------------------------------------------- fuentes
def title_font(size=28):
    if _font_loaded:
        return ctk.CTkFont(family=FONT_FAMILY, size=size)
    return ctk.CTkFont(size=size, weight="bold")


def body_font(size=13, weight="normal"):
    return ctk.CTkFont(size=size, weight=weight)


def mono_font(size=12):
    return ctk.CTkFont(family="Consolas" if sys.platform == "win32" else "Courier", size=size)


# ----------------------------------------------------------------- tema
def _pair(c):
    return [c, c]


def _overrides():
    p = PAL
    return {
        "CTk": {"fg_color": _pair(p["bg"])},
        "CTkToplevel": {"fg_color": _pair(p["bg"])},
        "CTkFrame": {"corner_radius": 3, "border_width": 0, "fg_color": _pair(p["panel"]),
                     "top_fg_color": _pair(p["surface"]), "border_color": _pair(p["line"])},
        "CTkButton": {"corner_radius": 3, "border_width": 1, "fg_color": _pair(p["blood"]),
                      "hover_color": _pair(p["blood_hover"]), "border_color": _pair(p["blood_deep"]),
                      "text_color": _pair(p["text"]), "text_color_disabled": _pair(p["dim"])},
        "CTkLabel": {"text_color": _pair(p["text"])},
        "CTkEntry": {"corner_radius": 3, "border_width": 1, "fg_color": _pair(p["surface"]),
                     "border_color": _pair(p["line"]), "text_color": _pair(p["text"]),
                     "placeholder_text_color": _pair(p["dim"])},
        "CTkCheckBox": {"corner_radius": 2, "border_width": 2, "fg_color": _pair(p["blood"]),
                        "border_color": _pair(p["line"]), "hover_color": _pair(p["blood_hover"]),
                        "checkmark_color": _pair(p["text"]), "text_color": _pair(p["text"]),
                        "text_color_disabled": _pair(p["dim"])},
        "CTkRadioButton": {"fg_color": _pair(p["blood"]), "border_color": _pair(p["line"]),
                           "hover_color": _pair(p["blood_hover"]), "text_color": _pair(p["text"]),
                           "text_color_disabled": _pair(p["dim"])},
        "CTkProgressBar": {"corner_radius": 1, "fg_color": _pair(p["surface2"]),
                           "progress_color": _pair(p["blood_hover"]), "border_color": _pair(p["line"])},
        "CTkOptionMenu": {"corner_radius": 3, "fg_color": _pair(p["surface"]),
                          "button_color": _pair(p["blood"]), "button_hover_color": _pair(p["blood_hover"]),
                          "text_color": _pair(p["text"]), "text_color_disabled": _pair(p["dim"])},
        "CTkSegmentedButton": {"corner_radius": 3, "border_width": 0, "fg_color": _pair(p["panel"]),
                               "selected_color": _pair(p["blood"]), "selected_hover_color": _pair(p["blood_hover"]),
                               "unselected_color": _pair(p["surface"]), "unselected_hover_color": _pair(p["surface2"]),
                               "text_color": _pair(p["text"]), "text_color_disabled": _pair(p["dim"])},
        "CTkTextbox": {"corner_radius": 3, "border_width": 1, "fg_color": _pair("#0e0d11"),
                       "border_color": _pair(p["line"]), "text_color": _pair(p["text"]),
                       "scrollbar_button_color": _pair(p["blood_deep"]),
                       "scrollbar_button_hover_color": _pair(p["blood"])},
        "CTkScrollbar": {"corner_radius": 2, "border_spacing": 3, "fg_color": "transparent",
                         "button_color": _pair(p["blood_deep"]), "button_hover_color": _pair(p["blood"])},
        "CTkScrollableFrame": {"label_fg_color": _pair(p["surface"])},
        "DropdownMenu": {"fg_color": _pair(p["surface"]), "hover_color": _pair(p["blood_deep"]),
                         "text_color": _pair(p["text"])},
    }


def apply_theme():
    """Genera el tema (blue de la libreria + colores TEW) y lo activa. Si algo falla, usa 'blue'."""
    ctk.set_appearance_mode("dark")
    try:
        base_path = os.path.join(os.path.dirname(ctk.__file__), "assets", "themes", "blue.json")
        with open(base_path, encoding="utf-8") as f:
            theme = json.load(f)
        for widget, values in _overrides().items():
            theme.setdefault(widget, {}).update(values)
        if sys.platform == "win32":
            theme.setdefault("CTkFont", {}).setdefault("Windows", {})["family"] = "Segoe UI"
        tmp = os.path.join(tempfile.gettempdir(), "tew_audio_manager_theme.json")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(theme, f)
        ctk.set_default_color_theme(tmp)
        return True
    except Exception:
        ctk.set_default_color_theme("blue")
        return False


# ----------------------------------------------------------------- cursor
def apply_cursor(root):
    """Cursor propio en Windows (los .cur no existen en otros sistemas). Sin cursor propio, no hace nada."""
    if sys.platform != "win32":
        return False
    path = res_path(os.path.join("assets", "cursor_arrow.cur"))
    if not os.path.isfile(path):
        return False
    try:
        safe = path.replace("\\", "/").replace(" ", "\\ ")
        tk.Tk.configure(root, cursor="@" + safe)     # se evita el configure de CTk (no admite 'cursor')
        return True
    except Exception:
        return False


def logo_image(height=44):
    """CTkImage con el logo Mobius (necesita Pillow); None si no se puede cargar."""
    try:
        from PIL import Image
        img = Image.open(res_path(os.path.join("assets", "logo_mobius.png"))).convert("RGBA")
        w = int(img.width * height / img.height)
        return ctk.CTkImage(light_image=img, dark_image=img, size=(w, height))
    except Exception:
        return None
