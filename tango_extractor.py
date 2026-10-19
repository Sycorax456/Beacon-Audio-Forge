"""
tango_extractor.py

Extracts embedded files from .streamed / .tangoresource containers, and
reconstructs playable .wav files from matching .bsnd + .msadpcm pairs
(port of spider91's QuickBMS logic).
"""

import os
import struct
import zlib
from typing import Callable, Optional


class TangoExtractor:
    def __init__(
        self,
        log_callback: Optional[Callable[[str], None]] = None,
        progress_callback: Optional[Callable[[int], None]] = None,
        max_progress_callback: Optional[Callable[[int], None]] = None,
        lang_folder: Optional[str] = None,
        lang_section: Optional[int] = None,
    ):
        # lang_folder: si se indica (ej. "spanish"), la carpeta interna "english" de las rutas
        # (voice_talk/english/...) se extrae como esa carpeta. lang_section: seccion del .bsnd
        # (voice_talk) de ese idioma, para leer el formato correcto al generar los WAV.
        self.lang_folder = lang_folder
        self.lang_section = lang_section
        self.log_callback = log_callback or (lambda msg: None)
        self.progress_callback = progress_callback or (lambda v: None)
        self.max_progress_callback = max_progress_callback or (lambda v: None)
        self.can_convert = False

    def log(self, msg: str):
        self.log_callback(msg)

    def _map_name(self, name: str) -> str:
        """Renombra el segmento 'english' de la ruta al idioma elegido (no toca otros nombres)."""
        if not self.lang_folder or self.lang_folder == "english":
            return name
        parts = name.replace("\\", "/").split("/")
        parts = [self.lang_folder if p.lower() == "english" else p for p in parts]
        return "/".join(parts)

    # ---------- helpers ----------

    @staticmethod
    def _read_be_u32(f) -> int:
        data = f.read(4)
        if len(data) < 4:
            raise EOFError("Not enough bytes for UInt32.")
        return struct.unpack(">I", data)[0]

    @staticmethod
    def _reverse_u32(value: int) -> int:
        b = value.to_bytes(4, "big")
        return int.from_bytes(b[::-1], "big")

    @staticmethod
    def _find_files(root: str, ext: str):
        matches = []
        for dirpath, _, filenames in os.walk(root):
            for fn in filenames:
                if fn.lower().endswith(ext):
                    matches.append(os.path.join(dirpath, fn))
        return matches

    # ---------- core extraction ----------

    def extract(self, input_path: str, output_path: str):
        os.makedirs(output_path, exist_ok=True)

        with open(input_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_length = f.tell()
            f.seek(0)

            signature = f.read(4)
            if len(signature) < 4 or signature[1] != 0x94 or signature[2] != 0xAB or signature[3] != 0xCD:
                raise ValueError(f"Invalid signature: {signature.hex()}")

            is_tangoresource = input_path.lower().endswith(".tangoresource")
            if is_tangoresource:
                header_files_count = self._read_be_u32(f)
                self.log(f"Header contains {header_files_count} entries.")
                for _ in range(header_files_count):
                    name_size1 = self._reverse_u32(self._read_be_u32(f))
                    f.read(name_size1)
                    name_size2 = self._reverse_u32(self._read_be_u32(f))
                    f.read(name_size2)
                    f.read(4)  # dummy

            offset = self._read_be_u32(f)
            if offset >= file_length:
                raise EOFError(f"Offset ({offset}) larger than the file size ({file_length}).")
            f.seek(offset)

            files_count = self._read_be_u32(f)
            f.read(4)  # dummy
            f.read(4)  # dummy

            num1 = self._read_be_u32(f)
            num2 = self._read_be_u32(f)
            skip_offset = f.tell() + (num1 + num2) * 2
            if skip_offset > file_length:
                raise EOFError("Name area outside the file.")
            f.seek(skip_offset)

            names_size = self._read_be_u32(f)
            names_count = self._read_be_u32(f)
            self.log(f"Found {names_count} names.")

            name_block_start = f.tell()
            names = []
            for _ in range(names_count):
                name_bytes = bytearray()
                while True:
                    b = f.read(1)
                    if not b:
                        raise EOFError("Incomplete name at end of file.")
                    if b == b"\x00":
                        break
                    name_bytes += b
                names.append(name_bytes.decode("utf-8", errors="replace"))

            names_end = name_block_start + names_size
            if names_end > file_length:
                raise EOFError("Name block exceeds file size.")
            f.seek(names_end)

            self.max_progress_callback(files_count)
            extracted_files = 0

            for i in range(files_count):
                name_idx = self._read_be_u32(f)
                file_offset = self._read_be_u32(f)
                zsize = self._read_be_u32(f)
                size = self._read_be_u32(f)

                if name_idx < len(names):
                    out_name = self._map_name(names[name_idx])
                    final_path = os.path.join(output_path, out_name)
                    os.makedirs(os.path.dirname(final_path) or output_path, exist_ok=True)

                    self.log(f"Now extracting -> {out_name} (zsize={zsize}, size={size})")
                    saved_pos = f.tell()

                    if file_offset + zsize > file_length:
                        self.log(f"Invalid offset for {out_name}")
                    else:
                        f.seek(file_offset)
                        data = f.read(zsize)
                        if zsize == size:
                            with open(final_path, "wb") as out:
                                out.write(data)
                        else:
                            decompressed = None
                            try:
                                decompressed = zlib.decompressobj(-15).decompress(data)
                            except Exception:
                                try:
                                    decompressed = zlib.decompress(data)
                                except Exception:
                                    decompressed = None

                            if decompressed is not None and len(decompressed) == size:
                                with open(final_path, "wb") as out:
                                    out.write(decompressed)
                            elif len(data) >= size:
                                self.log(f"'{out_name}': no comprimido (zsize={zsize} > size={size}, "
                                          f"probablemente padding de alineacion) -> usando los primeros {size} bytes tal cual.")
                                with open(final_path, "wb") as out:
                                    out.write(data[:size])
                            else:
                                preview = data[:16].hex()
                                self.log(f"Failed to decompress {out_name} (zsize={zsize}, size={size}, "
                                          f"primeros bytes={preview}) -> guardado como .compressed para inspeccionar.")
                                with open(final_path + ".compressed", "wb") as out:
                                    out.write(data)
                        extracted_files += 1

                    f.seek(saved_pos)

                self.progress_callback(i + 1)

        self.log(f"Extraction finished: {extracted_files} file(s) written to {output_path}")

    def extract_streamed(self, streamed_path: str, output_dir: Optional[str] = None):
        if not streamed_path.lower().endswith(".streamed"):
            self.log("The selected file is not a .streamed file")
            return

        directory = os.path.dirname(streamed_path) or "."
        base_name = os.path.splitext(os.path.basename(streamed_path))[0]

        base_name_without_suffix = base_name
        if base_name.lower().endswith(('_en','_es','_fr','_de','_it','_ja','_jp','_ru','_pl','_pt','_br','_ko','_kr','_zh','_cs','_hu')):
            base_name_without_suffix = base_name[:-3]   # quita el sufijo de idioma (_en, _es, _fr...)

        tangoresource_files = [
            os.path.join(directory, fn) for fn in os.listdir(directory)
            if fn.lower().endswith(".tangoresource")
        ]
        for file in tangoresource_files:
            self.log(f"- {os.path.basename(file)}")

        resource_path = os.path.join(directory, f"{base_name_without_suffix}.tangoresource")
        resource_path_with_en = os.path.join(directory, f"{base_name}.tangoresource")
        final_resource_path = None

        if os.path.exists(resource_path):
            final_resource_path = resource_path
            self.log(f"Matching .tangoresource found: {final_resource_path}")
        elif os.path.exists(resource_path_with_en):
            final_resource_path = resource_path_with_en
            self.log(f"Alternative .tangoresource found: {final_resource_path}")
        else:
            possible_match = next(
                (fp for fp in tangoresource_files
                 if base_name_without_suffix.lower() in os.path.splitext(os.path.basename(fp))[0].lower()),
                None,
            )
            if possible_match:
                final_resource_path = possible_match
                self.log(f"Partial match found: {os.path.basename(final_resource_path)}")
            else:
                self.log("No matching .tangoresource file found.")

        output_dir = output_dir or os.path.join(directory, base_name + "_extracted")
        os.makedirs(output_dir, exist_ok=True)

        self.extract(streamed_path, output_dir)
        self.log(".streamed file extraction completed!")

        if final_resource_path:
            self.extract(final_resource_path, output_dir)
            self.log(".tangoresource file extraction completed!")
            self.can_convert = True

            self.log("Starting automatic WAV conversion after extraction...")
            self.convert_existing_files(output_dir)
        else:
            self.log("WARNING: Unable to find a matching .tangoresource file.")
            self.log("WAV conversion will not be possible without the .tangoresource file.")

        self.log("Process completed successfully!")
        return output_dir

    # ---------- bsnd + msadpcm -> wav ----------

    def generate_wave(self, msadpcm_file: str, bsnd_file: str, wav_out: str):
        with open(bsnd_file, "rb") as bsnd:
            raw = bsnd.read()
        if raw[:4] != b"bsnf":
            raise ValueError("bsnf signature not found")
        fmt_off = len(raw) - 50          # v1: unico formato. voice_talk: ultima seccion (por defecto)
        try:
            import bsnd_tools
            info = bsnd_tools.parse(raw)
            if info["layout"] == "table":
                idx = bsnd_tools.ENGLISH_SECTION if self.lang_section is None else self.lang_section
                fmt_off = info["sections"][idx]["fmt_off"]
        except Exception:
            pass
        codec_id, channels, frequency, bps, align = struct.unpack_from("<HHIIH", raw, fmt_off)
        unknown_values = list(struct.unpack_from("<9I", raw, fmt_off + 14))

        msadpcm_size = os.path.getsize(msadpcm_file)
        os.makedirs(os.path.dirname(wav_out) or ".", exist_ok=True)

        with open(wav_out, "wb") as wav:
            riff_size = msadpcm_size + 70
            wav.write(b"RIFF")
            wav.write(struct.pack("<I", riff_size))
            wav.write(b"WAVE")

            fmt_size = 50
            wav.write(b"fmt ")
            wav.write(struct.pack("<I", fmt_size))
            wav.write(struct.pack("<H", codec_id))
            wav.write(struct.pack("<H", channels))
            wav.write(struct.pack("<I", frequency))
            wav.write(struct.pack("<I", bps))
            wav.write(struct.pack("<H", align))
            for val in unknown_values:
                wav.write(struct.pack("<I", val))
            wav.write(b"data")
            wav.write(struct.pack("<I", msadpcm_size))

            with open(msadpcm_file, "rb") as src:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    wav.write(chunk)

        self.log(f"Wav file generated {wav_out}")

    def convert_existing_files(self, search_path: str):
        wav_output_folder = os.path.join(search_path, "WAVs")
        os.makedirs(wav_output_folder, exist_ok=True)

        compressed_path = os.path.join(search_path, "compressed")
        generated_path = os.path.join(search_path, "generated")

        msadpcms = self._find_files(compressed_path, ".msadpcm") if os.path.isdir(compressed_path) else []
        bsnds = self._find_files(generated_path, ".bsnd") if os.path.isdir(generated_path) else []

        if not msadpcms or not bsnds:
            self.log("No file pair found (expected 'compressed/*.msadpcm' + 'generated/*.bsnd').")
            return

        bsnd_dict = {}
        for bsnd_path in bsnds:
            rel = os.path.relpath(bsnd_path, generated_path).replace("\\", "/")
            bsnd_dict[rel.lower()] = bsnd_path

        converted_count = 0
        self.max_progress_callback(len(msadpcms))

        for msadpcm_path in msadpcms:
            rel = os.path.relpath(msadpcm_path, compressed_path).replace("\\", "/")
            dir_ = os.path.dirname(rel)
            base_name = os.path.splitext(os.path.basename(rel))[0]
            bsnd_rel = os.path.join(dir_, base_name + "_msadpcm.bsnd").replace("\\", "/")

            bsnd_path = bsnd_dict.get(bsnd_rel.lower())
            if bsnd_path:
                out_dir = os.path.join(wav_output_folder, dir_)
                os.makedirs(out_dir, exist_ok=True)
                wav_out = os.path.join(out_dir, base_name + ".wav")
                try:
                    self.log(f"Converting {rel}")
                    self.generate_wave(msadpcm_path, bsnd_path, wav_out)
                    converted_count += 1
                except Exception as ex:
                    self.log(f"Error converting {rel}: {ex}")
            else:
                self.log(f"BSND file not found for {rel}")

            self.progress_callback(converted_count)

        self.log(f"Conversion completed! {converted_count} WAV files generated in {wav_output_folder}")
