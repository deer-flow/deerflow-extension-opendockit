"""Compare the locked host environment with the one that also has this extension.

Usage: compare_environments.py LOCKED_PYTHON WITH_EXTENSION_PYTHON

Prints the packages that differ and what ``uv pip check`` says of each
environment, as Markdown. Fails when installing the extension moves a package
of the host that EXPECTED_MOVES does not name, or when the environment with the
extension has a conflict that the locked one does not have.
"""

import subprocess
import sys

# Packages of the host that installing the extension is known to move.
# OpenDocKit needs charset-normalizer 3.5 or later; DeerFlow locks an earlier one.
EXPECTED_MOVES = {"charset-normalizer"}


def packages(python: str) -> dict[str, str]:
    listing = subprocess.run(
        ["uv", "pip", "freeze", "--python", python],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    found = {}
    for line in listing.splitlines():
        name, separator, version = line.partition("==")
        if not separator:
            # A package installed from a file is listed as "name @ location".
            name, separator, version = line.partition(" @ ")
            version = "built here"
        if separator and not name.startswith("-e"):
            found[name.strip().lower().replace("_", "-")] = version
    return found


def conflicts(python: str) -> set[str]:
    result = subprocess.run(
        ["uv", "pip", "check", "--python", python],
        capture_output=True,
        text=True,
    )
    lines = (result.stdout + result.stderr).splitlines()
    return {line.strip() for line in lines if line.startswith("The package")}


def main(locked_python: str, extended_python: str) -> int:
    locked, extended = packages(locked_python), packages(extended_python)
    moved = {
        name for name in locked if name in extended and locked[name] != extended[name]
    }
    removed = set(locked) - set(extended)
    added = set(extended) - set(locked)

    print("### Packages: locked host against host with the extension\n")
    print("| Package | Locked host | With the extension |")
    print("| --- | --- | --- |")
    for name in sorted(moved | removed | added):
        print(
            f"| `{name}` | {locked.get(name, 'not installed')} | {extended.get(name, 'not installed')} |"
        )

    before, after = conflicts(locked_python), conflicts(extended_python)
    print("\n### uv pip check\n")
    print(f"- Locked host: {len(before)} conflict(s)")
    print(f"- With the extension: {len(after)} conflict(s)")
    for line in sorted(before | after):
        where = (
            "both"
            if line in before and line in after
            else "locked host only"
            if line in before
            else "with the extension only"
        )
        print(f"- {where}: {line}")

    failures = []
    if moved - EXPECTED_MOVES:
        failures.append(
            f"moved without being expected: {sorted(moved - EXPECTED_MOVES)}"
        )
    if EXPECTED_MOVES - moved:
        failures.append(
            f"expected to move but did not: {sorted(EXPECTED_MOVES - moved)}"
        )
    if removed:
        failures.append(f"removed from the host: {sorted(removed)}")
    if after - before:
        failures.append(f"new conflicts: {sorted(after - before)}")
    for failure in failures:
        print(f"\n**Failed:** {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
