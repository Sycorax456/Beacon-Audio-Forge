"""
merge_manifests.py  -  un manifest por capitulo.

Antes cada capitulo tenia 2 .json (<cap>.json = ambiente/SFX del <cap>.streamed y
<cap>_en.json = dialogos del <cap>_en.streamed). Este script los fusiona en <cap>.json
(las claves no se pisan: se verifico que no hay colisiones) y agrega a cada entrada:
  "streamed_file":      "<cap>.streamed" o "<cap>_en.streamed"
  "tangoresource_file": "<cap>.tangoresource"
Los .json sin par (common, title, modelviewer...) se copian tal cual.

Uso:  python merge_manifests.py <carpeta_manifest_origen> <carpeta_destino>
"""
import json, os, sys


def merge(src, dst):
    os.makedirs(dst, exist_ok=True)
    names = {f[:-5] for f in os.listdir(src) if f.lower().endswith('.json')}
    done = set()
    report = []
    for name in sorted(names):
        base = name[:-3] if name.endswith('_en') and name[:-3] in names else name
        if base in done:
            continue
        done.add(base)
        merged = {}
        for part in (base, base + '_en'):
            if part not in names:
                continue
            with open(os.path.join(src, part + '.json'), encoding='utf-8') as f:
                data = json.load(f)
            for k, spec in data.items():
                if k in merged:
                    raise ValueError(f"Clave repetida '{k}' entre {base} y {base}_en")
                spec = dict(spec)
                spec.setdefault('streamed_file', part + '.streamed')
                spec.setdefault('tangoresource_file', base + '.tangoresource')
                merged[k] = spec
        with open(os.path.join(dst, base + '.json'), 'w', encoding='utf-8') as f:
            json.dump(merged, f, indent=1, ensure_ascii=False)
        report.append((base, len(merged)))
    return report


if __name__ == '__main__':
    if len(sys.argv) != 3:
        print(__doc__); sys.exit(1)
    for b, n in merge(sys.argv[1], sys.argv[2]):
        print(f"{b}.json  ({n} entradas)")
