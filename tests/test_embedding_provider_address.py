"""The address of a provider works for the embedding model it was added for."""
import unittest

from deeptutor.services.config.embedding_endpoint import embedding_endpoint_validation_error
from deeptutor.services.config.provider_links import provider_endpoint
from deeptutor.services.config.provider_runtime import resolve_embedding_runtime_config


def catalog(url, provider='custom', source_service='embedding'):
    return {
        'connections': [{'id': 'c1', 'name': '我的服务', 'provider': provider, 'binding': provider, 'base_url': url,
                         'api_key': 'fixture', 'source_service': source_service}],
        'services': {'embedding': {'active_profile_id': 'p1', 'active_model_id': 'm1', 'profiles': [
            {'id': 'p1', 'name': '我的服务', 'binding': provider, 'provider_ref': {'connection_id': 'c1'},
             'models': [{'id': 'm1', 'name': 'bge', 'model': 'bge-m3'}]}]}},
    }


def endpoint(url, **kwargs):
    config = resolve_embedding_runtime_config(catalog(url, **kwargs))
    return config.effective_url, embedding_endpoint_validation_error(config.binding, config.effective_url)


class EmbeddingProviderAddressTests(unittest.TestCase):
    def test_the_address_settings_asks_for_becomes_an_endpoint(self):
        # The field's own example is https://api.example.com/v1.
        self.assertEqual(endpoint('https://api.example.com/v1'), ('https://api.example.com/v1/embeddings', None))
        self.assertEqual(endpoint('https://api.example.com/v1/'), ('https://api.example.com/v1/embeddings', None))
        self.assertEqual(endpoint('http://127.0.0.1:8000/v1'), ('http://127.0.0.1:8000/v1/embeddings', None))
        self.assertEqual(endpoint('https://open.example.com/api/paas/v4'), ('https://open.example.com/api/paas/v4/embeddings', None))

    def test_one_provider_serves_both_kinds_of_model(self):
        for source_service in ('llm', 'embedding'):
            self.assertEqual(endpoint('https://api.example.com/v1', source_service=source_service)[0], 'https://api.example.com/v1/embeddings')

    def test_an_address_that_names_an_endpoint_stays_exact(self):
        for url in ('https://api.example.com/v1/embeddings', 'https://gateway.example.com/invoke/bge', 'https://x.example.com/v1/embed?tenant=a'):
            self.assertEqual(provider_endpoint(url, 'embedding', 'embedding', 'custom'), url)

    def test_other_services_keep_their_own_address(self):
        self.assertEqual(provider_endpoint('https://api.example.com/v1', 'llm', 'llm', 'custom'), 'https://api.example.com/v1')
        self.assertEqual(provider_endpoint('https://api.example.com/v1', 'tts', 'tts', 'custom'), 'https://api.example.com/v1')


if __name__ == '__main__':
    unittest.main()
