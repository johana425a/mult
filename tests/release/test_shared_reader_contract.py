"""Include the complete reader contract suite in the candidate release gate.

The suite's test classes are loaded into this module, so the same cases run whether this
file is started directly (release gate, ``run_python_case.py``) or collected by pytest or
unittest discovery. Running the other file as ``__main__`` at import time would start
``unittest.main()`` inside the collector and stop the whole test session.
"""
from pathlib import Path
import runpy
import unittest

_SUITE = Path(__file__).resolve().parents[1] / 'test_workspace_document_reader.py'
_namespace = runpy.run_path(str(_SUITE), run_name='shared_reader_contract_suite')
globals().update({name: value for name, value in _namespace.items()
                  if isinstance(value, type) and issubclass(value, unittest.TestCase)})
del _namespace

if __name__ == '__main__':
    unittest.main()
