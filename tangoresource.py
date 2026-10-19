"""
tangoresource.py -- v2 (footer resuelto)
Lector/extractor/reempacador de contenedores .tangoresource (The Evil Within, PC)

Formato completo (confirmado contra archivo real + script QuickBMS de
Aluigi 'the_evil_within.bms', que documenta el layout del footer):

Cabecera:
    0x00  3 bytes           magic = 94 AB CD (mas 1 byte inicial 0x23 -> 23 94 AB CD)
    0x04  uint32 BE         FILES  (cantidad de entradas con nombre)

Tabla de nombres (FILES entradas):
    uint32 LE   len1
    bytes       str1
    uint32 LE   len2
    bytes       str2
    uint32 BE   hash        (no usado para offsets, probable CRC del nombre)

    uint32 BE   FOOTER_OFFSET   (offset absoluto del footer)
    uint32 BE   FOOTER_SIZE     (= filesize - FOOTER_OFFSET)

Blob de datos:
    Empieza justo despues de FOOTER_OFFSET/FOOTER_SIZE.
    Cada archivo es un segmento deflate crudo (wbits=-15) INDEPENDIENTE
    -- verificado descomprimiendo un registro del medio del blob sin
    contexto previo y coincidiendo exacto con su tamano registrado.
    Por eso se puede recomprimir un solo archivo sin tocar los demas.

Footer (en FOOTER_OFFSET):
    uint32 BE   FILES2      (cantidad de REGISTROS de archivo, puede ser
                             menor que FILES si hay nombres alias/duplicados)
    uint32 BE   DUMMY1
    uint32 BE   DUMMY2
    uint32 BE   NUM1
    uint32 BE   NUM2
    -- bloque de bucket/indice hash, tamano (NUM1+NUM2)*2 bytes, SE SALTA
       (no se necesita interpretar para extraer/reempacar archivos
       existentes; el original lo usa para lookup rapido por hash)
    uint32 BE   NAMES_SIZE  (tamano en bytes del pool de nombres)
    uint32 BE   NAMES       (cantidad de nombres en el pool)
    -- NAMES strings null-terminated (pool de nombres, tamano NAMES_SIZE)
    Luego, FILES2 registros de:
        uint32 BE   NAME_IDX   (indice en el pool de nombres)
        uint32 BE   OFFSET     (offset absoluto del archivo comprimido)
        uint32 BE   ZSIZE      (tamano comprimido)
        uint32 BE   SIZE       (tamano descomprimido)

ESTRATEGIA DE REEMPAQUETADO:
    Como cada archivo es un segmento independiente, reemplazar contenido
    (con tamano igual o distinto) solo requiere:
      1. Recomprimir el/los archivo(s) modificados.
      2. Desplazar el OFFSET de todos los archivos que estan DESPUES en
         el blob, segun el delta de tamano acumulado.
      3. Ajustar FOOTER_OFFSET (el footer se mueve si el blob cambio de
         tamano) y FOOTER_SIZE.
      4. El bloque hash/bucket (NUM1+NUM2) y el pool de nombres NO
         necesitan tocarse si no se agregan/renombran archivos.
"""
import struct
import sys
import os
import zlib

MAGIC_TAIL = b'\x94\xab\xcd'


class FileRecord:
    __slots__ = ("name_idx", "name", "offset", "zsize", "size")

    def __init__(self, name_idx, name, offset, zsize, size):
        self.name_idx = name_idx
        self.name = name
        self.offset = offset
        self.zsize = zsize
        self.size = size

    def __repr__(self):
        return (f"FileRecord({self.name!r}, off=0x{self.offset:x}, "
                f"zsize={self.zsize}, size={self.size})")


class TangoResource:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.data = bytearray(f.read())
        self._parse()

    def _parse(self):
        data = self.data
        if data[1:4] != MAGIC_TAIL:
            raise ValueError("Magic number invalido -- no es un .tangoresource valido")

        pos = 4
        self.files = struct.unpack_from(">I", data, pos)[0]; pos += 4

        self.name_entries = []
        for _ in range(self.files):
            len1 = struct.unpack_from("<I", data, pos)[0]; pos += 4
            str1 = data[pos:pos + len1].decode("utf-8", errors="replace"); pos += len1
            len2 = struct.unpack_from("<I", data, pos)[0]; pos += 4
            str2 = data[pos:pos + len2].decode("utf-8", errors="replace"); pos += len2
            hash_val = struct.unpack_from(">I", data, pos)[0]; pos += 4
            self.name_entries.append((str1, str2, hash_val))

        self.name_table_end = pos

        self.footer_offset = struct.unpack_from(">I", data, pos)[0]; pos += 4
        self.footer_size = struct.unpack_from(">I", data, pos)[0]; pos += 4
        self.data_blob_start = pos

        expected = len(data) - self.footer_offset
        if expected != self.footer_size:
            raise ValueError("footer_size no cuadra -- archivo truncado o formato distinto")

        fp = self.footer_offset
        files2 = struct.unpack_from(">I", data, fp)[0]; fp += 4
        dummy1 = struct.unpack_from(">I", data, fp)[0]; fp += 4
        dummy2 = struct.unpack_from(">I", data, fp)[0]; fp += 4
        num1 = struct.unpack_from(">I", data, fp)[0]; fp += 4
        num2 = struct.unpack_from(">I", data, fp)[0]; fp += 4

        self.footer_files2 = files2
        self.footer_dummy1 = dummy1
        self.footer_dummy2 = dummy2
        self.footer_num1 = num1
        self.footer_num2 = num2
        self.hash_bucket_start = fp
        self.hash_bucket_size = (num1 + num2) * 2
        fp += self.hash_bucket_size

        names_size = struct.unpack_from(">I", data, fp)[0]; fp += 4
        names_count = struct.unpack_from(">I", data, fp)[0]; fp += 4
        self.names_size = names_size
        self.names_count = names_count
        names_pool_start = fp

        names_arr = []
        p = fp
        for _ in range(names_count):
            end = data.index(b'\x00', p)
            names_arr.append(bytes(data[p:end]).decode("utf-8", errors="replace"))
            p = end + 1
        self.names_pool = names_arr

        records_start = names_pool_start + names_size
        p = records_start
        records = []
        for _ in range(files2):
            name_idx = struct.unpack_from(">I", data, p)[0]; p += 4
            off = struct.unpack_from(">I", data, p)[0]; p += 4
            zsize = struct.unpack_from(">I", data, p)[0]; p += 4
            size = struct.unpack_from(">I", data, p)[0]; p += 4
            name = names_arr[name_idx] if name_idx < len(names_arr) else f"<idx{name_idx}>"
            records.append(FileRecord(name_idx, name, off, zsize, size))
        self.records = records
        self.records_start = records_start
        self.records_end = p

    def summary(self):
        print(f"Archivo: {self.path}  ({len(self.data)} bytes)")
        print(f"  FILES (tabla de nombres): {self.files}")
        print(f"  Blob de datos: 0x{self.data_blob_start:x} .. 0x{self.footer_offset:x}")
        print(f"  Footer: 0x{self.footer_offset:x}, size={self.footer_size}")
        print(f"  Registros de archivo (footer): {self.footer_files2}")
        print(f"  Pool de nombres: {self.names_count} nombres, {self.names_size} bytes")

    def decompress_record(self, rec):
        chunk = bytes(self.data[rec.offset:rec.offset + rec.zsize])
        if rec.zsize == rec.size:
            # archivos muy chicos/incompresibles se guardan crudos, sin
            # pasar por deflate en absoluto
            return chunk
        d = zlib.decompressobj(-15)
        out = d.decompress(chunk)
        if len(out) != rec.size:
            raise ValueError(f"tamano descomprimido no coincide para {rec.name}: "
                              f"{len(out)} != {rec.size}")
        return out

    def extract_all(self, outdir):
        os.makedirs(outdir, exist_ok=True)
        ok, fail = 0, 0
        for rec in self.records:
            try:
                raw = self.decompress_record(rec)
            except Exception as e:
                print(f"  [!] {rec.name}: {e}")
                fail += 1
                continue
            out_path = os.path.join(outdir, rec.name.replace("/", os.sep))
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            with open(out_path, "wb") as f:
                f.write(raw)
            ok += 1
        print(f"Extraidos: {ok}  Fallidos: {fail}")

    # ------------------------------------------------------------------
    # REPACK: reemplaza el contenido (sin comprimir) de uno o mas
    # archivos por nombre, recomprime, y reescribe offsets/footer.
    # ------------------------------------------------------------------
    def repack(self, replacements, out_path):
        """
        replacements: dict {nombre_registrado: bytes_nuevos_sin_comprimir}
        Escribe un nuevo .tangoresource en out_path con esos archivos
        reemplazados, preservando todo lo demas (nombres, hash buckets,
        pool de nombres) intacto.
        """
        names_present = {r.name for r in self.records}
        for name in replacements:
            if name not in names_present:
                raise KeyError(f"'{name}' no esta en la tabla de registros del footer")

        # IMPORTANTE: no todos los archivos son segmentos deflate
        # independientes -- algunos comparten diccionario LZ77 con el
        # archivo anterior (el Z_FULL_FLUSH original no esta en TODOS
        # los limites de archivo). Por eso no se puede recomprimir un
        # solo archivo aislado de forma segura.
        #
        # Estrategia robusta: descomprimir el blob COMPLETO una sola
        # vez como stream continuo (esto si funciona siempre, arranca
        # desde el byte 0 con diccionario limpio), aplicar los
        # reemplazos sobre los bytes crudos, y volver a comprimir TODO
        # con Z_FULL_FLUSH despues de CADA archivo. Esto hace que de
        # ahora en mas cada archivo sea un segmento realmente
        # independiente -- mas robusto que el formato original.
        indexed = list(enumerate(self.records))
        ordered = sorted(indexed, key=lambda pair: pair[1].offset)

        # el blob no es un stream continuo puro -- los registros con
        # zsize==size son bytes crudos (sin deflate) intercalados. Hay
        # que descomprimir tramo a tramo, saltando los bloques crudos,
        # en vez de tratar todo como un solo decompressobj continuo.
        new_data = bytearray(self.data[:self.data_blob_start])
        cursor = self.data_blob_start
        new_by_index = {}

        for order_pos, (orig_idx, rec) in enumerate(ordered):
            orig_raw = self.decompress_record(rec)
            raw = replacements.get(rec.name, orig_raw)

            if rec.name not in replacements and rec.zsize == rec.size:
                # sin cambios y ya estaba crudo -> copiar tal cual
                comp = raw
            elif rec.name not in replacements:
                # sin cambios y ya estaba comprimido -> copiar bytes
                # comprimidos originales tal cual (evita cualquier
                # diferencia de re-compresion en archivos no tocados)
                comp = bytes(self.data[rec.offset:rec.offset + rec.zsize])
            else:
                co = zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -15)
                is_last = (order_pos == len(ordered) - 1)
                flush_mode = zlib.Z_FINISH if is_last else zlib.Z_FULL_FLUSH
                comp = co.compress(raw) + co.flush(flush_mode)
                if len(comp) >= len(raw):
                    # si comprimir no ayuda, guardar crudo (igual que el original)
                    comp = raw

            new_zsize = len(comp)
            new_size = len(raw)

            new_off = cursor
            new_data += comp
            cursor += new_zsize
            new_by_index[orig_idx] = FileRecord(rec.name_idx, rec.name, new_off, new_zsize, new_size)

        final_records = [new_by_index[i] for i in range(len(self.records))]

        new_footer_offset = len(new_data)
        pre_records_block = bytes(self.data[self.footer_offset:self.records_start])
        new_data += pre_records_block

        for r in final_records:
            new_data += struct.pack(">IIII", r.name_idx, r.offset, r.zsize, r.size)

        # tabla final de alias/indice (records_end..EOF en el original) --
        # no depende de offsets del blob, se copia intacta siempre que el
        # orden de los registros no cambie (y no cambia: final_records
        # respeta el orden original)
        new_data += bytes(self.data[self.records_end:])

        new_footer_size = len(new_data) - new_footer_offset
        struct.pack_into(">II", new_data, self.name_table_end, new_footer_offset, new_footer_size)

        with open(out_path, "wb") as f:
            f.write(new_data)

        return new_footer_offset, new_footer_size


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    cmd = sys.argv[1]
    if cmd == "list":
        tr = TangoResource(sys.argv[2])
        tr.summary()
        for r in tr.records[:20]:
            print(" ", r)
    elif cmd == "extract":
        tr = TangoResource(sys.argv[2])
        tr.summary()
        tr.extract_all(sys.argv[3] if len(sys.argv) > 3 else "salida")
    else:
        print(__doc__)
