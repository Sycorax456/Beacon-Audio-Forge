# -*- mode: python ; coding: utf-8 -*-
# Build: pyinstaller TEW_AudioManager.spec
#
# Genera dist/TEW_AudioManager/TEW_AudioManager.exe (modo --onedir: arranca mas
# rapido y da menos falsos positivos de antivirus que --onefile).
#
# Esta version usa Tkinter (incluido en Python) en vez de pywebview, asi que
# el .exe resultante NO depende del WebView2 Runtime de Windows ni de ningun
# navegador embebido: corre standalone en cualquier Windows 10/11.
#
# IMPORTANTE - despues de compilar, copiar A MANO junto al .exe (no se empaquetan):
#   (manifest/, bsnd_db.bin y languages.json ya van empaquetados)
#   - carpeta ffmpeg/ffmpeg.exe  (si auto_encoder.py lo necesita)
#   - la carpeta converted/ se crea sola en el primer uso
#
# assets/ SI se empaqueta automaticamente (datas, abajo). Ya no hace falta
# empaquetar frontend.html (no existe mas en esta version).

from PyInstaller.utils.hooks import collect_data_files

block_cipher = None

a = Analysis(
    ['app.py'],   # interfaz nueva (CustomTkinter); gui_app.py queda como modo avanzado
    pathex=[],
    binaries=[],
    datas=[
        ('assets', 'assets'),
        ('manifest', 'manifest'),          # un .json por capitulo
        ('bsnd_db.bin', '.'),              # .bsnd integrados
        ('languages.json', '.'),           # seccion del .bsnd por idioma
    ] + collect_data_files('customtkinter'),
    hiddenimports=[
        # Tkinter va con la instalacion estandar de Python en Windows;
        # PyInstaller lo detecta solo, pero se deja explicito por las dudas
        # de que tu maquina de build tenga una instalacion rara de Python.
        'customtkinter',
        'gui_app',
        'mod_builder',
        'tew_core',
        'tew_style',
        'chapters',
        'bsnd_tools',
        'bsnd_db',
        'tkinter',
        'tkinter.ttk',
        'tkinter.filedialog',
        'tkinter.messagebox',
        'soundfile',
        'sounddevice',
        'scipy.signal',
        'numpy',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='TEW_AudioManager',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,          # sin consola negra atras (app de ventana)
    icon=None,              # poner aca la ruta a un .ico si tenes uno
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='TEW_AudioManager',
)
