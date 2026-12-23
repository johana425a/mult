"""Portal messages follow the public default language (English, ADR 0018).

Clients localize them: the English sentence is the translation key. A sentence
the learner can see therefore needs an entry in the web app's locale files.
"""
from pathlib import Path
import ast
import json
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'upstream/DeepTutor/web'
GENERATION = ROOT / 'upstream/OpenMAIC/lib/server'

# Modules whose sentences reach the classroom and model connection pages.
MODULES = [
    'portal/app.py', 'portal/material_sources.py', 'portal/content_deletion.py', 'portal/long_pdf.py',
    'portal/demo_classroom.py', 'portal/classroom_evidence.py', 'integration/harness_bridge.py',
    'integration/openmaic_bridge.py', 'integration/local_qwen_defaults.py', 'scripts/workspace_document_reader.py',
]
RAISING = {'HTTPException', 'HarnessError', 'ValueError', 'RuntimeError', 'fail', 'warn'}
SHOWN_FIELDS = {'progress', 'warning', 'recovery_message', 'message', 'error', 'detail'}
# Programming or tool-call errors: the page never sends such a request.
INTERNAL = re.compile(
    r'^(OpenMAIC bridge must|Invalid upstream identifier|\{\} must be an integer|engine must be|tier must be|ocr must be|'
    r'vision must be|The pagination cursor|The request must be a JSON object|A starting position and pagination)')


def sentences(node):
    """English sentences a node can evaluate to; a changing part reads '{}'."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.JoinedStr):
        return [''.join(part.value if isinstance(part, ast.Constant) else '{}' for part in node.values)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return [left + '{}' for left in sentences(node.left)]
    if isinstance(node, ast.IfExp):
        return sentences(node.body) + sentences(node.orelse)
    if isinstance(node, ast.BoolOp):
        return [text for value in node.values for text in sentences(value)]
    return []


def python_messages():
    for module in MODULES:
        for node in ast.walk(ast.parse((ROOT / module).read_text('utf-8'))):
            shown = []
            if isinstance(node, ast.Call):
                name = getattr(node.func, 'id', getattr(node.func, 'attr', ''))
                shown += node.args[:2] if name in RAISING else []
                shown += [item.value for item in node.keywords if item.arg in SHOWN_FIELDS]
            elif isinstance(node, ast.Dict):
                shown += [value for key, value in zip(node.keys, node.values)
                          if isinstance(key, ast.Constant) and key.value in SHOWN_FIELDS]
            elif isinstance(node, ast.Assign) and re.search(r'(?:PROGRESS|WARNING|NOTES)$', getattr(node.targets[0], 'id', '')):
                shown += node.value.values if isinstance(node.value, ast.Dict) else [node.value]
            for value in shown:
                for text in sentences(value):
                    if re.match(r'[A-Z{]', text) and ' ' in text and not INTERNAL.match(text):
                        yield f'{module}:{node.lineno}', text


def classroom_progress():
    for name in ('classroom-generation.ts', 'classroom-job-store.ts'):
        source = (GENERATION / name).read_text('utf-8')
        for match in re.finditer(r"\bmessage:\s*(?:\w+ \?\? )?(['`])([A-Z].*?)\1", source):
            yield name, re.sub(r'\$\{[^}]*\}', '{}', match[2])


def known(language):
    keys = json.loads((WEB / f'locales/{language}/standalone.json').read_text('utf-8'))
    return {re.sub(r'\{\{\w+\}\}', '{}', key): value for key, value in keys.items()}


class PortalMessageLanguageTests(unittest.TestCase):
    maxDiff = None

    def test_portal_strings_are_english(self):
        tree = ast.parse((ROOT / 'portal/app.py').read_text('utf-8'))
        offending = [node.lineno for node in ast.walk(tree)
                     if isinstance(node, ast.Constant) and isinstance(node.value, str)
                     and re.search(r'[\u3040-\u30ff\u4e00-\u9fff]', node.value)]
        self.assertEqual(offending, [], 'portal/app.py has non-English learner text on these lines')

    def test_every_service_sentence_has_a_chinese_translation(self):
        chinese = known('zh')
        missing = sorted({f'{place} | {text}' for place, text in [*python_messages(), *classroom_progress()]
                          if not re.search(r'[\u3400-\u9fff]', chinese.get(text, ''))})
        self.assertEqual(missing, [], 'Add these sentences to locales/en and locales/zh standalone.json')

    def test_a_sentence_with_a_changing_part_is_recognized_on_the_page(self):
        source = (WEB / 'lib/service-message.ts').read_text('utf-8')
        templates = {re.sub(r'\{\{\w+\}\}', '{}', line[1]) for line in re.finditer(r"^  '(.+)',$", source, re.M)}
        changing = {text for _, text in [*python_messages(), *classroom_progress()] if '{}' in text}
        self.assertTrue(changing)
        # "(1/2)" is written into the sentence by the generator.
        self.assertEqual(sorted(changing - templates), [])


DEEPTUTOR = ROOT / 'upstream/DeepTutor/deeptutor'
ROUTES = ['book', 'co_writer', 'courses', 'knowledge', 'mastery_path', 'sessions', 'settings', 'voice', 'workspace']
SERVICES = [f'services/{name}.py' for name in (
    'config/provider_links', 'courses', 'rag/linked_kb',
    'settings/provider_edit', 'settings/provider_probe', 'settings/registry_edit', 'settings/service_preview',
    'voice/discovery', 'voice/preview',
    'workspace/activity', 'workspace/catalog', 'workspace/data_migration', 'workspace/kb_move', 'workspace/migration',
    'workspace/resources', 'workspace/session_move', 'workspace/session_transfer')]
# Requests that the pages never send, and damage that a learner cannot repair.
NEVER_SENT = re.compile(
    r'required\.?$|requires both|must be|^(Invalid|Unknown|Unsupported) |^No (fields|records|valid)'
    r'|^Requested provider |^Resource IDs '
    r'|^(Access denied|Book creation is not allowed|Workspace identity belongs to another user\.)$'
    r'|^A session cannot be its own parent$|^Search query cannot be empty$|^Module \{\} must|^journal '
    r'|^Move the conversation separately|^Use role_models |^Role models |^Rebuild configuration is only'
    r'|^PocketBase |^Re-index terminal state |^Source reference |^Route already complete$|^Failed to '
    r'|upload has no filename')


def deeptutor_refusals():
    for name in [*(f'api/routers/{route}.py' for route in ROUTES), *SERVICES]:
        for node in ast.walk(ast.parse((DEEPTUTOR / name).read_text('utf-8'))):
            if isinstance(node, ast.Assign) and getattr(node.targets[0], 'attr', '') == 'error':
                shown = [node.value]
            elif not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call)):
                continue
            elif getattr(node.exc.func, 'id', '') != 'HTTPException':
                shown = node.exc.args[:1]
            else:
                given = {**dict(zip(('status_code', 'detail'), node.exc.args)),
                         **{item.arg: item.value for item in node.exc.keywords}}
                if not re.search(r'400|403|409|413|422', ast.unparse(given['status_code'])):
                    continue
                shown = [given.get('detail')]
            for value in shown:
                for text in sentences(value):
                    if ' ' in text and not NEVER_SENT.search(text):
                        yield f'{name}:{node.lineno}', text


class DeepTutorRefusalLanguageTests(unittest.TestCase):
    maxDiff = None

    def test_every_reason_for_a_refusal_has_a_translation(self):
        """Without one the page can only say that something did not work."""
        refusals = list(deeptutor_refusals())
        self.assertGreater(len(refusals), 60)
        chinese = known('zh')
        missing = sorted({f'{place} | {text}' for place, text in refusals
                          if not re.search(r'[\u3400-\u9fff]', chinese.get(text, ''))})
        self.assertEqual(missing, [], 'Add these sentences to locales/en and locales/zh standalone.json')

    def test_a_refusal_with_a_changing_part_is_recognized_on_the_page(self):
        source = (WEB / 'lib/service-message.ts').read_text('utf-8')
        templates = {re.sub(r'\{\{\w+\}\}', '{}', json.loads(f'"{line[2]}"') if line[1] == '"' else line[2])
                     for line in re.finditer(r'''^  (['"])(.+)\1,$''', source, re.M)}
        changing = {text for _, text in deeptutor_refusals() if '{}' in text}
        self.assertTrue(changing)
        self.assertEqual(sorted(changing - templates), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
