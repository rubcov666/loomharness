"""Verify local evidence references without sending the underlying files to a model."""

import hashlib
import os
from pathlib import Path
import re
import stat

from scratch import is_temporary


SHA256 = re.compile(r"[0-9a-fA-F]{64}")


class Evidence:
    def __init__(self, root, *, exclude=()):
        self.root = Path(root)
        self.exclude = {Path(path).resolve() for path in exclude}
        self.checked = set()
        self.digests = {}

    def verify(self, value, *, markers=()):
        item = {"path": value} if isinstance(value, str) else value
        if (not isinstance(item, dict) or set(item) - {"path", "line", "sha256", "contains"}
                or not isinstance(item.get("path"), str) or not item["path"].strip()):
            raise ValueError("Provide a local evidence path or a path reference with line, sha256 or contains.")
        name = item["path"]
        line, digest, phrase = (item.get(key) for key in ("line", "sha256", "contains"))
        if line is not None and (type(line) is not int or line < 1):
            raise ValueError("Evidence line needs a positive one-based number.")
        if digest is not None and (not isinstance(digest, str) or not SHA256.fullmatch(digest)):
            raise ValueError("Evidence sha256 needs a full SHA-256.")
        if phrase is not None and (not isinstance(phrase, str) or not phrase):
            raise ValueError("Evidence contains needs nonempty text.")
        digest = digest.lower() if digest else None
        try:
            source = self.root / name
            path = source.resolve(strict=True)
            if is_temporary(source) or is_temporary(path):
                raise ValueError(f"Save durable evidence outside .loomharness/tmp: {name}")
            info = path.stat()
            if path in self.exclude:
                raise ValueError(f"Evidence cannot refer to its own declaration: {name}")
            if not stat.S_ISREG(info.st_mode) or not info.st_size:
                raise ValueError(f"Evidence is not a nonempty regular file: {name}")
            identity = (path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            key = (identity, line, digest, phrase, tuple(markers))
            if key in self.checked:
                return
            with path.open("rb") as stream:
                opened = os.fstat(stream.fileno())
                if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                    raise ValueError(f"Evidence changed while opening: {name}")
                if digest and identity not in self.digests:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                        raise ValueError(f"Evidence SHA-256 differs: {name}")
                    stream.seek(0)
                elif digest and self.digests[identity] != digest:
                    raise ValueError(f"Evidence SHA-256 differs: {name}")
                self._verify_stream(stream, name, line, digest, phrase, markers)
                end = os.fstat(stream.fileno())
                if (end.st_size, end.st_mtime_ns, end.st_ctime_ns) != (info.st_size, info.st_mtime_ns, info.st_ctime_ns):
                    raise ValueError(f"Evidence changed during verification: {name}")
        except (OSError, RuntimeError) as error:
            raise ValueError(f"Unreadable local evidence: {name}") from error
        self.checked.add(key)
        if digest:
            self.digests[identity] = digest

    @staticmethod
    def _verify_stream(stream, name, line, digest, phrase, markers):
        tokens = [marker.lower().encode("ascii") for marker in markers if marker != digest]
        checks = [re.compile(rb"(?<![a-f0-9])" + token + rb"(?![a-f0-9])") for token in tokens]
        literal = phrase.encode("utf-8") if phrase is not None else None
        if line is not None:
            data = next((raw for index, raw in enumerate(stream, 1) if index == line), None)
            if data is None or not data.strip():
                raise ValueError(f"Evidence line is missing or empty: {name}:{line}")
            if (literal and literal not in data) or (checks and any(not pattern.search(data.lower()) for pattern in checks)):
                raise ValueError(f"Expected evidence is missing: {name}:{line}")
            return
        if not (checks or literal):
            if not stream.read(1):
                raise ValueError(f"Evidence file is empty: {name}")
            return
        overlap = max(map(len, [*tokens, literal or b""])) + 1
        previous = b""
        truncated = False
        while True:
            chunk = stream.read(131072)
            data = previous + chunk
            if literal and literal in data:
                literal = None
            if checks:
                lowered = data.lower()
                checks = [pattern for pattern in checks if not any(
                    match.end() < len(data) or not chunk for match in pattern.finditer(lowered, int(truncated)))]
            if not (checks or literal):
                return
            if not chunk:
                break
            truncated = truncated or len(data) > overlap
            previous = data[-overlap:]
        raise ValueError(f"Expected evidence is missing: {name}")
