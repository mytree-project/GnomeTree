"""Measure GTREE operations on Linux. Run from the repository root with PYTHONPATH=."""

import argparse
import json
import os
import random
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

from gnometree import backup, container_v2
from gnometree.family import Family
from gnometree.media import Library

MIB = 1024**2
FORMATS = ("zip-deflated", "zip-stored", "sqlite")


def generate(path, size, seed):
    """Create distinct, nearly incompressible fixtures accepted by the PDF importer."""
    generator = random.Random(seed)
    with path.open("wb") as stream:
        stream.write(b"%PDF-1.4\n")
        remaining = size - stream.tell()
        while remaining:
            block = generator.randbytes(min(MIB, remaining))
            stream.write(block)
            remaining -= len(block)


def process_io(pid):
    fields = dict(line.split(":") for line in Path(f"/proc/{pid}/io").read_text().splitlines())
    return {key: int(fields[key]) for key in ("rchar", "wchar", "read_bytes", "write_bytes")}


def worker(root, kind, operation):
    path = root / "tree.gtree"
    store = Family(root / ("opened" if operation == "open" else "data"))
    library = Library(store)
    if operation == "metadata":
        store.save_person("Jan")
    elif operation == "add":
        library.import_file(root / "addition.pdf")
    elif operation == "remove":
        library.remove(library.items()[0]["id"])
    destination = root / "copy.gtree" if operation == "copy" else path
    before = process_io("self")
    start = time.perf_counter()
    if operation == "open":
        if kind == "sqlite":
            backup.restore(store, path, container_v2.unpack_snapshot)
        else:
            backup.restore(store, path)
    elif kind == "sqlite":
        expected = container_v2.identity(path)[:2] if operation in ("metadata", "add", "remove") else None
        container_v2.save(store, destination, expected=expected)
    elif kind == "zip-stored":
        with patch.object(backup, "ZipFile", lambda path, mode, _compression: ZipFile(path, mode, ZIP_STORED)):
            backup.backup(store, destination)
    else:
        backup.backup(store, destination)
    elapsed = time.perf_counter() - start
    after = process_io("self")
    store.close()
    print(json.dumps({
        "format": kind, "operation": operation, "seconds": round(elapsed, 4),
        "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "archive_bytes": destination.stat().st_size,
        **{key: after[key] - before[key] for key in before},
    }))


def available(path):
    stat = os.statvfs(path)
    return stat.f_bavail * stat.f_frsize


def measure(root, kind, operation):
    start = available(root)
    low = start
    with subprocess.Popen(
        [sys.executable, __file__, "--worker", str(root), kind, operation],
        stdout=subprocess.PIPE, text=True,
    ) as child:
        while child.poll() is None:
            low = min(low, available(root))
            time.sleep(0.01)
        output, _ = child.communicate()
        if child.returncode:
            raise subprocess.CalledProcessError(child.returncode, child.args)
    end = available(root)
    stats = json.loads(output)
    stats["extra_disk_bytes"] = max(0, start - min(low, end))
    stats["sampled_temporary_bytes"] = max(0, min(start, end) - low)
    print(json.dumps(stats), flush=True)
    return stats


def run(directory, size_mib, check_incremental):
    formats = ("sqlite",) if check_incremental else FORMATS
    operations = ("create", "metadata") if check_incremental else (
        "create", "metadata", "add", "remove", "open", "copy"
    )
    for kind in formats:
        with tempfile.TemporaryDirectory(dir=directory) as temp:
            root = Path(temp)
            source = root / "source.pdf"
            store = Family(root / "data")
            try:
                library = Library(store)
                remaining = size_mib
                for seed in range((size_mib + 63) // 64):
                    amount = min(64, remaining)
                    generate(source, amount * MIB, seed)
                    library.import_file(source)
                    remaining -= amount
            finally:
                store.close()
            source.unlink()
            if not check_incremental:
                generate(root / "addition.pdf", 16 * MIB, size_mib + 1)
            for operation in operations:
                stats = measure(root, kind, operation)
                if check_incremental and operation == "metadata":
                    # Logical writes are counted even when the OS keeps them in cache.
                    budget = size_mib * MIB // 100
                    written = stats["wchar"]
                    if written >= budget:
                        raise SystemExit(f"GTREE v2 metadata save wrote {written} bytes, budget < {budget}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size-mib", type=int, default=1024)
    parser.add_argument("--directory", type=Path, default=Path.cwd())
    parser.add_argument(
        "--check-incremental", action="store_true",
        help="run only SQLite creation and metadata save, enforcing a 1%% write budget",
    )
    parser.add_argument("--worker", nargs=3, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        root, kind, operation = args.worker
        worker(Path(root), kind, operation)
        return
    if args.size_mib < 1:
        parser.error("--size-mib must be positive")
    if args.check_incremental and args.size_mib < 128:
        parser.error("--check-incremental requires at least 128 MiB of media")
    run(args.directory, args.size_mib, args.check_incremental)


if __name__ == "__main__":
    main()
