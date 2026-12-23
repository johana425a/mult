"""A document is listed under a name its reader knows."""
import pymupdf
import pytest

from deeptutor.reading.service import material_summary
from deeptutor.reading.store import ReadingStore
from deeptutor.reading.titles import own_title


@pytest.mark.parametrize('title', ['Attention Is All You Need', '酶动力学 第一讲', 'Über die Größe der Atome',
    'Slide rules in the classroom', 'Document design for teachers', '3D structure of haemoglobin', 'Title page and beyond'])
def test_a_real_title_is_kept(title):
    assert own_title(f'  {title}\n') == title


@pytest.mark.parametrize('title', [None, '', ' ', 'untitled', 'Untitled Document', 'PowerPoint Presentation', 'PowerPoint 演示文稿',
    '幻灯片 1', 'Slide 1', '文档1', 'Microsoft Word - 第三章修改稿.doc', 'lecture_final_v3.pptx', 'main.tex', '2026-10-01', '无标题',
    'µÚ¶þ½² ÌÇ½Í½â', 'Lecture \ufffd\ufffd 3'])
def test_what_a_program_left_behind_is_not_a_title(title):
    assert own_title(title) == ''


@pytest.mark.parametrize('title, shown', [('untitled', '第二讲 糖酵解'), ('糖酵解与丙酮酸的去路', '糖酵解与丙酮酸的去路')])
def test_the_list_shows_the_file_name_instead(tmp_path, title, shown):
    source = tmp_path / '第二讲 糖酵解.pdf'
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), 'Glycolysis makes two pyruvate from one glucose.')
        document.set_metadata({'title': title})
        document.save(source)
    manifest = ReadingStore(tmp_path / 'library').ingest(source, filename=source.name)
    assert manifest.title == shown
    assert ' 0 chars' not in material_summary(manifest)
