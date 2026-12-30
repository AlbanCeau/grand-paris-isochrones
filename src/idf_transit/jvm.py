"""The JVM: r5py with our Java runtime and heap size. The only module, with the
``r5_*`` modules, that imports Java (tests/test_import_hygiene.py); importing it
starts nothing, ``import_r5py()`` (alias ``start()``) does."""

from __future__ import annotations

import os
import sys
from pathlib import Path

DEFAULT_JAVA_HOME = "/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home"

# The JVM gives memory back: by default G1 grows the heap towards -Xmx and keeps
# it. A periodic collection when idle, and shrinking after collections to at most
# 30% free, return it to the system (the live server idles most of the time, and
# batch runs drop R5's walking tables after loading, see network.scrub_java).
JVM_OPTIONS = "-XX:G1PeriodicGCInterval=15000 -XX:MinHeapFreeRatio=10 -XX:MaxHeapFreeRatio=30"


def setup_java() -> None:
    """Point r5py at the Java 21 runtime (unless JAVA_HOME is already set), with
    JVM_OPTIONS (added to JAVA_TOOL_OPTIONS, read by the JVM when it starts)."""
    if "JAVA_HOME" not in os.environ and Path(DEFAULT_JAVA_HOME).exists():
        os.environ["JAVA_HOME"] = DEFAULT_JAVA_HOME
    opts = os.environ.get("JAVA_TOOL_OPTIONS", "")
    if "G1PeriodicGCInterval" not in opts:
        os.environ["JAVA_TOOL_OPTIONS"] = f"{opts} {JVM_OPTIONS}".strip()


def import_r5py(max_memory: str | None = None):
    """Import r5py with our Java runtime and JVM heap size.

    r5py reads its settings from command-line style arguments when it is first
    imported (that is when the JVM starts), so we add ``--max-memory`` to
    ``sys.argv`` only for the duration of the import.
    """
    if max_memory is None:
        from .settings import current

        max_memory = current().runtime.jvm_memory
    setup_java()
    if "r5py" in sys.modules:
        if not _HEAP_CHECKED:
            _check_heap(max_memory)
        return sys.modules["r5py"]
    saved = sys.argv[:]
    if "--max-memory" not in sys.argv:
        sys.argv = [sys.argv[0] if sys.argv else "python", "--max-memory", max_memory]
    try:
        import r5py
    finally:
        sys.argv = saved
    _check_heap(max_memory)
    return r5py


_HEAP_CHECKED = False


def _check_heap(requested: str) -> None:
    """Warn if the JVM did not start with the requested heap (r5py imported
    elsewhere first: it then defaults to 80% of RAM)."""
    import logging

    global _HEAP_CHECKED
    _HEAP_CHECKED = True

    import java.lang

    units = {"K": 2**10, "M": 2**20, "G": 2**30}
    want = int(float(requested[:-1]) * units[requested[-1].upper()]) if requested[-1].upper() in units else None
    have = int(java.lang.Runtime.getRuntime().maxMemory())
    if want and abs(have - want) > 0.1 * want:
        logging.getLogger(__name__).warning("JVM heap limit is %.1f GB, not %s: r5py was imported before "
                                            "import_r5py()", have / 2**30, requested)


start = import_r5py

_BULK = []


def bulk():
    """The Java class ``Bulk`` (java/Bulk.java): bulk copies out of R5's objects, compiled at first use
    with the JDK's compiler (javax.tools) into data/cache/java/, keyed by its source and the Java
    version. None when the runtime has no compiler (a JRE): callers then copy element by element."""
    if _BULK:
        return _BULK[0]
    import hashlib
    import logging

    import_r5py()
    import java.io
    import java.lang
    import java.net
    import javax.tools
    import jpype

    from .config import CACHE

    src = Path(__file__).parent / "java" / "Bulk.java"
    version = str(java.lang.System.getProperty("java.version"))
    key = hashlib.sha256(src.read_bytes() + version.encode()).hexdigest()[:16]
    out = CACHE / "java" / key
    if not (out / "Bulk.class").exists():
        compiler = javax.tools.ToolProvider.getSystemJavaCompiler()
        if compiler is None:
            logging.getLogger(__name__).warning("no Java compiler (a JRE?): bulk copies element by element")
            _BULK.append(None)
            return None
        tmp = out.with_name(key + ".part")
        tmp.mkdir(parents=True, exist_ok=True)
        cp = str(java.lang.System.getProperty("java.class.path"))
        if compiler.run(None, None, None, "-d", str(tmp), "-cp", cp, str(src)) != 0:
            raise RuntimeError(f"could not compile {src}")
        tmp.rename(out)
    parent = jpype.JClass("com.conveyal.r5.transit.TripSchedule").class_.getClassLoader()
    loader = java.net.URLClassLoader([java.io.File(str(out)).toURI().toURL()], parent)
    _BULK.append(jpype.JClass("Bulk", loader=loader))
    return _BULK[0]
