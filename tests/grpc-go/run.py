"""Run the Lin ports and check every mapped assertion in cases.tsv."""
import argparse
import collections
import csv
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SUITE = Path("tests/grpc-go")
UNIT = "src/grpc/upstream_test.lin"
PROGRAMS = ("core", "framing", "transport")
COVERAGE = ("ported", "partial", "difference", "excluded", "pending")


def inventory(source):
    pattern = re.compile(r"^func\s+(?:\([^)]*\)\s*)?(Test[A-Za-z_0-9]\w*)\s*\(", re.M)
    for file in sorted(source.rglob("*_test.go")):
        text = file.read_text(encoding="utf-8")
        for match in pattern.finditer(text):
            yield (file.relative_to(source).as_posix(),
                   str(text.count("\n", 0, match.start()) + 1), match[1])


def run(cmd, timeout=180):
    result = subprocess.run(cmd, text=True, timeout=timeout, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    print(result.stdout, flush=True)
    result.check_returncode()
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="grpc-go v1.86.0 source tree to verify")
    args = parser.parse_args()
    source = args.source.resolve() if args.source else None
    os.chdir(ROOT)
    with (SUITE / "cases.tsv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    keys = [(r["source"], r["line"], r["test"]) for r in rows]
    if len(keys) != 2228 or len(set(keys)) != len(keys):
        sys.exit("Incomplete or duplicate grpc-go v1.86.0 inventory")
    if source and set(keys) != set(inventory(source)):
        sys.exit("Source inventory differs from cases.tsv")
    counts = collections.Counter(r["coverage"] for r in rows)
    for row in rows:
        state = row["coverage"]
        mapped = row["lin_file"] != "-"
        if (state not in COVERAGE or mapped != (row["assertion"] != "-")
                or (state in ("ported", "partial") and not mapped)
                or (state in ("pending", "excluded") and mapped)
                or (state in ("partial", "difference", "excluded") and row["note"] == "-")):
            sys.exit(f"Inconsistent inventory row: {row}")
    for name in ("CERT", "KEY"):
        if not Path(os.environ.get(name, "")).is_file():
            sys.exit(f"Set {name} to an existing loopback test fixture")
    Path(".lin").mkdir(exist_ok=True)
    unit = run(["lin", "test", "src/grpc", "-v", "--no-cache"])
    results = {UNIT: {"unit": set(re.findall(r"PASS\s+\[.*?\]\s+(Test\w+)", unit))}}
    for program in PROGRAMS:
        file = (SUITE / f"{program}.lin").as_posix()
        binary = Path(".lin") / ("grpc-go-" + program + (".exe" if os.name == "nt" else ""))
        run(["lin", "build", file, "--opt", "speed", "-o", str(binary)])
        checks = results[file] = {"TLS": set(), "h2c": set()}
        mode = None
        for line in run([str(binary.resolve())], timeout=300).splitlines():
            if line in checks:
                mode = line
            elif line.startswith("PASS ") and mode:
                checks[mode].add(line[5:])
            elif line.startswith("FAIL "):
                sys.exit(line)
    for row in rows:
        file = row["lin_file"]
        if file == "-":
            continue
        for mode, seen in results[file].items():
            missing = set(row["assertion"].split(",")) - seen
            if missing:
                sys.exit(f"{file} {mode} missing {row['test']}: {sorted(missing)}")
    print("Verified mapped Lin assertions. Only ported counts as an upstream pass.")
    print(", ".join(f"{state}={counts[state]}" for state in COVERAGE))


if __name__ == "__main__":
    main()
