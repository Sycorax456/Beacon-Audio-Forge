# The Evil Within 1 - PC Audio Manager (edicion Tkinter, independiente)

## Que cambio respecto a la version pywebview

La version anterior (`webview_app.py` + `frontend.html`) dibujaba la interfaz
con **pywebview**, que en Windows usa el **WebView2 Runtime** (el motor de
Edge Chromium) para renderizar. Si esa DLL no estaba instalada en la PC del
usuario final, la app no arrancaba.

Esta version reemplaza toda la interfaz por **Tkinter puro**, que viene
incluido con la instalacion estandar de Python (y por lo tanto con el .exe
que arma PyInstaller). Resultado: **cero dependencias externas** — el .exe
corre en cualquier Windows 10/11 sin instalar nada mas, ni WebView2 ni
ningun navegador.

La logica de negocio (extraccion, patcheo, TangoResource Editor, batch
convert, auto-mapeo de carpetas moddeadas) es la misma de siempre, portada
1:1 desde `webview_app.py` — solo cambio la capa de interfaz.

## Que hay en este ZIP

    gui_app.py               <- NUEVO entry point (reemplaza a webview_app.py), interfaz 100% Tkinter
    tangoresource.py         <- motor de la pestaña "TangoResource Editor" (sin cambios)
    batch_convert.py         <- sin cambios
    msadpcm_tango.py         <- encoder (sin cambios)
    TEW_AudioManager.spec    <- config de PyInstaller, actualizada (apunta a gui_app.py, sin pywebview)
    requirements.txt         <- actualizado (sin pywebview)
    assets/logo_mobius.png   <- el logo (se muestra en el header si esta presente)

Ya tenés en tu carpeta (NO están en este zip, se reutilizan tal cual):
    tango_extractor.py, audio_injector.py, tango_container.py, auto_encoder.py

`frontend.html` y `webview_app.py` ya NO se usan — podés borrarlos o
dejarlos de lado, no hacen falta para esta version.

## 1. Probar sin compilar (recomendado primero)

```
pip install -r requirements.txt
python app.py          # interfaz nueva "Crear mod" (CustomTkinter)
python gui_app.py      # tambien abre la nueva; con --classic abre la de pestañas
```

Tkinter viene incluido con Python en Windows (no hace falta instalarlo
aparte). En Linux, si te falta, se instala con el paquete del sistema
`python3-tk` (no es necesario en Windows).

Si la ventana abre y las 4 pestañas cargan bien, seguí al paso 2.

## 2. Compilar el .exe

```
pip install pyinstaller
pyinstaller TEW_AudioManager.spec
```

Te va a quedar en `dist/TEW_AudioManager/TEW_AudioManager.exe`.

## 3. Antes de repartirlo / usarlo

Copiá A MANO adentro de `dist/TEW_AudioManager/` (al lado del .exe):
  - tu carpeta `manifest/` (los .json de diálogos)
  - tu carpeta `ffmpeg/` con `ffmpeg.exe` adentro (si `auto_encoder.py` lo necesita)

La carpeta `converted/` se crea sola la primera vez que usás Batch Dialogue Convert.

## 4. Independencia total (ya no hay nada que configurar)

Con la version pywebview había que descargar aparte el instalador offline
de WebView2 "por las dudas". Con Tkinter eso desaparece: no hay ningun
componente de Windows ni de red del que depender. El .exe que te deja
PyInstaller es autocontenido.

`ffmpeg` sigue siendo la única dependencia externa opcional — si tu
`auto_encoder.py` lo usa para el Auto-Encode desde BSND, seguí metiéndolo
físicamente en `dist/TEW_AudioManager/ffmpeg/ffmpeg.exe` (build estático) para
que tampoco necesite salir a buscarlo.

## Diferencias visuales respecto a la version web

La interfaz Tkinter respeta la misma paleta oscura/roja y la misma
distribución de 4 pestañas, pero es más simple que el HTML original:

  - No tiene selector de idioma (en/ru/es) — quedó solo en español. Si lo
    necesitás, es un agregado chico (un diccionario de textos + reconstruir
    los labels), avisame y lo sumo.
  - La forma de onda se dibuja con un `Canvas` de Tkinter en vez de HTML5
    canvas — mismo cálculo de picos en Python, mismo click-to-seek.
  - Los popups de confirmación (Patch In-Place, Reempaquetar) usan los
    diálogos nativos de Tkinter en vez de `confirm()` del navegador.

## Fix aplicado a batch_convert.py (Batch Dialogue Convert)

`load_manifests()` esperaba que cada `.json` fuera un diccionario plano
`{nombre_wav: {specs...}}`, pero los manifests reales que genera tu
`wav_manifest.py` tienen otra forma: metadata arriba (`source_file`,
`matched_folder`, `wav_count`) y la lista real de WAVs adentro de la clave
`"wavs"`. Con la estructura real, el código viejo directamente explotaba
(`AttributeError: 'str' object has no attribute 'get'`) apenas intentabas
cargar manifests en la pestaña 4.

Ya está corregido: ahora lee los WAVs desde `manifest["wavs"]`, y usa
`matched_folder` (ej. `"01 - An Emergency Call"`) como nombre de capítulo
para la carpeta de salida. El resto del pipeline (`convert_one`, `process`,
el reporte de matches/glitches) no se tocó, no hacía falta.

## Sobre los manifests con "_en"

Si generaste tus manifests con el nombre del capítulo sin `_en` (ej.
`an_emergency_call.json` con `"source_file": "an_emergency_call.streamed"`),
corregilos antes de usarlos: renombrá el archivo a `an_emergency_call_en.json`
y el campo `source_file`/`source_relative_path` a `..._en.streamed`, para
que quede claro que es el streamed en inglés y no el streamed a secas.

Sí se conservan, portados a como los maneja Windows nativamente (no vía CSS):

  - **Fuente** `The_Evil_Within.ttf`: se carga como fuente "privada" del
    proceso con la API de Windows (`AddFontResourceEx`), así no hace falta
    instalarla en el sistema del usuario. Se usa en el título del header,
    igual que en el `frontend.html` original. Solo funciona en Windows — en
    otro SO cae en Segoe UI sin romper nada.
  - **Cursor** `assets/cursor_arrow.cur`: es el mismo `cursor_arrow.png`
    convertido a formato `.cur` de Windows (con el hotspot en 2,2, igual que
    el CSS original `cursor:url(...) 2 2, auto`), aplicado a toda la ventana.
    También solo aplica en Windows.

Si compilás y el título sigue viéndose con la fuente del sistema, o el
cursor no cambia, es casi seguro que estás corriendo en una máquina que no
es Windows (ahí ambas cosas se ignoran a propósito) — avisame si te pasa
estando en Windows.

## Notas finales

- **Patch In-Place** pide confirmación antes de tocar tu archivo original (modifica in-place).
- Si el antivirus marca el .exe como sospechoso (común con PyInstaller, falso
  positivo), es por el empaquetado, no por el código.
- Si algo no anda bien, avisame el error exacto del log y lo ajusto.


## .bsnd integrados / creados desde cero (v2)

- `bsnd_db.bin` trae 9609 .bsnd (0.zip + carpeta `sound` de An Emergency Call; si un archivo esta en ambos gana el de Emergency Call). Se lee con `bsnd_db.py`.
- Al convertir en lote (pestaña Batch) se genera siempre un .bsnd nuevo con el tamaño, la cantidad de samples y (si cambia) el sample rate del audio nuevo, en `<capitulo>/generated/sound/.../<nombre>_msadpcm.bsnd`. Orden de busqueda: carpeta propia (opcional) -> base integrada -> construido desde cero (`bsnd_tools.build_from_scratch`).
- Voces (`voice_talk`, version 6): 6 secciones; el ingles es la 1 y es la unica que se parchea.
- PyInstaller: `--add-data "bsnd_db.bin;."`


## Revamp v4: "Crear mod" (app.py) e idiomas

- Ejecuta `python app.py` (CustomTkinter, con scroll y ventana redimensionable). Flujo: carpeta del juego -> idioma -> carpeta de WAVs -> salida -> **Crear mod**. Deja en la salida los `.streamed` y `.tangoresource` reconstruidos para copiarlos al juego (haz respaldo antes). El modo con pestañas sigue en "Modo avanzado" (`python gui_app.py`).
- Los `.bsnd` se leen del `.tangoresource` de TU juego; si no estan, base integrada; si tampoco, se crean desde cero. Sin tangoresource en la carpeta, los .bsnd salen sueltos en `_bsnd_sueltos/`.
- Una voz repetida en varios capitulos (ej. `action_shove_01`) se reemplaza en todos los `.streamed` que existan en tu carpeta.
- Idiomas: `<capitulo>_<idioma>.streamed`. Las rutas internas dicen siempre `voice_talk/english/...` aunque sea otro idioma. La seccion del `.bsnd` de cada idioma esta en `languages.json`: **en = 1, es = 5** (verificados); fr/de/it/ja... sin mapear todavia (secciones 0, 2, 3 y 4 son los otros idiomas, falta saber cual es cual).
- La extraccion en masa separa los idiomas distintos de ingles en carpetas `<Capitulo> [es]`.
- Pendiente de probar con un juego real: el reemplazo en el .tangoresource (solo probe el .streamed).


## v6: interfaz de 3 pestañas e idiomas completos

- `python app.py` (o `python gui_app.py`): pestañas **Extraer / Importar / Batch**, con scroll y ventana redimensionable. `python gui_app.py --classic` abre la interfaz antigua.
- **Extraer**: eliges idioma y la carpeta interna `english` sale como `spanish`, `french`, `german`, `italian`... (el `<cap>.streamed` general y el `<cap>_<idioma>.streamed` se juntan en la carpeta del capitulo). Ya no deja carpetas `_extracted` en la carpeta del juego.
- **Importar**: CON padding = mismo tamaño, parche en el lugar (solo `.streamed`, el audio debe entrar en el hueco original); SIN padding = repack con duracion libre y `.bsnd` nuevos (+ `.tangoresource` si esta en la carpeta).
- Secciones de `.bsnd` por idioma (`languages.json`, verificadas con `ulterior_motives_<idioma>.streamed`): en=1, fr=2, it=3, de=4, es=5. La seccion 0 es el idioma que falta (probablemente japones, sin confirmar).
- Los WAV extraidos ahora usan el formato de la seccion del idioma (antes tomaban siempre el de la ultima seccion).
- Nuevos modulos: `tew_core.py` (extraer/importar/batch sin GUI), `chapters.py`, `bsnd_tools.py`, `bsnd_db.py`, `mod_builder.py`.


## v7: buscar por capitulo y _work con .msadpcm

- Importar > **Buscar en capitulos**: revisa los bancos `.streamed` reales de tu carpeta (los generales y los del idioma elegido) con una barra que indica, banco por banco, si aparece alguno de tus audios o no. Los capitulos sin coincidencias quedan fuera; en los demas eliges uno por uno con casillas. Si no buscas antes, Importar busca solo y aplica a todos.
- Para cada capitulo se busca solo su `.tangoresource` y se actualiza ahi el `.bsnd` (seccion del idioma). Sin `.tangoresource`, los `.bsnd` salen sueltos en `_bsnd_sueltos/`.
- `_work/<capitulo>/compressed/.../<audio>.msadpcm` (antes era un WAV) y `_work/<capitulo>/generated/.../<audio>_msadpcm.bsnd`. Se conserva por defecto (casilla "Conservar la carpeta _work").
- Las rutas de destino salen de las entradas reales del banco, ya no dependen del manifest; un audio que no este en ningun manifest funciona si su `.bsnd` se encuentra en el tangoresource o en la base integrada.
- API: `tew_core.find_in_chapters(...)` y `tew_core.import_mods(..., chapters=..., locations=..., keep_work=...)`.


## v8: rapidez y estilo The Evil Within

- **Conversion ~25x mas rapida.** El codificador MS-ADPCM estaba escrito muestra por muestra (4,3 s por cada 10 s de audio). Ahora esta vectorizado con numpy (un minuto de audio estereo: de ~52 s a ~2 s), el chequeo de glitches tambien, y al importar varios audios se reparten entre los nucleos del procesador.
- **Calidad: se corrigio un error del codificador.** `_best_predictor_for_channel` guardaba `init_idelta` donde despues comparaba el error, asi que casi siempre elegia el predictor 0. Ahora elige el mejor de los 7 (el audio original del juego usa los 7). Medido: +1,4 a +8,8 dB de SNR segun el tipo de señal. `encode_ms_adpcm_multich_slow` conserva la version original como referencia; los bytes de salida ya no son identicos a los de versiones anteriores (son mejores).
- **Estilo**: `tew_style.py` (paleta oscura con rojo sangre, fuente The_Evil_Within.ttf en titulos —solo A-Z, a-z, 0-9 y - :, sin acentos—, logo Mobius, tema generado a partir del 'blue' de CustomTkinter).
- **Cursor**: `make_cursor.py` regenera `assets/cursor_arrow.cur` — flecha fina (relacion 0,66) en lienzo cuadrado con 3 tamaños (32/48/64) para que Windows no la estire. El anterior era 30x45 con la cabeza demasiado ancha.
- Requiere `pillow` (logo y cursor).
