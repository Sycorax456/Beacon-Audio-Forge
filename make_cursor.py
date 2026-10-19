"""
make_cursor.py - genera assets/cursor_arrow.cur (+ .png de referencia).

Flecha fina y proporcionada (relacion ancho/alto ~0.66, como el cursor de Windows) en un lienzo
CUADRADO (32/48/64 px: Windows elige el tamaño segun el DPI y asi no se estira), con borde
oscuro, filo rojo sangre y relleno hueso. El punto activo (hotspot) esta en la punta.

Uso: python make_cursor.py            (requiere Pillow)
"""
import os
import struct

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "assets")

BONE = (232, 226, 220, 255)
BLOOD = (150, 14, 34, 255)
DARK = (8, 7, 10, 255)

# poligono de la flecha en unidades (alto = 1.0), punta en (0, 0)
ARROW = [(0.00, 0.00), (0.00, 0.84), (0.21, 0.66), (0.37, 1.00), (0.52, 0.93), (0.36, 0.62), (0.64, 0.62)]
HEIGHT_FRAC = 0.70      # la flecha ocupa el 70 % del lienzo (en 32 px: ~22 px de alto, ~14 de ancho)
SS = 8                  # supermuestreo para suavizar los bordes


def render(size):
    big = size * SS
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    h = HEIGHT_FRAC * big
    pad = 1.6 * SS                                       # margen para que el borde no se corte
    pts = [(pad + x * h, pad + y * h) for x, y in ARROW]
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)

    def scaled(k):
        return [(cx + (x - cx) * k, cy + (y - cy) * k) for x, y in pts]

    d = ImageDraw.Draw(img)
    ring = pts + [pts[0]]
    d.line(ring, fill=DARK, width=int(2.6 * SS), joint="curve")       # contorno oscuro
    d.polygon(pts, fill=DARK)
    d.line(ring, fill=BLOOD, width=int(1.5 * SS), joint="curve")      # filo rojo
    d.polygon(scaled(0.86), fill=BONE)                                 # relleno hueso
    return img.resize((size, size), Image.LANCZOS), (round(pad / SS), round(pad / SS))


def dib(img):
    """BITMAPINFOHEADER (alto doble) + pixeles BGRA de abajo hacia arriba + mascara AND vacia."""
    w, h = img.size
    px = img.load()
    rows = bytearray()
    for y in range(h - 1, -1, -1):
        for x in range(w):
            r, g, b, a = px[x, y]
            rows += bytes((b, g, r, a))
    stride = ((w + 31) // 32) * 4
    mask = bytes(stride * h)
    head = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, len(rows) + len(mask), 0, 0, 0, 0)
    return head + bytes(rows) + mask


def main():
    sizes = (32, 48, 64)
    images = []
    for s in sizes:
        im, hot = render(s)
        images.append((s, im, hot, dib(im)))
    os.makedirs(OUT, exist_ok=True)
    data = struct.pack("<HHH", 0, 2, len(images))
    offset = 6 + 16 * len(images)
    body = b""
    for s, im, hot, blob in images:
        data += struct.pack("<BBBBHHII", s, s, 0, 0, hot[0], hot[1], len(blob), offset + len(body))
        body += blob
    with open(os.path.join(OUT, "cursor_arrow.cur"), "wb") as f:
        f.write(data + body)
    images[0][1].save(os.path.join(OUT, "cursor_arrow.png"))
    print("cursor_arrow.cur generado:", sizes, "hotspot", images[0][2])


if __name__ == "__main__":
    main()
