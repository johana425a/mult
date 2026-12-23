"""A book of three chapters, from its plan to its last page."""
from book import *
control(book=1); n = len(seen(10**7))
id = make("写一本酶学入门")
if id:
    b = compiled(id, 170); show(b); print("requests", len(seen(10**7)) - n)
control(book=None)
