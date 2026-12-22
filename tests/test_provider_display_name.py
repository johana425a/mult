"""A connection the learner set up goes by the name they gave it, not by "Custom"."""
import unittest

from deeptutor.services.config.provider_runtime import resolve_llm_runtime_config
from deeptutor.services.model_selection.llm import list_llm_options
from deeptutor.services.model_selection.runtime import llm_config_from_resolved, resolved_model_snapshot


def catalog(name, binding):
    return {'services': {'llm': {'active_profile_id': 'p1', 'active_model_id': 'm1', 'profiles': [
        {'id': 'p1', 'name': name, 'binding': binding, 'base_url': 'https://example.invalid/v1', 'api_key': 'fixture',
         'models': [{'id': 'm1', 'name': 'fixture-model', 'model': 'fixture-model'}]}]}}}


def labels(name, binding):
    data = catalog(name, binding)
    config = llm_config_from_resolved(resolve_llm_runtime_config(data))
    return resolved_model_snapshot(config)['provider_label'], list_llm_options(data)['options'][0]['provider_label']


class ProviderDisplayNameTests(unittest.TestCase):
    def test_a_custom_endpoint_uses_the_learners_name_everywhere(self):
        self.assertEqual(labels('硅基流动', 'custom'), ('硅基流动', '硅基流动'))

    def test_a_known_provider_keeps_its_own_name(self):
        self.assertEqual(labels('我的账号', 'openrouter'), ('OpenRouter', 'OpenRouter'))

    def test_an_unnamed_custom_endpoint_still_has_a_label(self):
        snapshot, _option = labels('', 'custom')
        self.assertEqual(snapshot, 'Custom')


if __name__ == '__main__':
    unittest.main()
