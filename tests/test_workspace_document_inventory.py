import tempfile
import unittest
from pathlib import Path

from integration.workspace_document_inventory import InventoryStore, KEPT_LISTS, _iterators


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.workspace = self.base / 'workspace'
        self.workspace.mkdir()
        self.state = self.base / 'state'
        self.store = InventoryStore(self.state)

    def tearDown(self):
        for key in list(_iterators):
            if key[0].startswith(str(self.base)):
                _iterators.pop(key)[1].close()
        self.temporary.cleanup()

    def all_pages(self, store=None, **first):
        store = store or self.store
        rows, payload = [], dict(first)
        for _ in range(100):
            result = store.page(self.workspace, payload)
            self.assertTrue(result['ok'], result)
            self.assertFalse(result['reading_complete'])
            self.assertLessEqual(len(result['entries']), 200)
            rows.extend(result['entries'])
            if result['next_cursor'] is None:
                self.assertTrue(result['catalog_complete'])
                return rows, result
            payload = {'cursor': result['next_cursor'], 'path': first.get('path', '.')}
        self.fail('inventory did not finish')

    def test_large_tree_is_complete_and_durable(self):
        for n in range(723):
            directory = self.workspace / str(n % 9)
            directory.mkdir(exist_ok=True)
            (directory / ('material%d.md' % n)).write_text('Body text', encoding='utf8')
        first = self.store.page(self.workspace, {'limit': 71})
        self.assertFalse(first['catalog_complete'])
        # Emulate process exit: no in-memory directory iterator survives.
        for key in list(_iterators):
            _iterators.pop(key)[1].close()
        rows, end = self.all_pages(InventoryStore(self.state), cursor=first['next_cursor'])
        rows = first['entries'] + rows
        self.assertEqual(len(rows), 723)
        self.assertEqual(len({row['path'] for row in rows}), 723)
        self.assertEqual(end['total_discovered'], 723)

    def test_a_folder_is_listed_as_it_is_now(self):
        for name in ('a.md', 'old.md'):
            (self.workspace / name).write_text('one')
        first, old = self.all_pages()
        self.assertEqual([row['path'] for row in sorted(first, key=lambda row: row['path'])], ['a.md', 'old.md'])
        (self.workspace / 'b.pdf').write_bytes(b'pdf')
        (self.workspace / 'a.md').write_text('longer now')
        (self.workspace / 'old.md').unlink()
        # Also after a restart, when the first list is still in the database.
        for store in (self.store, InventoryStore(self.state)):
            rows, new = self.all_pages(store)
            self.assertEqual({row['path']: row['bytes'] for row in rows}, {'a.md': 10, 'b.pdf': 3})
            self.assertNotEqual(old['inventory_id'], new['inventory_id'])

    def test_the_apps_own_copies_are_no_materials(self):
        for name in ('summary.md', 'outputs/chat/s/t/plot.md', 'outputs/.harness-deliveries/0152/summary.md',
                     'outputs/.deepsteam-execution/run.txt'):
            file = self.workspace / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('x')
        rows, _ = self.all_pages()
        self.assertEqual({row['path'] for row in rows}, {'summary.md', 'outputs/chat/s/t/plot.md'})

    def test_a_list_under_way_goes_on_beside_newer_ones(self):
        for n in range(300):
            (self.workspace / ('%d.txt' % n)).write_text('x')
        cursor = self.store.page(self.workspace, {})['next_cursor']
        for _ in range(KEPT_LISTS - 1):
            self.all_pages()
        rows, _ = self.all_pages(cursor=cursor)
        self.assertEqual(len(rows), 200)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM inventories').fetchone()[0], KEPT_LISTS)
        # Older ones leave with everything that belongs to them.
        self.all_pages()
        self.assertFalse(self.store.page(self.workspace, {'cursor': cursor})['ok'])
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM entries').fetchone()[0], 300 * KEPT_LISTS)
            self.assertEqual(db.execute('SELECT count(*) FROM directories').fetchone()[0], KEPT_LISTS)

    def test_scope_tamper_traversal_and_private_directory(self):
        (self.workspace / '.ssh').mkdir()
        (self.workspace / '.ssh' / 'id_rsa').write_text('do not index')
        (self.workspace / 'ordinary.bin').write_bytes(b'abc')
        rows, result = self.all_pages()
        self.assertEqual([r['path'] for r in rows], ['ordinary.bin'])
        self.assertFalse(rows[0]['supported'])
        self.assertEqual(result['skipped_entries'], 1)
        self.assertFalse(self.store.page(self.workspace, {'path': '../state'})['ok'])
        self.assertFalse(self.store.page(self.workspace, {'path': '.ssh'})['ok'])
        for n in range(301):
            (self.workspace / ('%d.txt' % n)).write_text('x')
        cursor = self.store.page(self.workspace, {'refresh': True})['next_cursor']
        self.assertFalse(self.store.page(self.workspace, {'cursor': cursor[:-2] + 'xx'})['ok'])
        other = self.base / 'other'
        other.mkdir()
        self.assertFalse(self.store.page(other, {'cursor': cursor})['ok'])

    def test_empty_and_subdirectory(self):
        rows, result = self.all_pages()
        self.assertEqual(rows, [])
        self.assertEqual(result['status'], 'ready')
        sub = self.workspace / 'sub'
        sub.mkdir()
        (sub / 'note.txt').write_text('x')
        rows, _ = self.all_pages(path='sub')
        self.assertEqual(rows[0]['path'], 'sub/note.txt')


if __name__ == '__main__':
    unittest.main()
