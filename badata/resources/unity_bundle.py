"""Small, streaming UnityFS reader used by the data extraction tools."""
from bisect import bisect_right
from functools import lru_cache
import io
from pathlib import Path

from UnityPy.helpers.CompressionHelper import decompress_lz4, decompress_lzma
from UnityPy.streams import EndianBinaryReader


def decompress(data, size, flags):
    mode = flags & 63
    if mode == 0:
        result = data
    elif mode == 1:
        result = decompress_lzma(data)
    elif mode in (2, 3):
        result = decompress_lz4(data, size)
    else:
        raise ValueError(f"Unsupported UnityFS compression: {mode}")
    if len(result) != size:
        raise ValueError("UnityFS decompressed size mismatch")
    return result


class Bundle:
    """Read UnityFS directory metadata and expose random reads over blocks."""

    def __init__(self, path):
        self.path = Path(path)
        self.file = self.path.open("rb")
        reader = EndianBinaryReader(self.file)
        if reader.read_string_to_null() != "UnityFS":
            raise ValueError("Expected a UnityFS bundle")
        self.format = reader.read_u_int()
        self.player = reader.read_string_to_null()
        self.engine = reader.read_string_to_null()
        bundle_size = reader.read_long()
        compressed_size = reader.read_u_int()
        uncompressed_size = reader.read_u_int()
        flags = reader.read_u_int()
        if bundle_size != self.path.stat().st_size:
            raise ValueError("UnityFS bundle size mismatch")
        if self.format >= 7:
            reader.align_stream(16)
        data_start = reader.Position
        if flags & 128:
            reader.Position = bundle_size - compressed_size
        info_bytes = decompress(reader.read_bytes(compressed_size), uncompressed_size, flags)
        if flags & 128:
            reader.Position = data_start
        if flags & 512:
            reader.align_stream(16)
        compressed_offset = reader.Position
        info = EndianBinaryReader(info_bytes)
        info.read_bytes(16)
        block_count = info.read_int()
        self.blocks, self.starts = [], []
        logical_offset = 0
        for _ in range(block_count):
            unpacked, packed, block_flags = info.read_u_int(), info.read_u_int(), info.read_u_short()
            self.starts.append(logical_offset)
            self.blocks.append((compressed_offset, packed, unpacked, block_flags))
            compressed_offset += packed
            logical_offset += unpacked
        self.nodes = []
        for _ in range(info.read_int()):
            self.nodes.append({
                "offset": info.read_long(), "size": info.read_long(),
                "flags": info.read_u_int(), "name": info.read_string_to_null(),
            })

    @lru_cache(maxsize=32)
    def block(self, index):
        offset, packed, unpacked, flags = self.blocks[index]
        self.file.seek(offset)
        return decompress(self.file.read(packed), unpacked, flags)

    def read(self, offset, size):
        chunks = []
        while size:
            index = bisect_right(self.starts, offset) - 1
            if index < 0:
                raise EOFError("Invalid UnityFS offset")
            block = self.block(index)
            start = offset - self.starts[index]
            count = min(size, len(block) - start)
            if count <= 0:
                raise EOFError("Invalid UnityFS range")
            chunks.append(block[start:start + count])
            offset += count
            size -= count
        return b"".join(chunks)


class NodeStream(io.RawIOBase):
    def __init__(self, bundle, node):
        super().__init__()
        self.bundle, self.node, self.position = bundle, node, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        base = 0 if whence == 0 else self.position if whence == 1 else self.node["size"]
        self.position = offset + base
        if self.position < 0:
            raise ValueError("Negative seek")
        return self.position

    def read(self, size=-1):
        remaining = max(0, self.node["size"] - self.position)
        size = remaining if size is None or size < 0 else min(size, remaining)
        data = self.bundle.read(self.node["offset"] + self.position, size)
        self.position += size
        return data
