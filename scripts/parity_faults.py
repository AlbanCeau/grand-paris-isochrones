"""The test of the tests (ticket #83): which deliberate faults of the engine the small networks catch, and which
today's checks catch.

    uv run python scripts/parity_faults.py build                       # the engine with every fault in, one switched on at a time
                                                                       #   (--files backward.rs origin_walks.rs --work <other>:
                                                                       #   those of the backward pass)
    uv run python scripts/parity_faults.py cases <case folder>...      # the small networks against each fault
                                                                       #   (--at-most 300: a random part of those left)
    uv run python scripts/parity_faults.py slow <case folder>...       # again, with 30 s, those caught for taking 5 s
    uv run python scripts/parity_faults.py shaders <case folder>...    # the same for the GPU's programs
    uv run python scripts/parity_faults.py draw --sample 240           # faults of R5's part, at random, for today's checks:
    uv run python scripts/parity_faults.py cargo                       #   the crate's own tests
    uv run python scripts/parity_faults.py present                     #   the queries on the current network, replayed
    uv run python scripts/parity_faults.py rebuild --workers 2         #   the build of the current network (3 GB each)
    uv run python scripts/parity_faults.py table                       # what each caught, and the fewest cases

The faults (rust/parity_faults: a `<` for a `<=`, a condition forgotten, one second more...) go into a copy of the crate
under ``--work``, never into the engine. A run of a check without any fault lists the places of the code it reaches: a
fault elsewhere can't be caught by it, and isn't tried. A fault is caught when the check differs from R5's stored answers,
fails, crashes, or never ends (5 s).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CRATE = ROOT / "rust" / "idf_raptor"
FILES = ["raptor.rs", "propagation.rs", "streets.rs", "snap.rs", "prune.rs", "fine.rs", "query.rs", "gpu.rs", "gpu_raptor.rs",
         "build/link.rs", "build/transfers.rs", "build/trove.rs", "build/gtfs.rs", "build/timetable.rs", "build/osm.rs",
         "build/pbf.rs"]
N = 40_000  # fault.rs
SECONDS = int(os.environ.get("IDF_FAULT_SECONDS", "5"))  # a check that takes longer never ends (a case takes under one)
ENDLESS = "never ended"

# Functions outside stock R5's reach: the model's own (the timed rider, station entrances, IDFM's day), the web version's
# street blocks and master networks, the drawing of routes. Faults there are counted apart.
OURS = re.compile(r"rider|Rider|timed|Timed|keep_of|access_through|access_leg|direct_leg|end_coords|leg_coords|trace|Trace|coords"
                  r"|split_to_vertex|laea|tile_points|split_walks|route_minute|routes_all|route_to|cell_minutes|CellMinutes"
                  r"|change_walk|breakdown|StreetStore|SharedGrid|Blocks|Reader|Network|[Mm]ember|Compact|master|TransferMasks"
                  r"|reach_curves|tag|with_step|set_vertex|pair_geom|_ok$|path_to")
# and what R5 marks on the streets for cycling alone: no walk reads it
CYCLING = re.compile(r"stress_label|lts_level|speed_kmh|intersection_costs|opposite_bicycle|is_cycleway|is_sidewalk|type_label")


def _env(work: Path) -> dict:
    return {"CARGO_BUILD_JOBS": "4", **os.environ, "CARGO_TARGET_DIR": str(work / "target"), "CARGO_NET_OFFLINE": "true",
            "RUSTFLAGS": "-C link-arg=-undefined -C link-arg=dynamic_lookup -A warnings",
            "CARGO_PROFILE_RELEASE_LTO": "off", "CARGO_PROFILE_RELEASE_CODEGEN_UNITS": "16",
            "CARGO_PROFILE_RELEASE_OPT_LEVEL": "2", "CARGO_PROFILE_RELEASE_PANIC": "unwind"}


def _table(work: Path) -> list[dict]:
    lines = (work / "faults.tsv").read_text().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, x.split("\t"))) for x in lines[1:]]


def _blamed(spans: list[dict], sites: dict, skip: set) -> set:
    """The places a compiler error speaks of: the smallest around its main span, else around another, else those inside."""
    for main in (True, False):
        for s in spans:
            at = [x for x in sites.get(s["file_name"].removeprefix("src/"), []) if x[2] not in skip]
            around = [x for x in at if x[0] <= s["byte_start"] < x[1]]
            if s["is_primary"] == main and around:
                return {min(around, key=lambda x: x[1] - x[0])[2]}
    return {x[2] for s in spans for x in sites.get(s["file_name"].removeprefix("src/"), [])
            if s["byte_start"] <= x[0] < s["byte_end"]}


def build(work: Path, files: list[str]) -> None:
    """The copy, the faults in (in ``files``), those the compiler refuses taken out again, the extension and the test binary."""
    work.mkdir(parents=True, exist_ok=True)
    crate, env = work / "crate", _env(work)
    shutil.rmtree(crate, ignore_errors=True)
    shutil.copytree(CRATE, crate, ignore=shutil.ignore_patterns("target", ".DS_Store"))
    shutil.copy2(ROOT / "rust" / "parity_faults" / "src" / "fault.rs", crate / "src" / "fault.rs")
    (crate / "src" / "lib.rs").write_text("pub mod fault;\n" + (CRATE / "src" / "lib.rs").read_text())
    subprocess.run(["cargo", "build", "--release", "--quiet"], cwd=ROOT / "rust" / "parity_faults",
                   env={**os.environ, "CARGO_TARGET_DIR": str(work / "target-tool")}, check=True)
    tool, skip = work / "target-tool" / "release" / "parity_faults", set()
    for attempt in range(40):
        (work / "skip.txt").write_text("\n".join(map(str, sorted(skip))))
        subprocess.run([tool, CRATE / "src", crate / "src", work / "skip.txt", work / "faults.tsv", *files], check=True)
        r = subprocess.run(["cargo", "check", "--release", "--message-format=json"], cwd=crate, env=env, capture_output=True, text=True)
        sites = {}
        for f in _table(work):
            sites.setdefault(f["file"], []).append((int(f["out_start"]), int(f["out_end"]), int(f["site"])))
        bad, errors = set(), 0
        for line in r.stdout.splitlines():
            m = json.loads(line).get("message") if line.startswith("{") else None
            if not isinstance(m, dict) or m.get("level") != "error":
                continue
            errors += 1
            bad |= _blamed(m["spans"], sites, skip)
        print(f"attempt {attempt}: {errors} errors, {len(bad)} sites left as written", flush=True)
        if r.returncode == 0:
            break
        if not bad - skip:
            sys.exit(r.stderr[-3000:] + "\n".join(x for x in r.stdout.splitlines() if '"error"' in x)[:3000])
        skip |= bad
    _shaders(crate)
    subprocess.run(["cargo", "build", "--release", "--quiet"], cwd=crate, env=env, check=True)
    (work / "site").mkdir(exist_ok=True)
    shutil.copy2(work / "target" / "release" / "libidf_raptor.dylib", work / "site" / "idf_raptor.abi3.so")
    r = subprocess.run(["cargo", "test", "--release", "--lib", "--no-run", "--message-format=json"], cwd=crate, env=env,
                       capture_output=True, text=True, check=True)
    exe = [json.loads(x).get("executable") for x in r.stdout.splitlines() if x.startswith("{")]
    shutil.copy2([x for x in exe if x][-1], work / "cargo-tests")
    faults = _table(work)
    ours = sum(bool(OURS.search(f["function"])) for f in faults)
    print(f"{len(faults)} faults in {len({f['site'] for f in faults})} places, {ours} of them outside R5's reach; "
          f"{len(skip)} places left as written")


SHADER_EDITS = [(r" < ", " <= "), (r" <= ", " < "), (r" > ", " >= "), (r" >= ", " > "), (r" == ", " != "), (r"\bmin\(", "max("),
                (r" \+ ", " - "), (r" - ", " + "), (r" && ", " || "), (r" \|\| ", " && "), (r"\b60\b", "61"), (r"\b1u\b", "2u"),
                (r"\batomicMin\(", "atomicMax("), (r"\b0u\b", "1u")]


def _shaders(crate: Path) -> None:
    """The shaders go through ``fault::shader``: one edit of one of them, from IDF_FAULT_SHADER (file:offset:length:text)."""
    for file in ("gpu.rs", "gpu_raptor.rs"):
        p = crate / "src" / file
        p.write_text(re.sub(r"Wgsl\((SHADER\w*)\.into\(\)\)", rf'Wgsl(crate::fault::shader("{file}/\1", \1).into())', p.read_text()))
    p = crate / "src" / "fault.rs"
    p.write_text(p.read_text() + '''
pub fn shader(name: &str, text: &str) -> String {
    let Ok(e) = std::env::var("IDF_FAULT_SHADER") else { return text.to_string() };
    let mut p = e.splitn(4, ':');
    let (n, a, l, new) = (p.next().unwrap(), p.next().unwrap(), p.next().unwrap(), p.next().unwrap());
    if n != name {
        return text.to_string();
    }
    let (a, l): (usize, usize) = (a.parse().unwrap(), l.parse().unwrap());
    format!("{}{new}{}", &text[..a], &text[a + l..])
}
''')


def shader_faults() -> list[dict]:
    out = []
    for file in ("gpu.rs", "gpu_raptor.rs"):
        for name, text in re.findall(r'const (SHADER\w*): &str = r#"(.*?)"#;', (CRATE / "src" / file).read_text(), re.S):
            code = re.sub(r"//[^\n]*", lambda m: " " * len(m[0]), text)  # comments keep their length
            for find, new in SHADER_EDITS:
                for m in re.finditer(find, code):
                    line = text[text.rfind("\n", 0, m.start()) + 1:text.find("\n", m.end())].strip()
                    out.append(dict(edit=f"{file}/{name}:{m.start()}:{len(m[0])}:{new}", kind=f"{m[0].strip()} as {new.strip()}",
                                    file=file, function=name, before=line))
    return out


# --------------------------------------------------------------------------- #
# The small networks
# --------------------------------------------------------------------------- #
class Faults:
    """The switch, in the extension this process loaded."""

    def __init__(self):
        import idf_raptor

        self.lib = ctypes.CDLL(idf_raptor.__file__)
        self.lib.fault_hits.argtypes = [ctypes.c_void_p, ctypes.c_size_t]

    def set(self, i: int) -> None:
        self.lib.fault_set(ctypes.c_uint32(i))

    def hits(self) -> np.ndarray:
        out = np.zeros(N, np.uint8)
        self.lib.fault_hits(out.ctypes.data, N)
        return np.flatnonzero(out)


def worker(job: Path) -> None:
    """One process: each (fault, case) of the job's list, a line before and one after (a crash leaves only the first).
    The GPU's code against its own path, the rest against the others."""
    from idf_transit import parity

    faults = Faults()
    gpu = {int(f["id"]) for f in _table(job.parent) if f["file"].startswith("gpu")}
    cpu_paths = tuple(p for p in parity.PATHS if p != "gpu")
    signal.signal(signal.SIGALRM, signal.SIG_DFL)  # ends the process, whatever Rust is doing
    for fault, case in json.loads(job.read_text()):
        print(json.dumps(["start", fault, case]), flush=True)
        faults.set(fault)
        signal.alarm(SECONDS)
        try:
            d = parity.check(Path(case), paths=("gpu",) if fault in gpu else cpu_paths, first=True)
        except BaseException as e:  # noqa: BLE001 - a Rust panic is one
            d = [f"{type(e).__name__}: {str(e)[:150]}"]
        signal.alarm(0)
        faults.set(0)
        print(json.dumps(["end", fault, case, d[0] if d else ""]), flush=True)


def reached(case: Path) -> np.ndarray:
    """The sites a case reaches without any fault; it must be identical to R5."""
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); from pathlib import Path; import runpy\n"
            "m = runpy.run_path(sys.argv[2], run_name='faults'); f = m['Faults'](); f.hits()\n"
            "from idf_transit import parity; d = parity.check(Path(sys.argv[3])); print(json.dumps([d, f.hits().tolist()]))")
    r = subprocess.run([sys.executable, "-c", code, str(Path(sys.path[0])), __file__, str(case)], capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stderr[-2000:])
    d, h = json.loads(r.stdout.splitlines()[-1])
    if d:
        sys.exit(f"{case.name} differs from R5 without any fault: {d[:3]}")
    return np.array(h)


def run_pairs(work: Path, pairs: list, workers: int, kind: str = "worker", more: tuple = ()) -> dict:
    """{(fault, case): what differed first, or ""}, over a few processes, started again after a crash."""
    todo = [pairs[k::workers] for k in range(workers)]
    out, live = {}, {}
    env = {**os.environ, "PYTHONPATH": f"{work / 'site'}:{os.environ.get('PYTHONPATH', '')}"}

    def start(k):
        if not todo[k]:
            return
        job = work / f"job-{k}.json"
        job.write_text(json.dumps(todo[k]))
        log = open(work / f"job-{k}.out", "w+")  # noqa: SIM115
        live[k] = (subprocess.Popen([sys.executable, __file__, kind, str(job), *more], stdout=log, stderr=subprocess.DEVNULL, env=env), log)

    for k in range(workers):
        start(k)
    while live:
        time.sleep(0.2)
        for k, (p, log) in list(live.items()):
            if p.poll() is None:
                continue
            log.seek(0)
            begun = None
            done = 0
            for line in log:
                x = json.loads(line)
                if x[0] == "ready":
                    out["ready"] = x[1:]
                elif x[0] == "start":
                    begun = (x[1], x[2])
                else:
                    out[(x[1], x[2])], begun = x[3], None
                    done += 1
            log.close()
            del live[k]
            if begun is not None:
                out[begun] = ENDLESS if p.returncode == -signal.SIGALRM else f"crashed ({p.returncode})"
                done += 1
            elif p.returncode and not done:
                sys.exit(f"a worker failed before its first check: {p.returncode}")
            todo[k] = todo[k][done:]
            start(k)
    return out


def share(caught: int, tried: int) -> str:
    """A share and its 95% interval (Wilson's)."""
    if not tried:
        return "none tried"
    p, z = caught / tried, 1.96
    d, half = 1 + z * z / tried, z * (p * (1 - p) / tried + z * z / 4 / tried**2) ** 0.5
    return f"{100 * p:.1f}% ({100 * (p + z * z / 2 / tried - half) / d:.1f} to {100 * (p + z * z / 2 / tried + half) / d:.1f})"


def cases(work: Path, folders: list[Path], workers: int, every: bool, at_most: int | None = None) -> None:
    """The faults each case reaches, tried on it. ``every``: on every case, to choose the fewest; else a fault caught is
    not tried again. ``at_most``: that many of them, drawn at random (seed 83), which gives the share the case catches."""
    faults = [f for f in _table(work) if scope(f)]
    os.environ["PYTHONPATH"] = f"{work / 'site'}:{os.environ.get('PYTHONPATH', '')}"
    store = work / "cases.json"
    known = json.loads(store.read_text()) if store.exists() else {}
    for folder in folders:
        t = time.perf_counter()
        hit = set(reached(folder).tolist())
        mine = [int(f["id"]) for f in faults if int(f["site"]) in hit]
        caught = {i for c in known.values() for i, d in c["caught"].items()} if not every else set()
        pairs = [(i, str(folder)) for i in mine if str(i) not in caught]
        left = len(pairs)
        if at_most and left > at_most:
            pairs = [pairs[k] for k in sorted(np.random.default_rng(83).choice(left, at_most, replace=False))]
        got = run_pairs(work, pairs, workers)
        known[folder.name] = dict(reached=mine, tried=[i for i, _ in pairs], left=left,
                                  caught={str(i): d for (i, _), d in got.items() if d})
        store.write_text(json.dumps(known))
        n = len(known[folder.name]["caught"])
        print(f"{folder.name}: {len(mine)} of {len(faults)} faults reached, {left} left, {len(pairs)} tried, {n} caught"
              f"{', ' + share(n, len(pairs)) + ' of those left' if len(pairs) < left else ''}, {time.perf_counter() - t:.0f} s", flush=True)


def slow(work: Path, folders: list[Path], workers: int) -> None:
    """The faults caught only for being slow, tried again with 30 s each: a busy or sleeping machine makes any check slow."""
    os.environ["IDF_FAULT_SECONDS"] = "30"
    os.environ["PYTHONPATH"] = f"{work / 'site'}:{os.environ.get('PYTHONPATH', '')}"
    store = work / "cases.json"
    known = json.loads(store.read_text())
    for folder in folders:
        caught = known[folder.name]["caught"]
        again = [i for i, d in caught.items() if d == ENDLESS]
        for (i, _), d in run_pairs(work, [(int(i), str(folder)) for i in again], workers).items():
            caught[str(i)] = "never ended, 30 s" if d == ENDLESS else d
        known[folder.name]["caught"] = {i: d for i, d in caught.items() if d}
        still = sum(caught[i] == "never ended, 30 s" for i in again)
        print(f"{folder.name}: {len(again)} slow ones, {still} never end in 30 s, {sum(not caught[i] for i in again)} not caught after all, "
              f"{sum(caught[i] not in ('', 'never ended, 30 s') for i in again)} differ", flush=True)
        store.write_text(json.dumps(known))


def scope(f: dict) -> bool:
    """Whether a fault is in the part ported from R5 that can decide a minute."""
    return not OURS.search(f["function"]) and not CYCLING.search(f["function"])


def table(work: Path, name_of_record: str | None = None, note: str = "") -> dict:
    """What each check caught, of the faults in R5's part, and the fewest cases that catch as much as all of them."""
    faults = {f["id"]: f for f in _table(work) if scope(f)}
    load = lambda n: json.loads((work / n).read_text()) if (work / n).exists() else None  # noqa: E731
    known = load("cases.json") or {}
    got = {c: {i for i in v["caught"] if i in faults} for c, v in known.items()}
    slow_only = {i for v in known.values() for i, d in v["caught"].items() if d.startswith(ENDLESS)}
    slow_only -= {i for v in known.values() for i, d in v["caught"].items() if not d.startswith(ENDLESS)}
    small, reached = set().union(*got.values()), {str(i) for v in known.values() for i in v["reached"]} & set(faults)
    out = dict(faults=len(faults), reached=len(reached), caught=len(small), only_by_never_ending=len(slow_only & small), order=[], checks={})
    left = set(small)
    while left:  # greedy: the case that adds most
        c = max(got, key=lambda c: (len(got[c] & left), c))
        left -= got[c]
        out["order"].append([c, len(small) - len(left)])
    sample = {str(i) for i in load("sample.json") or []}
    today = set()
    for name in ("cargo", "present", "rebuild"):
        r = load(f"{name}.json")
        if r:
            got_here = set(r["caught"]) & sample
            today |= got_here
            out["checks"][name] = dict(tried=len(sample & {str(i) for i in r["tried"]}), caught=len(got_here))
    out["sample"] = dict(faults=len(sample), today=len(today), small=len(sample & small), both=len(today & small),
                         only_today=sorted(map(int, today - small)), only_small=sorted(map(int, (sample & small) - today)),
                         none=sorted(map(int, sample - small - today)))
    by = {}
    for i, f in faults.items():
        x = by.setdefault(f["file"], [0, 0, 0])
        x[0], x[1], x[2] = x[0] + 1, x[1] + (i in reached), x[2] + (i in small)
    out["files"] = by
    print(f"{len(faults)} faults in R5's part, {len(reached)} reached by the small networks, {len(small)} caught "
          f"({len(slow_only & small)} of them only by never ending)")
    for c, n in out["order"]:
        print(f"  {c}: {n} caught so far")
    for k, v in by.items():
        print(f"  {k:20} {v[0]:5} faults {v[1]:5} reached {v[2]:5} caught")
    for k, v in out["checks"].items():
        print(f"{k}: {v['caught']} caught of the {v['tried']} it reaches in the sample")
    x = out["sample"]
    print(f"sample of {x['faults']}: today's checks {x['today']}, small networks {x['small']}, both {x['both']}, "
          f"only today's {len(x['only_today'])}, neither {len(x['none'])}")
    read = load("read.json") or {}  # the sample's faults that nothing small caught, read by hand: id -> [same, ours or gap, why]
    if read:
        can = {i for i in sample if read.get(i, ["gap"])[0] == "gap" or i in small}
        x["read"] = {k: sum(v[0] == k for i, v in read.items() if i not in small) for k in ("same", "ours", "gap")}
        x["can_change_a_minute"] = dict(faults=len(can), today=len(today & can), small=len(small & can), both=len(today & small & can),
                                        none=len(can - today - small))
        print(f"of the {len(can)} that can change a minute: {x['can_change_a_minute']}, the others: {x['read']}")
    (work / "table.json").write_text(json.dumps(out))
    if name_of_record:
        from idf_transit.results import record

        rows = [dict(file=v, faults=n[0], reached=n[1], caught=n[2]) for v, n in by.items()]
        x.pop("only_small"), x.pop("none"), x.pop("only_today")
        uncaught = [dict(file=faults[i]["file"], line=int(faults[i]["line"]), change=faults[i]["kind"], text=faults[i]["before"][:80],
                         caught_by_todays=i in today, read=read[i][0], why=read[i][1]) for i in sorted(sample - small, key=int) if i in read]
        record(name_of_record, {k: out[k] for k in ("faults", "reached", "caught", "only_by_never_ending")} | (dict(sample=x) if sample else {}),
               dict(cases=[dict(case=c, caught_so_far=n, tried=len(known[c]["tried"]), left=known[c].get("left", len(known[c]["tried"])))
                           for c, n in out["order"]], checks=[dict(check=k, **v) for k, v in out["checks"].items()],
                    files=rows, uncaught=uncaught), note=note)
    return out


def shaders(work: Path, folders: list[Path], workers: int) -> None:
    """The shaders' faults: a process each (the GPU's programs are compiled once per process)."""
    from concurrent.futures import ThreadPoolExecutor

    code = ("import sys, signal; from pathlib import Path; from idf_transit import parity\n"
            "signal.alarm(30)\n"
            "for c in sys.argv[1:]:\n"
            "    d = parity.check(Path(c), paths=('gpu',), first=True)\n"
            "    if d: print('CAUGHT', d[0]); break\n"
            "else: print('MISSED')")
    env = {**os.environ, "PYTHONPATH": f"{work / 'site'}:{os.environ.get('PYTHONPATH', '')}"}

    def one(f):
        r = subprocess.run([sys.executable, "-c", code, *map(str, folders)], env={**env, "IDF_FAULT_SHADER": f["edit"]},
                           capture_output=True, text=True)
        last = (r.stdout.splitlines() or [""])[-1]
        return {**f, "caught": last[7:] if last.startswith("CAUGHT") else "" if last == "MISSED" else f"failed ({r.returncode})"}

    with ThreadPoolExecutor(workers) as pool:
        out = list(pool.map(one, shader_faults()))
    (work / "shaders.json").write_text(json.dumps(out, indent=0))
    print(f"{sum(bool(f['caught']) for f in out)} of {len(out)} shader faults caught")


# --------------------------------------------------------------------------- #
# Today's checks
# --------------------------------------------------------------------------- #
def draw(work: Path, sample: int) -> None:
    """The faults today's checks are tried on: they take too long for all of them. The small networks have them all."""
    ids = [int(f["id"]) for f in _table(work) if scope(f)]
    (work / "sample.json").write_text(json.dumps(sorted(np.random.default_rng(0).choice(ids, sample, replace=False).tolist())))


def _to_try(work: Path, sites, only: Path | None) -> tuple[list[int], list[tuple[int, str]]]:
    """The faults at the places reached, and those of them in the sample (or in ``only``), with their places."""
    at = set(sites)
    mine = {int(f["id"]): f["site"] for f in _table(work) if int(f["site"]) in at}
    return list(mine), [(i, mine[i]) for i in json.loads((only or work / "sample.json").read_text()) if i in mine]


def _keep(work: Path, name: str, only: Path | None, mine: list, tried: list, caught: dict, t: float) -> None:
    (work / f"{name}{'-' + only.stem if only else ''}.json").write_text(json.dumps(dict(
        reached=mine, tried=[i for i, _ in tried], caught={str(i): d for i, d in caught.items()})))
    print(f"{name}: {len(mine)} faults reached, {len(tried)} tried, {len(caught)} caught, {time.perf_counter() - t:.0f} s", flush=True)


def cargo(work: Path, workers: int, only: Path | None) -> None:
    """The crate's own tests (``cargo test --release --lib``)."""
    from concurrent.futures import ThreadPoolExecutor

    exe, hits = work / "cargo-tests", work / "cargo-hits"
    run = lambda env: subprocess.run([exe, "--test-threads", "1", "-q"], env={**os.environ, **env}, capture_output=True,  # noqa: E731
                                     timeout=60 + 60 * bool(env.get("IDF_FAULT_HITS")))
    t = time.perf_counter()
    if run({"IDF_FAULT_HITS": str(hits)}).returncode:
        sys.exit("the crate's tests fail without any fault")
    print(f"the crate's tests: {time.perf_counter() - t:.1f} s", flush=True)
    mine, tried = _to_try(work, np.flatnonzero(np.frombuffer(hits.read_bytes(), np.uint8)).tolist(), only)

    def one(x):
        try:
            return x[0], "a test fails" if run({"IDF_FAULT": str(x[0])}).returncode else ""
        except subprocess.TimeoutExpired:
            return x[0], ENDLESS

    with ThreadPoolExecutor(workers) as pool:
        caught = {i: c for i, c in pool.map(one, tried) if c}
    _keep(work, "cargo", only, mine, tried, caught, t)


class Present:
    """The queries of ``verify_fastraptor.py`` (its sweep, ``--hard`` and random access stops) and of
    ``engine_regression.py``, on the current network's bundle, one core: what they would see of a fault, if R5's minutes
    were the unfaulted engine's (the checks passed). Fewer origins per variant than theirs, the same variants."""

    HARD = [(48.8620, 2.3470), (49.0040, 2.5710), (48.8330, 2.4140), (48.5600, 3.2990), (48.4100, 2.6500)]

    def __init__(self, origins: int):
        import datetime as dt

        import idf_raptor

        from idf_transit import bundle
        from idf_transit.census import load_grid

        self.b = b = bundle.load("current")  # at its own boarding wait: its change times were made for it
        b._gpu = False
        self.idf, self.day = idf_raptor, b.day
        g = load_grid()
        c = g.geometry.centroid.to_crs(4326)
        lat, lon, w = c.y.to_numpy(), c.x.to_numpy(), (g["pop"] + g["jobs"]).to_numpy(float)
        rng = np.random.default_rng(1)
        pick = np.r_[rng.choice(len(g), origins // 2, replace=False, p=w / w.sum()), rng.choice(len(g), origins - origins // 2, replace=False)]
        at = [(float(lat[i]), float(lon[i])) for i in pick]
        few = at[:2] + at[-2:]
        q = dict(h=8 * 60, window=60, trip=90, rides=8, kmh=4.8, walk=60, pct=(50,), off=())
        rail = ("bus",)
        sweep = ([dict(h=h) for h in (270, 300, 390, 720, 1050, 1350, 1430)] + [dict(window=x) for x in (1, 5, 15, 120)]
                 + [dict(rides=x) for x in (1, 2, 3, 4)] + [dict(trip=x) for x in (30, 60, 120, 180)]
                 + [dict(kmh=x) for x in (3.6, 4.0, 4.5, 5.0, 6.0)] + [dict(walk=x) for x in (5, 10, 20)]
                 + [dict(off=x) for x in (rail, ("metro", "rer", "transilien", "tram"), ("metro", "tram", "bus"))])
        hard = ([{}] + [dict(h=h, trip=180) for h in (15, 60, 120, 180, 240)] + [dict(h=1410, trip=180, window=120),
                dict(h=1320, trip=180, window=180), dict(trip=240), dict(rides=1), dict(rides=12, trip=180), dict(kmh=2.5), dict(kmh=8.0),
                dict(walk=45), dict(trip=180, pct=(10, 50, 90)), dict(h=120, trip=180, pct=(5, 25, 75, 95))])
        # one case of each kind first: a fault caught is caught early
        self.cases = ([(q | v, few[k % 4]) for k, v in enumerate(sweep)] + [(q | v, self.HARD[k % 5]) for k, v in enumerate(hard)]
                      + [(q, o) for o in at])
        if origins >= 40:  # every variant from every origin: two minutes for a fault that is not caught
            self.cases += [(q | v, o) for v in sweep for o in few] + [(q | v, o) for v in hard for o in self.HARD]
        self.dt, self.queries, self.fuzz = dt, {}, np.random.default_rng(2)
        self.n_stops = b.s[f"n_stops_{b.day:%Y%m%d}"]

    seconds = SECONDS

    def __len__(self):
        return len(self.cases) + 20

    def _query(self, c: dict):
        """The bundle's query object with a case's settings."""
        from idf_transit.bundle import _f32_mm

        key = (c["window"], c["trip"], c["rides"], c["kmh"], c["walk"], c["pct"])
        if key not in self.queries:
            b, v = self.b, c["kmh"] / 3.6
            ent = {} if b.entrances is None else {"entrances": b.entrances, "pathways": tuple(
                np.asarray(a, t) for a, t in zip(b.pathways, (np.int32, np.int32, np.int64, np.int32)))}
            self.queries[key] = self.idf.Query(
                b.snapper, b.walk, b.grid, np.asarray(b.stop_vertex, np.int32), np.asarray(b.stop, np.int32),
                walk_speed_mode=v, walk_mm=_f32_mm(v), off_mm=_f32_mm(v), max_walk_min=c["walk"], max_trip_min=c["trip"],
                max_rides=c["rides"], window_min=c["window"], percentiles=[float(p) for p in c["pct"]],
                board_wait_sec=b.s["board_wait_sec"], **ent)
        return self.queries[key]

    def run(self, k: int) -> bytes:
        import hashlib

        if k >= len(self.cases):  # random access stops: the search alone
            rng = np.random.default_rng(100 + k)
            n, trip = int(rng.choice([1, 10, 100, 1000, 5000])), int(rng.choice([30, 60, 90, 120]))
            at = int(rng.integers(5, 23)) * 3600 + int(rng.integers(0, 60)) * 60
            got = self.b.transit(self.day).route(
                np.sort(rng.choice(self.n_stops, n, replace=False)).astype(np.int32), rng.integers(0, trip * 60, n).astype(np.int32),
                from_time=at, to_time=at + int(rng.choice([1, 10, 60])) * 60, max_rides=int(rng.integers(1, 9)),
                max_trip_duration_minutes=trip, walk_speed_mm_per_s=1333, max_walk_time_minutes=60, board_wait_sec=self.b.s["board_wait_sec"])
            return hashlib.sha1(np.ascontiguousarray(got).tobytes()).digest()
        c, (lat, lon) = self.cases[k]
        q, t = self._query(c), self.b.transit(self.day, c["off"])
        a = q.access(lat, lon)
        if a is None:
            return b"not linked"
        h = hashlib.sha1(a[2].tobytes())
        if len(a[0]):
            r = dict(from_time=c["h"] * 60, to_time=(c["h"] + c["window"]) * 60, max_rides=c["rides"], max_trip_duration_minutes=c["trip"],
                     walk_speed_mm_per_s=q_mm(c), max_walk_time_minutes=c["walk"], board_wait_sec=self.b.s["board_wait_sec"])
            s = t.route(a[0], a[1], **r)
            h.update(np.ascontiguousarray(s).tobytes())
            h.update(self.b.grid.propagate(s, a[2], speed_mm_per_s=q_mm(c), egress_limit_s=c["walk"] * 60, max_travel_time_s=c["trip"] * 60,
                                           percentiles=[float(p) for p in c["pct"]]).tobytes())
            h.update(q.travel_times(t, lat, lon, from_time=c["h"] * 60, threads=1).tobytes())
        return h.digest()


def q_mm(c: dict) -> int:
    from idf_transit.bundle import _f32_mm

    return _f32_mm(c["kmh"] / 3.6)


class Rebuild:
    """The build of the current network from its raw files, as the build tests compare it with R5's (tests/test_build_*):
    the timetable, the streets, the stops linked, the changes, the grid's cells linked. A fault is tried on the steps that
    reach it, from the unfaulted steps before."""

    seconds = 150

    def __init__(self, _origins: int):
        from idf_transit.isochrones import grid_destinations
        from idf_transit.network import feed_file, osm_path, representative_weekday

        g = grid_destinations().geometry
        self.osm, self.feed, self.day = str(osm_path()), str(feed_file("current")), int(f"{representative_weekday():%Y%m%d}")
        self.lat, self.lon = np.ascontiguousarray(g.y.to_numpy()), np.ascontiguousarray(g.x.to_numpy())
        self.made = []

    def __len__(self):
        return 5

    def _step(self, k: int):
        import idf_raptor

        from idf_transit import netbuild

        if k == 0:
            tt = idf_raptor.Timetable(self.feed)
            return dict(tt.patterns()), {**tt.day(self.day, False)}, list(tt.stop_ids), tt.stop_coordinates()
        if k == 1:
            return idf_raptor.osm_streets(self.osm)
        (pats, _, _, (lat, lon)), b = self.made[0], self.made[1]
        if k == 2:
            return idf_raptor.link_stops(b["fixed_lats"], b["fixed_lons"], b["from"], b["to"], b["lengths_mm"], b["flags"],
                                         b["geom_offsets"], b["geom"], lat, lon)
        s = self.made[2]
        if k == 3:
            return idf_raptor.find_transfers(s["from"], s["to"], s["lengths_mm"], s["flags"], len(s["fixed_lats"]),
                                             s["stop_vertex"], pats["stop_pattern_offsets"], pats["stop_patterns"])
        snapper = idf_raptor.Snapper(s["fixed_lats"], s["fixed_lons"], s["from"], s["to"], s["lengths_mm"], s["flags"],
                                     s["geom_offsets"], s["geom"])
        return netbuild.linkage(snapper, self.lat, self.lon)

    def run(self, k: int) -> bytes:
        import hashlib

        h, made = hashlib.sha1(), self._step(k)

        def add(x):
            if isinstance(x, dict):
                x = [x[name] for name in sorted(x)]
            if isinstance(x, list | tuple) and any(isinstance(y, np.ndarray | dict | list | tuple) for y in x):
                for y in x:
                    add(y)
            else:
                a = np.asarray(x)
                h.update(repr(a.tolist()).encode() if a.dtype == object else np.ascontiguousarray(a).tobytes())

        add(made)
        if len(self.made) == k:
            self.made.append(made)
        return h.digest()


def replay_worker(job: Path, kind: str, origins: int) -> None:
    """As ``worker``, on the current network. The first line says what the replay reaches and how long it takes."""
    faults, r = Faults(), {"present": Present, "rebuild": Rebuild}[kind](origins)
    faults.hits()
    t, want, at = time.perf_counter(), [], []
    for k in range(len(r)):
        want.append(r.run(k))
        at.append(np.isin(np.arange(N), faults.hits()))
    print(json.dumps(["ready", np.any(at, axis=0).nonzero()[0].tolist(), time.perf_counter() - t, len(r)]), flush=True)
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    for fault, site in json.loads(job.read_text()):
        print(json.dumps(["start", fault, site]), flush=True)
        faults.set(fault)
        what = ""
        for k in range(len(r)):
            if not at[k][int(site or 0)]:
                continue
            signal.alarm(r.seconds)
            try:
                same = r.run(k) == want[k]
            except BaseException as e:  # noqa: BLE001
                same, what = False, type(e).__name__
            if not same:
                what = f"case {k} {what}"
                break
        signal.alarm(0)
        faults.set(0)
        print(json.dumps(["end", fault, site, what]), flush=True)


def replay(work: Path, kind: str, workers: int, only: Path | None, origins: int) -> None:
    """Today's checks on the current network, replayed (``Present``, ``Rebuild``)."""
    t, more = time.perf_counter(), (kind, "--origins", str(origins))
    os.environ.setdefault("IDF_FAULT_GB", "6")
    ready = run_pairs(work, [(0, "0")], 1, "replay-worker", more)["ready"]
    print(f"the replay: {ready[2]} cases, {ready[1]:.0f} s on one core", flush=True)
    mine, tried = _to_try(work, ready[0], only)
    got = run_pairs(work, tried, workers, "replay-worker", more)
    got.pop("ready", None)
    _keep(work, kind, only, mine, tried, {i: d for (i, _), d in got.items() if d}, t)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["build", "cases", "slow", "shaders", "draw", "cargo", "present", "rebuild", "table", "worker", "replay-worker"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--work", type=Path, default=ROOT / "data" / "cache" / "parity-faults")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--every", action="store_true", help="every fault on every case, not only those no case before it caught")
    ap.add_argument("--at-most", type=int, help="cases: try only that many of the faults a case reaches and nothing caught yet, at random")
    ap.add_argument("--sample", type=int, default=240)
    ap.add_argument("--origins", type=int, default=40, help="present: origins of the base request, under 40: each variant from one origin only")
    ap.add_argument("--files", nargs="+", help="build: the engine's files to put faults in (default: all that R5's part needs)")
    ap.add_argument("--record", help="table: write it to results/<this name>.json")
    ap.add_argument("--note", default="", help="table: which engine, which runs are missing")
    ap.add_argument("--only", type=Path, help="a JSON list of faults, instead of the sample")
    a = ap.parse_args()
    if a.what == "worker":
        return worker(Path(a.args[0]))
    if a.what == "replay-worker":
        return replay_worker(Path(a.args[0]), a.args[1], a.origins)
    work = a.work.resolve()
    folders = [Path(f).resolve() for f in a.args]
    if a.what == "build":
        build(work, a.files or FILES)
    elif a.what == "cases":
        cases(work, folders, a.workers, a.every, a.at_most)
    elif a.what == "slow":
        slow(work, folders, a.workers)
    elif a.what == "shaders":
        shaders(work, folders, a.workers)
    elif a.what == "table":
        table(work, a.record, a.note)
    elif a.what == "draw":
        draw(work, a.sample)
    elif a.what == "cargo":
        cargo(work, a.workers, a.only)
    else:
        replay(work, a.what, a.workers, a.only, a.origins)


if __name__ == "__main__":
    main()
