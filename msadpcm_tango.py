"""
msadpcm_tango.py

Encoder/decoder de Microsoft ADPCM (formato 0x0002) que fuerza el
blockAlign=134 / samplesPerBlock=256 que usa The Evil Within 1
(en vez de los 128/244 que ffmpeg genera por defecto).

Escribe un WAV minimo: RIFF/WAVE -> fmt (extendido, 50 bytes) -> data
Sin chunk 'fact' ni 'LIST'.

Uso:
    python msadpcm_tango.py encode input.wav output.wav [--sr 44125] [--blockalign 134]
    python msadpcm_tango.py decode input.wav output_pcm.wav
    python msadpcm_tango.py check  archivo.wav        (busca corridas de bytes repetidos = posible glitch)
"""

import struct
import sys
import wave
import numpy as np

# --- Tabla estandar de MS ADPCM (la misma que confirmamos en el header de tus WAVs) ---
COEFF1 = [256, 512, 0, 192, 240, 460, 392]
COEFF2 = [0, -256, 0, 64, 0, -208, -232]
ADAPT_TABLE = [230, 230, 230, 230, 307, 409, 512, 614, 768, 614, 512, 409, 307, 230, 230, 230]


def _cdiv(a, b):
    """Division entera truncando hacia cero, como en C (no como // de Python)."""
    q = abs(a) // abs(b)
    if (a < 0) != (b < 0):
        q = -q
    return q


def _clip_int16(v):
    return max(-32768, min(32767, v))


def samples_per_block(block_align, channels=1):
    # formula estandar MS-ADPCM
    return ((block_align - 7 * channels) // channels) * 2 + 2


def _simulate_block(block_samples, predictor_idx, init_idelta):
    """Codifica un bloque completo con un predictor fijo, devuelve (nibbles, error, idelta_final)."""
    c1 = COEFF1[predictor_idx]
    c2 = COEFF2[predictor_idx]
    s1 = int(block_samples[1])  # 'sample1' = mas reciente
    s2 = int(block_samples[0])  # 'sample2' = el mas viejo
    idelta = init_idelta
    nibbles = []
    err = 0
    for k in range(2, len(block_samples)):
        target = int(block_samples[k])
        predictor = _cdiv(s1 * c1 + s2 * c2, 256)

        diff = target - predictor
        bias = idelta // 2 if diff >= 0 else -(idelta // 2)
        nibble = _cdiv(diff + bias, idelta)
        if nibble > 7:
            nibble = 7
        elif nibble < -8:
            nibble = -8
        nibble &= 0x0F

        signed_nibble = nibble - 16 if nibble & 0x08 else nibble
        predictor += signed_nibble * idelta
        predictor = _clip_int16(predictor)

        err += (predictor - target) ** 2

        s2 = s1
        s1 = predictor

        idelta = (ADAPT_TABLE[nibble] * idelta) >> 8
        if idelta < 16:
            idelta = 16

        nibbles.append(nibble)
    return nibbles, err


def encode_block(block_samples, block_align):
    """block_samples: array de exactamente samples_per_block(block_align) ints (int16 range)."""
    diffs = np.abs(np.diff(block_samples.astype(np.int64)))
    init_idelta = max(16, int(round(diffs.mean()))) if len(diffs) else 16

    best = None
    for p in range(7):
        nibbles, err = _simulate_block(block_samples, p, init_idelta)
        if best is None or err < best[2]:
            best = (p, nibbles, err)

    predictor_idx, nibbles, _ = best

    header = struct.pack('<B', predictor_idx)
    header += struct.pack('<h', init_idelta)
    header += struct.pack('<h', int(block_samples[1]))  # sample1
    header += struct.pack('<h', int(block_samples[0]))  # sample2

    data = bytearray()
    for i in range(0, len(nibbles), 2):
        hi = nibbles[i]
        lo = nibbles[i + 1] if i + 1 < len(nibbles) else 0
        data.append((hi << 4) | lo)

    block = header + bytes(data)
    assert len(block) == block_align, f"bloque mal armado: {len(block)} != {block_align}"
    return block


def _best_predictor_for_channel(channel_frames):
    diffs = np.abs(np.diff(channel_frames.astype(np.int64)))
    init_idelta = max(16, int(round(diffs.mean()))) if len(diffs) else 16
    best = None
    for p in range(7):
        nibbles, err = _simulate_block(channel_frames, p, init_idelta)
        if best is None or err < best[2]:
            best = (p, nibbles, init_idelta)
    return best  # (predictor_idx, nibbles, init_idelta)


def encode_block_multich(frame_block, block_align, channels):
    """frame_block: array shape (spb, channels), int16. Empaqueta un bloque multi-canal."""
    per_channel = [_best_predictor_for_channel(frame_block[:, ch]) for ch in range(channels)]

    header = bytearray()
    header += bytes(p[0] for p in per_channel)                              # predictor idx por canal
    for p in per_channel:
        header += struct.pack('<h', p[2])                                   # idelta inicial por canal
    for ch in range(channels):
        header += struct.pack('<h', int(frame_block[1, ch]))                # sample1 por canal
    for ch in range(channels):
        header += struct.pack('<h', int(frame_block[0, ch]))                # sample2 por canal

    nibble_lists = [p[1] for p in per_channel]
    n_frames = len(nibble_lists[0])
    data = bytearray()

    if channels == 1:
        for i in range(0, n_frames, 2):
            hi = nibble_lists[0][i]
            lo = nibble_lists[0][i + 1] if i + 1 < n_frames else 0
            data.append((hi << 4) | lo)
    elif channels == 2:
        for i in range(n_frames):
            data.append((nibble_lists[0][i] << 4) | nibble_lists[1][i])
    else:
        raise NotImplementedError("Solo se soporta mono o estereo (1 o 2 canales)")

    block = bytes(header) + bytes(data)
    assert len(block) == block_align, f"bloque mal armado: {len(block)} != {block_align}"
    return block


def encode_ms_adpcm_multich_slow(pcm_frames, block_align, channels):
    """Version original (referencia, ~100x mas lenta). Se conserva para verificar la rapida."""
    if channels == 1 and pcm_frames.ndim == 1:
        pcm_frames = pcm_frames.reshape(-1, 1)

    spb = samples_per_block(block_align, channels)
    n = pcm_frames.shape[0]
    remainder = n % spb
    if remainder != 0:
        pad = spb - remainder
        pad_val = pcm_frames[-1:] if n > 0 else np.zeros((1, channels), dtype=np.int16)
        pcm_frames = np.concatenate([pcm_frames, np.repeat(pad_val, pad, axis=0)], axis=0)

    out = bytearray()
    for i in range(0, len(pcm_frames), spb):
        block = pcm_frames[i:i + spb]
        out += encode_block_multich(block, block_align, channels)
    return bytes(out)


_C1 = np.array(COEFF1, dtype=np.int64)
_C2 = np.array(COEFF2, dtype=np.int64)
_ADAPT = np.array(ADAPT_TABLE, dtype=np.int64)


def _encode_channel_blocks(blk):
    """
    blk: (B, spb) int64 -> (predictor_idx (B,), idelta0 (B,), nibbles (B, spb-2) uint8)
    Hace lo mismo que _best_predictor_for_channel, pero para todos los bloques y los 7
    predictores a la vez (resultado identico, ~100x mas rapido).
    """
    B, spb = blk.shape
    diffs = np.abs(np.diff(blk, axis=1))
    idelta0 = np.maximum(16, np.rint(diffs.sum(axis=1) / diffs.shape[1]).astype(np.int64))
    s1 = np.repeat(blk[:, 1][:, None], 7, axis=1)          # (B,7)
    s2 = np.repeat(blk[:, 0][:, None], 7, axis=1)
    idelta = np.repeat(idelta0[:, None], 7, axis=1)
    err = np.zeros((B, 7), dtype=np.int64)
    nib = np.empty((B, 7, spb - 2), dtype=np.uint8)
    for k in range(2, spb):
        target = blk[:, k][:, None]
        num = s1 * _C1 + s2 * _C2
        pred = np.sign(num) * (np.abs(num) // 256)          # division truncada hacia cero (como C)
        diff = target - pred
        half = idelta // 2
        bias = np.where(diff >= 0, half, -half)
        v = diff + bias
        n = np.sign(v) * (np.abs(v) // idelta)
        n = np.clip(n, -8, 7)
        pred = np.clip(pred + n * idelta, -32768, 32767)
        err += (pred - target) ** 2
        s2 = s1
        s1 = pred
        nu = n & 0x0F
        idelta = np.maximum(16, (_ADAPT[nu] * idelta) >> 8)
        nib[:, :, k - 2] = nu
    best = np.argmin(err, axis=1)                           # primer minimo, igual que el original
    return best, idelta0, nib[np.arange(B), best]


def encode_ms_adpcm_multich(pcm_frames, block_align, channels):
    """pcm_frames: numpy int16 array shape (n, channels) o (n,) si mono. Devuelve bytes del data chunk."""
    if channels == 1 and pcm_frames.ndim == 1:
        pcm_frames = pcm_frames.reshape(-1, 1)
    if channels not in (1, 2):
        raise NotImplementedError("Solo se soporta mono o estereo (1 o 2 canales)")

    spb = samples_per_block(block_align, channels)
    n = pcm_frames.shape[0]
    remainder = n % spb
    if remainder != 0:
        pad = spb - remainder
        pad_val = pcm_frames[-1:] if n > 0 else np.zeros((1, channels), dtype=np.int16)
        pcm_frames = np.concatenate([pcm_frames, np.repeat(pad_val, pad, axis=0)], axis=0)
    total_blocks = len(pcm_frames) // spb
    if total_blocks == 0:
        return b""
    blocks = pcm_frames.reshape(total_blocks, spb, channels).astype(np.int64)

    out = np.empty((total_blocks, block_align), dtype=np.uint8)
    CH = 4096                                               # bloques por tanda (acota la memoria)
    for a in range(0, total_blocks, CH):
        b = min(total_blocks, a + CH)
        chunk = blocks[a:b]
        res = [_encode_channel_blocks(chunk[:, :, c]) for c in range(channels)]
        cnt = b - a
        hdr = np.zeros((cnt, 7 * channels), dtype=np.uint8)
        hdr[:, 0:channels] = np.stack([r[0] for r in res], axis=1)
        pos = channels
        for r in res:                                       # idelta inicial por canal (int16 LE)
            v = np.minimum(r[1], 32767).astype('<i2')
            hdr[:, pos:pos + 2] = v.view(np.uint8).reshape(cnt, 2); pos += 2
        for c in range(channels):                           # sample1 por canal
            v = chunk[:, 1, c].astype('<i2')
            hdr[:, pos:pos + 2] = v.view(np.uint8).reshape(cnt, 2); pos += 2
        for c in range(channels):                           # sample2 por canal
            v = chunk[:, 0, c].astype('<i2')
            hdr[:, pos:pos + 2] = v.view(np.uint8).reshape(cnt, 2); pos += 2
        if channels == 1:
            nb = res[0][2]
            body = ((nb[:, 0::2] << 4) | nb[:, 1::2]).astype(np.uint8)
        else:
            body = ((res[0][2] << 4) | res[1][2]).astype(np.uint8)
        out[a:b, :7 * channels] = hdr
        out[a:b, 7 * channels:] = body
    return out.tobytes()


def encode_ms_adpcm(pcm_samples, block_align=134):
    """pcm_samples: numpy int16 array mono. Devuelve bytes del data chunk MS-ADPCM."""
    spb = samples_per_block(block_align)
    n = len(pcm_samples)
    # pad para que el ultimo bloque quede completo (repite la ultima muestra = silencio relativo)
    remainder = n % spb
    if remainder != 0:
        pad = spb - remainder
        pad_val = pcm_samples[-1] if n > 0 else 0
        pcm_samples = np.concatenate([pcm_samples, np.full(pad, pad_val, dtype=np.int16)])

    out = bytearray()
    for i in range(0, len(pcm_samples), spb):
        block = pcm_samples[i:i + spb]
        out += encode_block(block, block_align)
    return bytes(out)


def write_wav_msadpcm(path, data_bytes, sample_rate, block_align=134, channels=1):
    spb = samples_per_block(block_align, channels)
    byte_rate = (sample_rate * block_align) // spb
    fmt_extra = struct.pack('<HH', spb, 7)
    for c1, c2 in zip(COEFF1, COEFF2):
        fmt_extra += struct.pack('<hh', c1, c2)
    fmt_chunk = struct.pack('<HHIIHH', 2, channels, sample_rate, byte_rate, block_align, 4)
    fmt_chunk += struct.pack('<H', len(fmt_extra)) + fmt_extra

    riff_size = 4 + (8 + len(fmt_chunk)) + (8 + len(data_bytes))
    with open(path, 'wb') as f:
        f.write(b'RIFF')
        f.write(struct.pack('<I', riff_size))
        f.write(b'WAVE')
        f.write(b'fmt ')
        f.write(struct.pack('<I', len(fmt_chunk)))
        f.write(fmt_chunk)
        f.write(b'data')
        f.write(struct.pack('<I', len(data_bytes)))
        f.write(data_bytes)


# ---------------- DECODER (para verificar el resultado) ----------------

def decode_ms_adpcm(data_bytes, block_align):
    """Decoder mono (compatibilidad). Para estereo usar decode_ms_adpcm_multich."""
    return decode_ms_adpcm_multich(data_bytes, block_align, channels=1).reshape(-1)


def decode_ms_adpcm_multich(data_bytes, block_align, channels):
    spb = samples_per_block(block_align, channels)
    frames_out = []

    header_predictors = channels
    header_deltas = channels * 2
    header_samples1 = channels * 2
    header_samples2 = channels * 2
    header_size = header_predictors + header_deltas + header_samples1 + header_samples2

    for off in range(0, len(data_bytes), block_align):
        block = data_bytes[off:off + block_align]
        if len(block) < block_align:
            break

        p = 0
        predictor_idx = list(block[p:p + channels]); p += channels
        idelta = [struct.unpack('<h', block[p + 2 * c:p + 2 * c + 2])[0] for c in range(channels)]
        p += channels * 2
        s1 = [struct.unpack('<h', block[p + 2 * c:p + 2 * c + 2])[0] for c in range(channels)]
        p += channels * 2
        s2 = [struct.unpack('<h', block[p + 2 * c:p + 2 * c + 2])[0] for c in range(channels)]
        p += channels * 2

        c1 = [COEFF1[predictor_idx[c]] for c in range(channels)]
        c2 = [COEFF2[predictor_idx[c]] for c in range(channels)]

        block_frames = [list(s2), list(s1)]

        nibble_bytes = block[p:]
        n_extra_frames = spb - 2

        if channels == 1:
            nibbles = []
            for b in nibble_bytes:
                nibbles.append((b >> 4) & 0x0F)
                nibbles.append(b & 0x0F)
            nibbles = nibbles[:n_extra_frames]
            for nib in nibbles:
                predictor = _cdiv(s1[0] * c1[0] + s2[0] * c2[0], 256)
                signed_nibble = nib - 16 if nib & 0x08 else nib
                predictor = _clip_int16(predictor + signed_nibble * idelta[0])
                s2[0] = s1[0]
                s1[0] = predictor
                idelta[0] = max(16, (ADAPT_TABLE[nib] * idelta[0]) >> 8)
                block_frames.append([predictor])
        elif channels == 2:
            nb = nibble_bytes[:n_extra_frames]
            for byte in nb:
                nib_l = (byte >> 4) & 0x0F
                nib_r = byte & 0x0F
                frame = []
                for c, nib in ((0, nib_l), (1, nib_r)):
                    predictor = _cdiv(s1[c] * c1[c] + s2[c] * c2[c], 256)
                    signed_nibble = nib - 16 if nib & 0x08 else nib
                    predictor = _clip_int16(predictor + signed_nibble * idelta[c])
                    s2[c] = s1[c]
                    s1[c] = predictor
                    idelta[c] = max(16, (ADAPT_TABLE[nib] * idelta[c]) >> 8)
                    frame.append(predictor)
                block_frames.append(frame)
        else:
            raise NotImplementedError("Solo se soporta mono o estereo (1 o 2 canales)")

        frames_out.extend(block_frames)

    return np.array(frames_out, dtype=np.int16)


def parse_wav_msadpcm(path):
    with open(path, 'rb') as f:
        data = f.read()
    pos = 12
    chunks = {}
    while pos < len(data):
        cid = data[pos:pos + 4]
        csize = struct.unpack('<I', data[pos + 4:pos + 8])[0]
        chunks[cid] = (pos + 8, csize)
        pos += 8 + csize + (csize % 2)
    fmt_off, fmt_size = chunks[b'fmt ']
    fmt = data[fmt_off:fmt_off + fmt_size]
    tag, ch, sr, byte_rate, block_align, bps = struct.unpack('<HHIIHH', fmt[:16])
    doff, dsize = chunks[b'data']
    return dict(sr=sr, block_align=block_align, channels=ch, data=data[doff:doff + dsize],
                tag=tag, chunks=list(chunks.keys()))


def check_repeat_runs(path, min_run=8):
    """Detecta corridas largas de un mismo byte (posible glitch/clipping), como el que encontramos en Erik."""
    info = parse_wav_msadpcm(path)
    raw = info['data']
    runs = []
    i = 0
    while i < len(raw):
        j = i
        while j < len(raw) and raw[j] == raw[i]:
            j += 1
        if j - i >= min_run:
            runs.append((i, raw[i], j - i))
        i = j
    print(f"{path}: blockAlign={info['block_align']} sr={info['sr']} chunks={info['chunks']}")
    if runs:
        print(f"  -> {len(runs)} corrida(s) sospechosa(s) de >= {min_run} bytes iguales:")
        for off, val, length in runs:
            print(f"     offset {hex(off)}: byte {val:02X} repetido {length} veces")
    else:
        print("  -> sin corridas sospechosas.")
    return runs


# ---------------- CLI ----------------

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return

    cmd = sys.argv[1]

    if cmd == 'encode':
        in_wav, out_wav = sys.argv[2], sys.argv[3]
        sr_override = None
        block_align = 134
        args = sys.argv[4:]
        i = 0
        while i < len(args):
            if args[i] == '--sr':
                sr_override = int(args[i + 1]); i += 2
            elif args[i] == '--blockalign':
                block_align = int(args[i + 1]); i += 2
            else:
                i += 1

        with wave.open(in_wav, 'rb') as w:
            channels = w.getnchannels()
            sr = w.getframerate()
            sampwidth = w.getsampwidth()
            n = w.getnframes()
            raw = w.readframes(n)

        if sampwidth != 2:
            raise ValueError(f"Se esperaba PCM 16-bit, el WAV de entrada es {sampwidth*8}-bit")
        if channels not in (1, 2):
            raise ValueError(f"Canales no soportados: {channels} (solo mono/estereo)")

        pcm = np.frombuffer(raw, dtype=np.int16)
        if channels == 2:
            pcm = pcm.reshape(-1, 2)

        target_sr = sr_override or sr
        if target_sr != sr:
            from scipy.signal import resample_poly
            from math import gcd
            g = gcd(target_sr, sr)
            pcm_f = pcm.astype(np.float64)
            pcm_f = resample_poly(pcm_f, target_sr // g, sr // g, axis=0)
            pcm = np.clip(pcm_f, -32768, 32767).astype(np.int16)
            print(f"Resampleado {sr} -> {target_sr} Hz")

        data_bytes = encode_ms_adpcm_multich(pcm, block_align=block_align, channels=channels)
        write_wav_msadpcm(out_wav, data_bytes, target_sr, block_align=block_align, channels=channels)
        print(f"OK: {out_wav} ({len(data_bytes)} bytes, "
              f"{len(data_bytes)//block_align} bloques de {block_align}, "
              f"sr={target_sr}, canales={channels}, spb={samples_per_block(block_align, channels)})")

    elif cmd == 'decode':
        in_wav, out_wav = sys.argv[2], sys.argv[3]
        info = parse_wav_msadpcm(in_wav)
        ch = info['channels']
        pcm = decode_ms_adpcm_multich(info['data'], info['block_align'], ch)
        with wave.open(out_wav, 'wb') as w:
            w.setnchannels(ch)
            w.setsampwidth(2)
            w.setframerate(info['sr'])
            w.writeframes(pcm.tobytes())
        print(f"OK: decodificado a {out_wav} ({len(pcm)} frames, canales={ch}, sr={info['sr']})")

    elif cmd == 'check':
        check_repeat_runs(sys.argv[2])

    else:
        print(__doc__)


if __name__ == '__main__':
    main()
