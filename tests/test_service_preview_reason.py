"""A failed trial of a service says what kind of failure it was, and nothing more."""
import asyncio
import json
import unittest

from deeptutor.services.settings.service_preview import preview_events


def trial(base_url, binding="searxng", api_key=""):
    catalog = {
        "connections": [{"id": "c", "name": "x", "provider": binding, "binding": binding, "api_key": api_key, "base_url": base_url, "source_service": "search"}],
        "services": {"search": {"active_profile_id": "p", "active_model_id": None, "profiles": [
            {"id": "p", "name": "x", "provider": binding, "provider_ref": {"connection_id": "c"}, "models": []}]}},
    }

    async def collect():
        return [event async for event in preview_events(catalog, "search", "p", None, "线粒体")]

    return asyncio.run(collect())


class ServicePreviewReasonTests(unittest.TestCase):
    def test_a_missing_address_and_a_missing_key_are_named(self):
        self.assertEqual("address_missing", trial("")[-1]["reason"])
        self.assertEqual("key_missing", trial("", binding="brave")[-1]["reason"])

    def test_an_unreachable_address_is_named_without_its_text(self):
        last = trial("http://127.0.0.1:9/private-path", api_key="secret-key")[-1]
        self.assertEqual({"type": "error", "code": "failed", "reason": "model_connection_failed"}, last)
        self.assertNotIn("private-path", json.dumps(last))


if __name__ == "__main__":
    unittest.main()
