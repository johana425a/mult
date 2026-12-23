"""Knowledge bases for tests: names and kinds, nothing on disk."""
from contextlib import contextmanager
from types import SimpleNamespace as NS
from unittest.mock import patch

from fastapi import HTTPException


@contextmanager
def shelf(**libraries):
    """Only these libraries exist: name -> what it is bound to.

    ``llamaindex`` and its like are searched, ``pageindex`` and ``pageindex-oss`` have tools of
    their own, ``obsidian`` is a vault, ``marginnote4`` and ``subagent`` are connected, and
    ``broken`` cannot be looked up at all.
    """
    from deeptutor.multi_user import knowledge_access
    from deeptutor.services.rag import provider_binding

    def kind(ref):
        name = ref.rsplit(':', 1)[-1]
        if name not in libraries:
            raise HTTPException(404, f"Knowledge base '{ref}' not found")
        if libraries[name] == 'broken':
            raise OSError('the catalog is locked')
        return libraries[name]

    def resolve(ref, **_options):
        kind(ref)
        return NS(name=ref.rsplit(':', 1)[-1], base_dir='shelf')

    def metadata(ref):
        connected = {'obsidian': {'vault_path': 'D:/Vault'}, 'subagent': {}, 'marginnote4': {}}
        return {'type': kind(ref), **connected[kind(ref)]} if kind(ref) in connected else {}

    with (patch.object(knowledge_access, 'resolve_kb', resolve),
          patch.object(knowledge_access, 'resolve_kb_metadata', metadata),
          patch.object(provider_binding, 'resolve_bound_provider', lambda _base, name: kind(name))):
        yield
