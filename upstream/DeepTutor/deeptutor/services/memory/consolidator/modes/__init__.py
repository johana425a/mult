"""The passes over a memory document.

* ``update.py`` — reads new records part by part and adds facts.
* ``audit.py``  — checks the lines against their sources, part by part.
* ``dedup.py``  — looks for repeats over the full doc, round by round.
* ``merge.py``  — no-LLM footnote consolidation (collapse duplicate refs).

``consolidator/tidy_work.py`` says which of them follow each other.
"""
