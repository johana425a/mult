"""The model sees the learner's own files first, each in one short line."""
import asyncio
from types import SimpleNamespace as NS

from deeptutor.services.workspace import service as workspaces
from deeptutor.tools import workspace as workspace_tools


def test_the_folders_of_the_app_do_not_hide_the_files_of_the_learner(tmp_path, monkeypatch):
    """Every conversation has a folder; in one real workspace there were 713 of them."""
    for number in range(40):
        (tmp_path / f'outputs/chat/unified_{number}').mkdir(parents=True)
        (tmp_path / f'chat/attachments/unified_{number}').mkdir(parents=True)
    (tmp_path / 'outputs/chat/unified_7/导出.md').write_text('米氏方程', encoding='utf-8')
    # Its copies of delivered files and the programs it ran are named nowhere.
    for hidden in ('outputs/.harness-deliveries/0152/导出.md', 'outputs/.deepsteam-execution/run.py'):
        (tmp_path / hidden).parent.mkdir(parents=True)
        (tmp_path / hidden).write_text('米氏方程', encoding='utf-8')
    (tmp_path / '生化').mkdir()
    (tmp_path / '生化/第一讲.md').write_text('米氏方程', encoding='utf-8')
    service, binding = workspaces.ContentWorkspaceService(), NS(root=tmp_path, workspace_id='w')
    monkeypatch.setattr(workspace_tools, '_binding', lambda _kwargs: (service, binding))

    def listed(**wanted):
        return asyncio.run(workspace_tools.WorkspaceListTool().execute(**wanted)).content.split('\n')[1:]
    lines = listed(depth=4, limit=10)
    assert sorted(line.split(' | ')[0] for line in lines) == [
        'chat/', 'chat/attachments/', 'outputs/', 'outputs/chat/', '生化/', '生化/第一讲.md']
    assert any(line.startswith('生化/第一讲.md | 12 bytes | 20') for line in lines)
    assert any(line.startswith('outputs/chat/ | 40 folders of the app') for line in lines)
    # Asked for by name they are shown, and a list that stops early says so.
    assert len(listed(path='outputs/chat')) == 40 and 'There is more' in listed(path='outputs/chat', limit=10)[-1]
    # A search looks at everything, but at the learner's own files first.
    assert [row['path'] for row in service.search_page(binding, '米氏方程')['matches']] == ['生化/第一讲.md', 'outputs/chat/unified_7/导出.md']
    monkeypatch.setattr(workspaces, '_MAX_SEARCH_SCAN_ENTRIES', 8)
    page = service.search_page(binding, '米氏方程')
    assert [row['path'] for row in page['matches']] == ['生化/第一讲.md'] and page['truncated']
