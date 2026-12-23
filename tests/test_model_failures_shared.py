"""One provider failure has one name in every layer (ADR 0101)."""
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'upstream' / 'DeepTutor')]

from deeptutor.services.llm import turn_recovery as recovery  # noqa: E402
from integration.model_failures import failure_details  # noqa: E402

EXAMPLES = json.loads((ROOT / 'tests' / 'fixtures' / 'model_failures.json').read_text(encoding='utf-8'))


class ProviderAnswer(Exception):
    def __init__(self, text, status):
        super().__init__(text)
        if status:
            self.status_code = status


def learner_side(expected, *, code, text=''):
    cause = recovery.cause_of(code=code, text=text)
    assert cause == expected.get('cause', '')
    if not cause:
        assert recovery.classify_failure(code=code, text=text) == expected['kind']


@pytest.mark.parametrize('case', EXAMPLES['cases'], ids=lambda case: f"{case['status']}-{case['text'][:24]}")
def test_the_backend_names_a_provider_failure(case):
    details = failure_details(ProviderAnswer(case['text'], case['status']))
    assert {name: details[name] for name in ('code', 'again', 'scope')} == {name: case[name] for name in ('code', 'again', 'scope')}
    # Only the name and the sentence travel on to the turn.
    learner_side(case, code=details['code'], text=details['message'])


@pytest.mark.parametrize('case', EXAMPLES['library'], ids=lambda case: case['code'])
def test_the_turn_knows_the_names_of_the_hosts_library(case):
    learner_side(case, code=case['code'])


@pytest.mark.parametrize('cause', ['model_tls_failed', 'spending_limit_reached'])
def test_new_causes_are_explained_and_not_repeated(cause):
    assert recovery.cause_blocks_retry(cause)
    assert recovery.terminal_retryable(cause=cause)
    texts = {recovery.cause_message(cause, language) for language in ('en', 'zh', 'ja')}
    assert len(texts) == 3 and all(recovery.is_learner_safe(text) for text in texts)
