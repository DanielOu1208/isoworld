"""Small durable-file and content-identity primitives shared by v2."""

from contextlib import contextmanager
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile

import numpy as np


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def file_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def array_hash(value):
    a = np.ascontiguousarray(value)
    h = hashlib.sha256(canonical({"shape": a.shape, "dtype": a.dtype.str}))
    h.update(a.tobytes())
    return h.hexdigest()


def code_hash(root=None):
    root = Path(root or Path(__file__).parent)
    return digest(
        {
            str(p.relative_to(root)): file_hash(p)
            for p in sorted(root.rglob("*.py"))
            if "__pycache__" not in p.parts
        }
    )


def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_bytes(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        fsync_dir(path.parent)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def atomic_json(path, value):
    atomic_bytes(path, canonical(value) + b"\n")


def atomic_npy(path, value):
    b = io.BytesIO()
    np.save(b, value, allow_pickle=False)
    atomic_bytes(path, b.getvalue())


def atomic_npz(path, **values):
    b = io.BytesIO()
    np.savez_compressed(b, **values)
    atomic_bytes(path, b.getvalue())


def read_json(path):
    return json.loads(Path(path).read_text())


@contextmanager
def locked(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def tile_key(x, y):
    return f"{int(x)},{int(y)}"


def tile_xy(key):
    return tuple(map(int, key.split(",")))


def camera_identity(value):
    if value is None:
        return None  # permitted only by the mock backend
    if isinstance(value, (list, tuple)):
        value = dict(zip(("lat", "lon", "mpp"), value))
    if (
        not all(value.get(k) is not None for k in ("lat", "lon", "mpp"))
        or value["mpp"] <= 0
    ):
        raise ValueError("camera identity requires lat/lon and positive mpp")
    return dict(value)


def safe_relative(root, name):
    root = Path(root).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"path leaves bundle: {name}")
    return path
