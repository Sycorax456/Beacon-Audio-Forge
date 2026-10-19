"""
audio_injector.py

High-level wrapper around TangoContainer for the two injection test paths:
  - patch_in_place: overwrite an entry's bytes directly, no offset changes
  - repack_full: rebuild the whole container with recalculated offsets
"""

import os
import struct
from typing import Callable, Dict, Optional

from tango_container import TangoContainer


class AudioInjector:
    def __init__(self, log_callback: Optional[Callable[[str], None]] = None):
        self.log_callback = log_callback or (lambda msg: None)

    def log(self, msg: str):
        self.log_callback(msg)

    @staticmethod
    def extract_raw_data_chunk(wav_path: str) -> bytes:
        """
        Strips a standard RIFF/WAVE header and returns only the raw 'data' chunk
        bytes. Walks chunks properly instead of assuming a fixed header size, so
        it works for PCM, MS-ADPCM, or anything else stored in a RIFF/WAVE file.
        """
        with open(wav_path, "rb") as f:
            riff = f.read(4)
            if riff != b"RIFF":
                raise ValueError(f"'{os.path.basename(wav_path)}' is not a RIFF/WAVE file.")
            f.read(4)  # riff size, unused
            wave_tag = f.read(4)
            if wave_tag != b"WAVE":
                raise ValueError(f"'{os.path.basename(wav_path)}' is not a WAVE file.")

            while True:
                chunk_id = f.read(4)
                if len(chunk_id) < 4:
                    break
                size_bytes = f.read(4)
                if len(size_bytes) < 4:
                    break
                chunk_size = struct.unpack("<I", size_bytes)[0]

                if chunk_id == b"data":
                    return f.read(chunk_size)

                skip = chunk_size + (chunk_size % 2)  # chunks are word-aligned
                f.seek(skip, os.SEEK_CUR)

        raise ValueError(f"No 'data' chunk found in '{os.path.basename(wav_path)}'.")

    @staticmethod
    def _load_replacement_bytes(path: str) -> bytes:
        if path.lower().endswith(".wav"):
            return AudioInjector.extract_raw_data_chunk(path)
        with open(path, "rb") as f:
            return f.read()

    # ---------- Test path #1: patch in place ----------

    def patch_in_place(self, streamed_path: str, entry_name: str, replacement_path: str):
        self.log(f"[Patch-in-place] Loading container: {os.path.basename(streamed_path)}")
        container = TangoContainer.load(streamed_path)

        entry = container.find_entry_by_name(entry_name)
        if entry is None:
            raise ValueError(f"Entry '{entry_name}' not found in {os.path.basename(streamed_path)}.")

        self.log(f"[Patch-in-place] Found entry '{entry.name}' at offset {entry.file_offset}, slot size {entry.zsize} bytes.")

        new_data = self._load_replacement_bytes(replacement_path)
        self.log(f"[Patch-in-place] New audio data: {len(new_data)} bytes (slot: {entry.zsize} bytes).")

        if len(new_data) > entry.zsize:
            self.log(
                f"[Patch-in-place] FAILED: new audio is {len(new_data) - entry.zsize} bytes too big for the slot. "
                "Use the full repack tab instead, or re-encode shorter/lower rate."
            )
            raise ValueError("New audio does not fit in the original slot.")

        container.patch_in_place(entry, new_data)

        pad_note = f", {entry.zsize - len(new_data)} bytes zero-padded)." if len(new_data) < entry.zsize else ")."
        self.log(f"[Patch-in-place] Done. '{entry.name}' overwritten in place ({len(new_data)}/{entry.zsize} bytes used{pad_note}")

    # ---------- Test path #2: full repack ----------

    def repack_full(self, streamed_path: str, output_path: str, replacements_by_entry_name: Dict[str, str]):
        self.log(f"[Repack] Loading container: {os.path.basename(streamed_path)}")
        container = TangoContainer.load(streamed_path)

        raw_replacements: Dict[str, bytes] = {}
        for name, path in replacements_by_entry_name.items():
            entry = container.find_entry_by_name(name)
            if entry is None:
                self.log(f"[Repack] WARNING: entry '{name}' not found, skipping.")
                continue

            data = self._load_replacement_bytes(path)
            self.log(f"[Repack] Will replace '{entry.name}' ({entry.zsize} -> {len(data)} bytes).")
            raw_replacements[entry.name] = data

        if not raw_replacements:
            self.log("[Repack] WARNING: no valid replacements matched, output will be a byte-identical (relocated) copy.")

        self.log(f"[Repack] Writing new container to: {output_path}")
        container.repack_to(output_path, raw_replacements)
        self.log("[Repack] Done. All entries relocated and index rebuilt with recalculated offsets/sizes.")
        self.log(
            "[Repack] NOTE: only the .streamed side was rebuilt. If you also changed sample rate/channels/"
            "block-align relative to the original, you still need to patch the matching .bsnd metadata separately."
        )

    def list_entries(self, container_path: str):
        """Returns the loaded container's entries (with .name resolved) for UI listing."""
        container = TangoContainer.load(container_path)
        return container
