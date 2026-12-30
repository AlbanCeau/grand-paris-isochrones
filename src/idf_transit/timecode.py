"""A day's stop times, coded small: on disk in a bundle's transit-<date>/, and for the web engine.

A bundle's ``arrivals`` and ``departures`` are two int32 per stop of each trip, in seconds (30 MB a day for the
whole region). Trips of a pattern mostly repeat each other, and a vehicle mostly leaves when it arrives, so:

- arrivals are coded as ``arrival_codes``: per trip its hops (the first arrival, then the time from each stop to
  the next), minus the previous trip's hops;
- departures are coded as ``dwell``: the departure minus the arrival.

Both are then deflated (zlib): 0.7 MB a day. The coding is exact: ``decode`` gives back the arrays, element for
element. The files hold no date and no name, so the same timetable always gives the same bytes.

The web engine stages the same two arrays (static_site.encode_transit, decoded by wasm.rs transit_build).
"""

from __future__ import annotations

import io
import zlib
from pathlib import Path

import numpy as np

PACKED = ("arrival_codes", "dwell")  # the files <name>.npy.z of a packed day
PLAIN = ("arrivals", "departures")  # the arrays they stand for (<name>.npy before)


def _patterns(po: np.ndarray, to: np.ndarray, nt: np.ndarray):
    """Each pattern with trips: where its times start, its trips and its stops."""
    for p in range(len(nt)):
        L, n = int(po[p + 1] - po[p]), int(nt[p])
        if n and L:
            yield int(to[p]), n, L


def _covered(po: np.ndarray, to: np.ndarray, nt: np.ndarray, size: int) -> bool:
    """Whether the patterns' times tile the array exactly, in order (what the coding relies on)."""
    at = 0
    for base, n, L in _patterns(po, to, nt):
        if base != at:
            return False
        at += n * L
    return at == size


def arrival_codes(po: np.ndarray, to: np.ndarray, nt: np.ndarray, arr: np.ndarray) -> np.ndarray:
    """Arrivals coded for deflate (``arrivals`` and wasm.rs transit_build decode): per trip its
    hops (the first arrival, then the time from each stop to the next), minus
    the previous trip's hops (trips of a pattern mostly repeat them)."""
    out = np.empty(len(arr), np.int64)
    for base, n, L in _patterns(po, to, nt):
        A = arr[base:base + n * L].astype(np.int64).reshape(n, L)
        D = np.diff(A, axis=1, prepend=0)
        D[1:] -= D[:-1].copy()
        out[base:base + n * L] = D.ravel()
    return out


def arrivals(po: np.ndarray, to: np.ndarray, nt: np.ndarray, codes: np.ndarray) -> np.ndarray:
    """The arrivals ``arrival_codes`` was given (int32)."""
    out = np.empty(len(codes), np.int32)
    for base, n, L in _patterns(po, to, nt):
        D = codes[base:base + n * L].astype(np.int64).reshape(n, L)
        out[base:base + n * L] = D.cumsum(axis=0).cumsum(axis=1).ravel()
    return out


def encode(t: dict) -> dict[str, np.ndarray]:
    """``arrival_codes`` and ``dwell`` (int32) of a day's arrays. Raises where they could not give the times back."""
    po, to, nt = t["pattern_offsets"], t["time_offsets"], t["n_trips"]
    arr, dep = np.asarray(t["arrivals"]), np.asarray(t["departures"])
    if arr.dtype != np.int32 or dep.dtype != np.int32 or arr.shape != dep.shape or arr.ndim != 1:
        raise ValueError(f"stop times are not two int32 rows of one length: {arr.dtype}{arr.shape}, {dep.dtype}{dep.shape}")
    if not _covered(po, to, nt, len(arr)):
        raise ValueError("the patterns' trips do not tile the stop times in order")
    codes, dwell = arrival_codes(po, to, nt, arr), dep.astype(np.int64) - arr
    for name, x in (("arrival_codes", codes), ("dwell", dwell)):
        if len(x) and (x.min() < np.iinfo(np.int32).min or x.max() > np.iinfo(np.int32).max):
            raise ValueError(f"{name} outside int32")
    return {"arrival_codes": codes.astype(np.int32), "dwell": dwell.astype(np.int32)}


def decode(t: dict, codes: np.ndarray, dwell: np.ndarray) -> dict[str, np.ndarray]:
    """``arrivals`` and ``departures`` (int32) from their coded form and the day's pattern arrays."""
    arr = arrivals(t["pattern_offsets"], t["time_offsets"], t["n_trips"], codes)
    return {"arrivals": arr, "departures": (arr.astype(np.int64) + dwell).astype(np.int32)}


def pack(a: np.ndarray) -> bytes:
    """An array as a deflated .npy (its type and shape inside)."""
    f = io.BytesIO()
    np.save(f, np.ascontiguousarray(a))
    return zlib.compress(f.getvalue(), 9)


def unpack(raw: bytes) -> np.ndarray:
    return np.load(io.BytesIO(zlib.decompress(raw)))


def is_packed(folder: Path) -> bool:
    return (Path(folder) / f"{PACKED[0]}.npy.z").exists()


def save(folder: Path, packed: bool | None = None, **arrays) -> None:
    """A day's arrays into ``folder``: one .npy each, the stop times packed (<name>.npy.z of PACKED), after
    checking that they decode to the arrays given. ``packed`` False (default: settings.Runtime.pack): one .npy each too."""
    from .settings import current

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if not (current().runtime.pack if packed is None else packed):
        for k, v in arrays.items():
            np.save(folder / f"{k}.npy", np.ascontiguousarray(v))
        return
    coded = encode(arrays)
    back = decode(arrays, **{"codes": coded["arrival_codes"], "dwell": coded["dwell"]})
    for k in PLAIN:
        if not np.array_equal(back[k], arrays[k]):
            raise ValueError(f"{k} does not survive the coding")
    for k, v in arrays.items():
        if k not in PLAIN:
            np.save(folder / f"{k}.npy", np.ascontiguousarray(v))
    for k, v in coded.items():
        (folder / f"{k}.npy.z").write_bytes(pack(v))


def load(folder: Path, mmap: bool = True) -> dict[str, np.ndarray]:
    """A day's arrays from ``folder``, ``arrivals`` and ``departures`` among them, whether its stop times are packed
    or plain (a bundle written before the packing, R5's reference bundles)."""
    folder = Path(folder)
    out = {p.stem: np.load(p, mmap_mode="r" if mmap else None) for p in folder.glob("*.npy")}
    if is_packed(folder):
        out |= decode(out, *(unpack((folder / f"{k}.npy.z").read_bytes()) for k in PACKED))
    return out


def plain_bytes(folder: Path) -> dict[str, bytes]:
    """The .npy files a packed day stands for, by name (``arrivals.npy``, ``departures.npy``): the bytes np.save
    writes, what the recorded digests of R5's bundles were taken from."""
    folder = Path(folder)
    if not is_packed(folder):
        return {}
    pats = {k: np.load(folder / f"{k}.npy") for k in ("pattern_offsets", "time_offsets", "n_trips")}
    out = {}
    for k, v in decode(pats, *(unpack((folder / f"{n}.npy.z").read_bytes()) for n in PACKED)).items():
        f = io.BytesIO()
        np.save(f, v)
        out[f"{k}.npy"] = f.getvalue()
    return out
