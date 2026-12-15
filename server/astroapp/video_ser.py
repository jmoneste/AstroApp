"""Stream uncompressed pixel frames into an atomically finalized SER file."""
import os
import struct
import time
import uuid

import numpy as np


COLORS = {None: 0, "RGGB": 8, "GRBG": 9, "GBRG": 10, "BGGR": 11, "RGB": 100}


class SerWriter:
    def __init__(self, path, width, height, depth, color, camera):
        self.path = path
        self.temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.part")
        self.depth = depth
        self.shape = (height, width, 3) if color == "RGB" else (height, width)
        self.timestamps = []
        stamp = int(time.time_ns()//100 + 621355968000000000)
        self.out = self.temporary.open("xb")
        self.out.write(struct.pack("<14s7I40s40s40s2Q", b"LUCAM-RECORDER", 0, COLORS[color], 0,
                                   width, height, depth, 0, b"", camera.encode()[:40], b"", stamp, stamp))

    def write(self, frame, stamp):
        if frame.shape != self.shape or frame.dtype.itemsize != self.depth // 8:
            raise ValueError("Video pixel format changed during recording")
        self.out.write(np.ascontiguousarray(frame, dtype="<u2" if self.depth == 16 else "u1").data)
        self.timestamps.append(stamp//100 + 621355968000000000)

    def close(self):
        try:
            if not self.timestamps:
                return None
            for stamp in self.timestamps:
                self.out.write(struct.pack("<Q", stamp))
            self.out.seek(38)
            self.out.write(struct.pack("<I", len(self.timestamps)))
            os.fchmod(self.out.fileno(), 0o664)
            self.out.flush()
            os.fsync(self.out.fileno())
            self.out.close()
            os.replace(self.temporary, self.path)
            return self.path
        finally:
            self.out.close()
            self.temporary.unlink(missing_ok=True)
