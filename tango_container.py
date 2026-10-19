"""
tango_container.py

Parser/serializer for The Evil Within's .streamed / .tangoresource containers.
Everything we don't need to modify (pre-header dummy table, the "skip" block,
raw name block bytes) is kept verbatim so re-serialization is byte-faithful
except for the parts we intentionally changed.
"""

import os
import struct
from dataclasses import dataclass, field
from typing import Optional, List, Dict


@dataclass
class TangoFileEntry:
    index: int
    name_idx: int
    name: Optional[str]
    file_offset: int
    zsize: int
    size: int


class TangoContainer:
    def __init__(self):
        self.source_path: str = ""
        self.is_tangoresource: bool = False

        self.signature: bytes = b""
        self.preheader_raw: bytes = b""

        self.files_count: int = 0
        self.dummy1_raw: bytes = b""
        self.dummy2_raw: bytes = b""
        self.num1: int = 0
        self.num2: int = 0
        self.skip_block_raw: bytes = b""

        self.names_size: int = 0
        self.names_count: int = 0
        self.names: List[str] = field(default_factory=list)
        self.name_block_raw: bytes = b""

        self.entries: List[TangoFileEntry] = []
        self.original_file_length: int = 0

    # ---------- Big-endian helpers ----------

    @staticmethod
    def _read_be_u32(f) -> int:
        data = f.read(4)
        if len(data) < 4:
            raise EOFError("Not enough bytes for UInt32.")
        return struct.unpack(">I", data)[0]

    @staticmethod
    def _write_be_u32(f, value: int):
        f.write(struct.pack(">I", value & 0xFFFFFFFF))

    @staticmethod
    def _reverse_u32(value: int) -> int:
        b = value.to_bytes(4, "big")
        return int.from_bytes(b[::-1], "big")

    # ---------- Parsing ----------

    @classmethod
    def load(cls, path: str) -> "TangoContainer":
        c = cls()
        c.source_path = path
        c.is_tangoresource = path.lower().endswith(".tangoresource")
        c.names = []

        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            c.original_file_length = f.tell()
            f.seek(0)

            c.signature = f.read(4)
            if len(c.signature) < 4 or c.signature[1] != 0x94 or c.signature[2] != 0xAB or c.signature[3] != 0xCD:
                raise ValueError("Invalid signature (expected byte[1..3] = 94 AB CD).")

            if c.is_tangoresource:
                preheader_start = f.tell()
                header_files_count = cls._read_be_u32(f)
                for _ in range(header_files_count):
                    name_size1 = cls._reverse_u32(cls._read_be_u32(f))
                    f.read(name_size1)
                    name_size2 = cls._reverse_u32(cls._read_be_u32(f))
                    f.read(name_size2)
                    f.read(4)  # dummy
                preheader_end = f.tell()
                f.seek(preheader_start)
                c.preheader_raw = f.read(preheader_end - preheader_start)
            else:
                c.preheader_raw = b""

            index_offset = cls._read_be_u32(f)
            f.seek(index_offset)

            c.files_count = cls._read_be_u32(f)
            c.dummy1_raw = f.read(4)
            c.dummy2_raw = f.read(4)

            c.num1 = cls._read_be_u32(f)
            c.num2 = cls._read_be_u32(f)
            skip_len = (c.num1 + c.num2) * 2
            c.skip_block_raw = f.read(skip_len)

            c.names_size = cls._read_be_u32(f)
            c.names_count = cls._read_be_u32(f)
            name_block_start = f.tell()

            for _ in range(c.names_count):
                name_bytes = bytearray()
                while True:
                    b = f.read(1)
                    if not b:
                        raise EOFError("Incomplete name at end of file.")
                    if b == b"\x00":
                        break
                    name_bytes += b
                c.names.append(name_bytes.decode("utf-8", errors="replace"))

            names_end = name_block_start + c.names_size
            f.seek(name_block_start)
            c.name_block_raw = f.read(c.names_size)
            f.seek(names_end)

            for i in range(c.files_count):
                name_idx = cls._read_be_u32(f)
                file_offset = cls._read_be_u32(f)
                zsize = cls._read_be_u32(f)
                size = cls._read_be_u32(f)
                name = c.names[name_idx] if name_idx < len(c.names) else None
                c.entries.append(TangoFileEntry(i, name_idx, name, file_offset, zsize, size))

        return c

    # ---------- Data access ----------

    def read_raw_entry_data(self, entry: TangoFileEntry) -> bytes:
        """Reads the raw (still possibly compressed) bytes for an entry, untouched."""
        with open(self.source_path, "rb") as f:
            f.seek(entry.file_offset)
            data = f.read(entry.zsize)
            if len(data) < entry.zsize:
                raise EOFError(f"Could not read full data for entry '{entry.name}'.")
            return data

    def find_entry_by_name(self, name: str) -> Optional[TangoFileEntry]:
        name_lower = name.lower()
        for e in self.entries:
            if e.name is not None and e.name.lower() == name_lower:
                return e
        return None

    # ---------- Serialization ----------

    def repack_to(self, output_path: str, replacements: Optional[Dict[str, bytes]] = None):
        """
        Rewrites the container to output_path, relocating and resizing any entries
        present in `replacements` (name -> raw uncompressed bytes to inject). All
        other entries are copied through untouched (still possibly compressed
        exactly as before).
        """
        replacements = replacements or {}

        with open(output_path, "wb") as f:
            f.write(self.signature)
            if self.is_tangoresource:
                f.write(self.preheader_raw)

            index_offset_field_pos = f.tell()
            self._write_be_u32(f, 0)  # placeholder, patched at the end

            for entry in self.entries:
                replaced = entry.name is not None and entry.name in replacements
                data = replacements[entry.name] if replaced else self.read_raw_entry_data(entry)

                new_offset = f.tell()
                f.write(data)

                entry.file_offset = new_offset
                if replaced:
                    entry.zsize = len(data)
                    entry.size = len(data)  # stored uncompressed (zsize == size)
                # else: zsize/size stay exactly as they were, data copied verbatim

            index_start = f.tell()

            self._write_be_u32(f, self.files_count)
            f.write(self.dummy1_raw)
            f.write(self.dummy2_raw)
            self._write_be_u32(f, self.num1)
            self._write_be_u32(f, self.num2)
            f.write(self.skip_block_raw)
            self._write_be_u32(f, self.names_size)
            self._write_be_u32(f, self.names_count)
            f.write(self.name_block_raw)

            for entry in self.entries:
                self._write_be_u32(f, entry.name_idx)
                self._write_be_u32(f, entry.file_offset)
                self._write_be_u32(f, entry.zsize)
                self._write_be_u32(f, entry.size)

            f.seek(index_offset_field_pos)
            self._write_be_u32(f, index_start)

    def patch_in_place(self, entry: TangoFileEntry, new_raw_data: bytes, allow_padding: bool = True):
        """
        In-place patch: overwrites an entry's raw bytes directly in the source file
        without touching the index at all. Only possible when the new data is no
        larger than the entry's original zsize AND the entry was stored uncompressed
        (zsize == size). Smaller data is zero-padded to keep zsize identical.
        """
        if entry.zsize != entry.size:
            raise ValueError(
                f"Entry '{entry.name}' is stored compressed (zsize {entry.zsize} != size {entry.size}). "
                "In-place patching only supports originally-uncompressed entries. Use the full repack instead."
            )

        if len(new_raw_data) > entry.zsize:
            raise ValueError(
                f"New data ({len(new_raw_data)} bytes) is larger than the original slot "
                f"({entry.zsize} bytes) for '{entry.name}'. Use the full repack instead, "
                "or trim/re-encode the audio to fit."
            )

        to_write = new_raw_data
        if len(new_raw_data) < entry.zsize:
            if not allow_padding:
                raise ValueError("New data is smaller than the slot and padding is disabled.")
            to_write = new_raw_data + b"\x00" * (entry.zsize - len(new_raw_data))

        with open(self.source_path, "r+b") as f:
            f.seek(entry.file_offset)
            f.write(to_write)
