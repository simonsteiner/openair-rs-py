"""The Python interpreters the wheels are built for and CI tests on.

Usage:
    python scripts/interpreters.py github-output   # check, then write the lists
    python scripts/interpreters.py check           # only check the copies agree

The one place to add or drop a Python version is ``pyproject.toml``:

- the CPython versions are its ``Programming Language :: Python :: 3.N``
  classifiers, which PyPI shows and which therefore have to be there anyway
- ``[tool.openair-rs-py] musllinux-only`` lists the interpreters only the
  musllinux wheels are built for (free-threaded CPython, PyPy)

``github-output`` writes what the workflows read to ``$GITHUB_OUTPUT`` (or
stdout): ``ci.yml`` exposes it as the outputs of its ``interpreters`` job and
``publish.yml`` reads them from there. Before that it runs ``check``, which
fails when a copy that cannot be derived disagrees with the classifiers:
``requires-python``, ruff's ``target-version`` and ``docs/setup.md``.
"""

import json
import os
import pathlib
import re
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
CLASSIFIER = re.compile(r"Programming Language :: Python :: (3\.\d+)$")

# The CI test matrix: the oldest and newest CPython on each OS.
TEST_OSES = ["ubuntu-latest", "macos-latest", "windows-latest"]


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _pyproject() -> dict[str, Any]:
    import tomllib  # Python 3.11+, newer than the oldest supported

    with open(ROOT / "pyproject.toml", "rb") as f:
        return tomllib.load(f)


def cpython_versions(pyproject: dict[str, Any]) -> list[str]:
    """Return the CPython versions of the classifiers, oldest first."""
    classifiers = pyproject["project"]["classifiers"]
    versions = [m[1] for c in classifiers if (m := CLASSIFIER.match(c))]
    if not versions:
        sys.exit("pyproject.toml has no 'Programming Language :: Python :: 3.N'")
    return sorted(versions, key=_version_key)


def musllinux_only(pyproject: dict[str, Any]) -> list[str]:
    """Return the interpreters only the musllinux wheels are built for."""
    return list(pyproject["tool"]["openair-rs-py"]["musllinux-only"])


def maturin_args(interpreters: list[str]) -> str:
    """Return the ``-i`` arguments of maturin for setup-python style names."""
    names = [f"python{i}" if i[0].isdigit() else i for i in interpreters]
    return " ".join(f"-i {name}" for name in names)


def ci_matrix(cpython: list[str]) -> dict[str, Any]:
    """Return the CI test matrix as a ``strategy.matrix`` value."""
    include = [
        {"os": os_name, "python-version": version}
        for os_name in TEST_OSES
        for version in dict.fromkeys([cpython[0], cpython[-1]])
    ]
    return {"include": include}


def drift(pyproject: dict[str, Any]) -> list[str]:
    """Return how the copies of the oldest version disagree with the classifiers."""
    oldest = cpython_versions(pyproject)[0]
    problems = []
    requires = pyproject["project"]["requires-python"]
    if requires != f">={oldest}":
        problems.append(f"requires-python is {requires!r}, expected '>={oldest}'")
    target = pyproject["tool"]["ruff"]["target-version"]
    if target != "py" + oldest.replace(".", ""):
        problems.append(f"ruff target-version is {target!r}, oldest is {oldest}")
    setup = (ROOT / "docs" / "setup.md").read_text(encoding="utf-8")
    if f"**Python {oldest}+**" not in setup:
        problems.append(f"docs/setup.md does not ask for **Python {oldest}+**")
    return problems


def outputs(pyproject: dict[str, Any]) -> dict[str, str]:
    """Return the lists the workflows read, by output name."""
    cpython = cpython_versions(pyproject)
    musllinux = cpython + musllinux_only(pyproject)
    return {
        "cpython": " ".join(cpython),
        "cpython-args": maturin_args(cpython),
        "musllinux": " ".join(musllinux),
        "musllinux-args": maturin_args(musllinux),
        "setup-python": "\n".join(cpython),
        "test-matrix": json.dumps(ci_matrix(cpython)),
    }


def _fail(problems: list[str]) -> None:
    for problem in problems:
        print(f"::error::{problem}")
    sys.exit(1)


def main(argv: list[str]) -> None:
    """Run one command."""
    command, args = (argv[0], argv[1:]) if argv else ("", [])
    if command in ("check", "github-output") and not args:
        pyproject = _pyproject()
        if problems := drift(pyproject):
            _fail(problems)
        if command == "github-output":
            text = "".join(
                f"{key}<<EOF\n{value}\nEOF\n"
                for key, value in outputs(pyproject).items()
            )
            if path := os.environ.get("GITHUB_OUTPUT"):
                with open(path, "a", encoding="utf-8") as f:
                    f.write(text)
            else:
                print(text, end="")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
