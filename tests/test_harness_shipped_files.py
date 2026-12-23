"""The Harness Host is shipped from the list of names in build_runtime.py. Whatever its files load must be listed.

A name left out breaks nothing in the checkout, only the installed program, and shows there after half an hour of building.
The desktop program's lists are checked the same way in desktop/startup-copy.test.cjs.
"""
import ast
from pathlib import Path, PurePosixPath
import re
import unittest

HOST = Path(__file__).resolve().parents[1] / "integration" / "harness"
IMPORT = re.compile(r"""(?:\bimport\(\s*|\b(?:import|export)\s+(?!type\b)[^'"`;()]*?\bfrom\s*|\bimport\s*)(["'])(\.[^"'\s$`]+)\1""")


def shipped() -> set[str]:
    """The names given to RUNTIME_SOURCE_FILES by `=` and `+=`, read without running the build."""
    names: set[str] = set()
    for node in ast.walk(ast.parse((HOST / "build_runtime.py").read_text(encoding="utf-8"))):
        target = node.targets[0] if isinstance(node, ast.Assign) else node.target if isinstance(node, ast.AugAssign) else None
        if isinstance(target, ast.Name) and target.id == "RUNTIME_SOURCE_FILES":
            names.update(ast.literal_eval(node.value))
    return names


def loaded(entry: str) -> set[str]:
    seen: set[str] = set()
    waiting = [entry]
    while waiting:
        name = waiting.pop()
        if name in seen:
            continue
        seen.add(name)
        if name.endswith(".mjs"):
            source = (HOST / name).read_text(encoding="utf-8")
            waiting += [(PurePosixPath(name).parent / relative).as_posix() for _, relative in IMPORT.findall(source)]
    return seen


class HarnessShippedFilesTests(unittest.TestCase):
    def test_every_file_the_host_loads_is_shipped(self):
        needed = loaded("sidecar.mjs")
        self.assertGreater(len(needed), 20)
        self.assertEqual(sorted(needed - shipped()), [])

    def test_every_shipped_name_exists(self):
        self.assertEqual([name for name in sorted(shipped()) if not (HOST / name).is_file()], [])


if __name__ == "__main__":
    unittest.main()
