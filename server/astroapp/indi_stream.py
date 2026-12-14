"""Frame INDI's rootless XML stream so a malformed message cannot drop the connection."""

import re


# Top-level INDI elements are vectors or empty control/status elements.
# Match quoted attributes so a slash or an angle bracket in a message
# attribute cannot be mistaken for the end of the XML element.
_TAG = re.compile(rb"""<(?:[A-Za-z][A-Za-z0-9]*Vector|getProperties|message|delProperty|enableBLOB)(?=[\s/>])""")
_OPEN_END = re.compile(rb"""(?:[^"'<>]|"[^"]*"|'[^']*')*(/?>)""")


class Frames:
    def __init__(self):
        self.buffer = bytearray()
        self.closing = None
        self.offset = 0

    def feed(self, chunk):
        self.buffer.extend(chunk)
        while self.buffer:
            if self.closing is None:
                start = _TAG.search(self.buffer)
                if start is None:
                    del self.buffer[:-32]
                    return
                if start.start():
                    del self.buffer[:start.start()]
                    start = _TAG.match(self.buffer)
                end = _OPEN_END.match(self.buffer, start.end())
                if end is None:
                    if len(self.buffer) > 65536:
                        del self.buffer[:start.end()]
                        continue
                    return
                if self.buffer[end.end()-2:end.end()] == b"/>":
                    frame = self.buffer[:end.end()]
                    del self.buffer[:end.end()]
                    yield frame
                    continue
                self.closing = b"</" + start.group()[1:] + b">"
                self.offset = end.end()
            end = self.buffer.find(self.closing, self.offset)
            if end < 0:
                self.offset = max(self.offset, len(self.buffer)-len(self.closing)+1)
                return
            end += len(self.closing)
            frame = self.buffer[:end]
            del self.buffer[:end]
            self.closing = None
            yield frame
