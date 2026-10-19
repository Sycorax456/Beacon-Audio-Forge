"""
auto_encoder.py

Lógica reutilizable de "auto-encode desde .bsnd": busca ffmpeg localmente
(carpeta ./ffmpeg/ junto a la app), lee un .bsnd como plantilla de formato,
corre ffmpeg para generar el MS-ADPCM correcto, y si el ALIGN original no es
potencia de 2, genera automáticamente un .bsnd parchado que coincide con el
resultado real de ffmpeg.

Usable tanto desde gui_app.py como desde línea de comandos.
"""

import os
import sys
import math
import bsnd_tools
import struct
import shutil
import subprocess

from audio_injector import AudioInjector


def find_ffmpeg() -> str:
    """
    Busca ffmpeg en este orden:
      1. ./ffmpeg/ffmpeg.exe  o  ./ffmpeg/ffmpeg   (junto al script/exe principal)
      2. ffmpeg en el PATH del sistema
    Lanza FileNotFoundError si no encuentra nada.
    """
    if getattr(sys, "frozen", False):
        base_dir = os.path.dirname(sys.executable)
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))

    candidates = [
        os.path.join(base_dir, "ffmpeg", "ffmpeg.exe"),
        os.path.join(base_dir, "ffmpeg", "ffmpeg"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    raise FileNotFoundError(
        "No se encontro ffmpeg. Colocalo en una carpeta 'ffmpeg' junto a la app "
        "(ej: ./ffmpeg/ffmpeg.exe) o instalalo en el PATH del sistema."
    )


def dump_bsnd(path: str) -> dict:
    with open(path, "rb") as f:
        signature = f.read(4)
        if signature != b"bsnf":
            pass  # firma inesperada, se continua igual

        f.seek(-50, 2)
        codec_id = struct.unpack("<H", f.read(2))[0]
        channels = struct.unpack("<H", f.read(2))[0]
        frequency = struct.unpack("<I", f.read(4))[0]
        bps = struct.unpack("<I", f.read(4))[0]
        align = struct.unpack("<H", f.read(2))[0]
        unknowns = [struct.unpack("<I", f.read(4))[0] for _ in range(9)]

    return {
        "codec_id": codec_id, "channels": channels, "frequency": frequency,
        "bps": bps, "align": align, "unknowns": unknowns,
    }


def patch_bsnd(original_bsnd_path: str, new_align: int, new_samples_per_block: int,
                new_bps: int, output_path: str):
    with open(original_bsnd_path, "rb") as f:
        data = bytearray(f.read())

    tail_start = len(data) - 50
    old_unknown2 = struct.unpack_from("<I", data, tail_start + 18)[0]
    num_coef = (old_unknown2 >> 16) & 0xFFFF

    struct.pack_into("<H", data, tail_start + 12, new_align)
    new_unknown2 = (new_samples_per_block & 0xFFFF) | ((num_coef & 0xFFFF) << 16)
    struct.pack_into("<I", data, tail_start + 18, new_unknown2)
    struct.pack_into("<I", data, tail_start + 8, new_bps)

    with open(output_path, "wb") as f:
        f.write(data)


def msadpcm_total_samples(data_size: int, block_align: int, samples_per_block: int, channels: int) -> int:
    return bsnd_tools.msadpcm_total_samples(data_size, block_align, samples_per_block, channels)


def patch_bsnd_duration(original_bsnd_path: str, msadpcm_size: int, output_path: str,
                         total_samples: int = None, sample_rate: int = None,
                         all_sections: bool = False) -> dict:
    """Atajo a bsnd_tools.patch_duration (musica/SFX de 91 bytes y voces voice_talk)."""
    return bsnd_tools.patch_duration(original_bsnd_path, msadpcm_size, output_path,
                                     total_samples=total_samples, sample_rate=sample_rate,
                                     all_sections=all_sections)


def read_wav_adpcm_format(wav_path: str) -> dict:
    with open(wav_path, "rb") as f:
        riff = f.read(4)
        f.read(4)
        wave = f.read(4)
        if riff != b"RIFF" or wave != b"WAVE":
            raise ValueError(f"'{wav_path}' no es un WAV valido.")

        while True:
            chunk_id = f.read(4)
            if len(chunk_id) < 4:
                break
            size_bytes = f.read(4)
            if len(size_bytes) < 4:
                break
            chunk_size = struct.unpack("<I", size_bytes)[0]

            if chunk_id == b"fmt ":
                fmt_data = f.read(chunk_size)
                codec_id, channels, sample_rate, byte_rate, block_align, bits_per_sample = struct.unpack(
                    "<HHIIHH", fmt_data[:16]
                )
                samples_per_block = struct.unpack("<H", fmt_data[18:20])[0] if len(fmt_data) >= 20 else None
                return {
                    "codec_id": codec_id, "channels": channels, "sample_rate": sample_rate,
                    "block_align": block_align, "samples_per_block": samples_per_block,
                }
            skip = chunk_size + (chunk_size % 2)
            f.seek(skip, 1)

    raise ValueError(f"No se encontro chunk 'fmt ' en '{wav_path}'.")


def nearest_power_of_2(n: int) -> int:
    if n <= 1:
        return 1
    lower = 2 ** int(math.floor(math.log2(n)))
    upper = lower * 2
    return lower if (n - lower) <= (upper - n) else upper


def run_ffmpeg(ffmpeg_path: str, input_audio: str, output_wav: str,
                sample_rate: int, channels: int, block_size: int, log=lambda m: None):
    cmd = [
        ffmpeg_path, "-y", "-i", input_audio,
        "-ar", str(sample_rate), "-ac", str(channels),
        "-acodec", "adpcm_ms", "-block_size", str(block_size),
        output_wav,
    ]
    log("Ejecutando: " + " ".join(cmd))
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        log(result.stderr[-2000:])
        raise RuntimeError(f"ffmpeg fallo con codigo {result.returncode}")


def auto_encode(bsnd_path: str, input_audio: str, out_dir: str, log=lambda m: None) -> dict:
    """
    Corre el pipeline completo. Devuelve un dict con:
      encoded_wav_path   -> WAV MS-ADPCM listo para inyectar (extraer su 'data' chunk)
      patched_bsnd_path  -> ruta al .bsnd parchado, o None si no hizo falta
      original, actual   -> dicts con los parametros leidos/producidos, para mostrar en UI
    """
    os.makedirs(out_dir, exist_ok=True)
    base_name = os.path.splitext(os.path.basename(bsnd_path))[0]

    ffmpeg_path = find_ffmpeg()
    log(f"Usando ffmpeg: {ffmpeg_path}")

    original = dump_bsnd(bsnd_path)
    log(f"Plantilla (.bsnd): CHANNELS={original['channels']}  FREQUENCY={original['frequency']}  ALIGN={original['align']}")

    align_is_pow2 = (original["align"] & (original["align"] - 1)) == 0
    target_block_size = original["align"] if align_is_pow2 else nearest_power_of_2(original["align"])

    if not align_is_pow2:
        log(f"ALIGN={original['align']} no es potencia de 2 -> ffmpeg usara {target_block_size}, se parchara el bsnd despues.")

    encoded_wav = os.path.join(out_dir, base_name + "_encoded.wav")
    run_ffmpeg(ffmpeg_path, input_audio, encoded_wav, original["frequency"], original["channels"], target_block_size, log=log)

    actual = read_wav_adpcm_format(encoded_wav)
    log(f"Resultado real: CHANNELS={actual['channels']}  SAMPLE_RATE={actual['sample_rate']}  "
        f"BLOCK_ALIGN={actual['block_align']}  wSamplesPerBlock={actual['samples_per_block']}")

    raw_data = AudioInjector.extract_raw_data_chunk(encoded_wav)
    encoded_msadpcm = os.path.join(out_dir, base_name + "_encoded.msadpcm")
    with open(encoded_msadpcm, "wb") as f:
        f.write(raw_data)
    log(f"MSADPCM crudo generado (sin header, listo para inyectar): {encoded_msadpcm}")

    needs_patch = (
        actual["block_align"] != original["align"]
        or actual["channels"] != original["channels"]
        or actual["sample_rate"] != original["frequency"]
    )

    result = {
        "encoded_wav_path": encoded_wav,
        "encoded_msadpcm_path": encoded_msadpcm,
        "patched_bsnd_path": None,
        "original": original,
        "actual": actual,
        "needs_patch": needs_patch,
    }

    if needs_patch:
        new_bps = round((actual["sample_rate"] / actual["samples_per_block"]) * actual["block_align"])
        patched_bsnd = os.path.join(out_dir, base_name + "_patched.bsnd")
        patch_bsnd(bsnd_path, actual["block_align"], actual["samples_per_block"], new_bps, patched_bsnd)
        result["patched_bsnd_path"] = patched_bsnd
        log(f"BSND parchado generado: {patched_bsnd}")
    else:
        log("El .bsnd original ya coincide exactamente, no hizo falta parchar.")

    return result


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print("Uso: python auto_encoder.py original.bsnd mi_audio.wav carpeta_salida/")
        sys.exit(1)
    r = auto_encode(sys.argv[1], sys.argv[2], sys.argv[3], log=print)
    print()
    print("Listo para inyectar:")
    print(f"  wav     -> {r['encoded_wav_path']}")
    print(f"  msadpcm -> {r['encoded_msadpcm_path']}")
    if r["patched_bsnd_path"]:
        print(f"  bsnd    -> {r['patched_bsnd_path']}")
