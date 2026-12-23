"""One wording for the rules that several prompts share (ADR 0102)."""
from pathlib import Path
import re
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'upstream/DeepTutor'), str(ROOT)]
from deeptutor.services.prompt.manager import PromptManager
from deeptutor.services.prompt.shared_rules import with_shared_rules

PACKAGE = ROOT / 'upstream/DeepTutor/deeptutor'
RULES = {path.stem: yaml.safe_load(path.read_text('utf8')) for path in (PACKAGE / 'services/prompt/rules').glob('*.yaml')}
PACKS = [path for path in PACKAGE.rglob('*.yaml') if 'prompts' in path.parts]


def flat(text):
    return ' '.join(text.split())


@pytest.mark.parametrize('language, sentences', [
    ('en', ['Before you say that a quantity rises, falls or stays the same, work out and write down both values.',
            'Put a parameter you derived from data back into two of the original data points;',
            'When the learner wants only the result, or has said what the answer must look like, '
            'work it out just the same but write only what they asked for.',
            'Never put a formula in backticks or leave commands like \\frac bare']),
    ('zh', ['先把要比较的两个数值都算出来写上。', '要代回两组原始数据验算，对不上就重算。',
            '学习者只要结果，或规定了回答的样子时，照样算清楚，但只写他要的内容。', '也不要裸写 \\frac 这类命令']),
])
def test_the_chat_still_gets_its_rules(language, sentences):
    policy = flat(PromptManager().load_prompts('chat', 'agentic_chat', language)['runtime_policy'])
    assert '<<' not in policy
    for sentence in sentences:
        assert policy.count(sentence) == 1


@pytest.mark.parametrize('language', ['en', 'zh'])
@pytest.mark.parametrize('module, pack, place', [
    ('book', 'text', ['system']), ('book', 'section', ['subsection_system']),
    ('question', 'pipeline', ['quiz_step', 'system']), ('research', 'pipeline', ['report', 'section', 'system']),
    ('mastery', 'mastery_loop', ['runtime_policy'])], ids=lambda item: item if isinstance(item, str) else None)
def test_whatever_teaches_works_its_numbers_out(module, pack, place, language):
    text = PromptManager().load_prompts(module, pack, language)
    for key in place:
        text = text[key]
    assert '<<' not in text and flat(text).count(flat(RULES[language]['calculation'])) == 1


def test_a_rule_follows_the_language_of_the_pack_wherever_it_stands():
    pack = {'write': {'steps': ['Do it. <<rule:calculation>>', 3]}, 'plain': 'x'}
    for language, wording in (('en', 'en'), ('zh', 'zh'), ('cn', 'zh'), ('zh-tw', 'zh'), ('ja', 'en')):
        assert with_shared_rules(pack, language) == {
            'write': {'steps': ['Do it. ' + RULES[wording]['calculation'], 3]}, 'plain': 'x'}


def test_both_languages_have_the_same_rules_and_no_pack_asks_for_another():
    assert set(RULES) == {'en', 'zh'} and set(RULES['en']) == set(RULES['zh'])
    assert len(PACKS) > 40
    asked = {name for path in PACKS for name in re.findall(r'<<rule:([^>]*)>>', path.read_text('utf8'))}
    assert asked and asked <= set(RULES['en'])


def test_no_pack_repeats_the_wording_of_a_rule():
    for path in PACKS:
        text = flat(path.read_text('utf8'))
        for rule in (*RULES['en'].values(), *RULES['zh'].values()):
            assert flat(rule) not in text, path
