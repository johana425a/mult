/** Which commands only list files, so that nobody is asked to allow them (ADR 0088). */
import test from 'node:test';
import assert from 'node:assert/strict';
import { listsFiles } from '../listing_commands.mjs';

// The first five were asked for by deepseek-flash in the running app.
const LISTS = [
  ['pwsh', { command: 'Get-ChildItem -Recurse -File | Select-Object FullName, Length | Format-List' }],
  ['pwsh', { command: "Get-ChildItem -LiteralPath 'C:\\home\\生化 讲义; 1' -File | Select-Object -ExpandProperty Name" }],
  ['exec', { code: "find . -maxdepth 1 -type f -iname '*.pdf' | wc -l" }],
  ['exec', { code: "import os\nfor root,dirs,files in os.walk('.'):\n    dirs[:] = [d for d in dirs if d not in ('.git',)]\n    for f in files:\n        print(os.path.join(root,f))" }],
  ['exec', { code: "from pathlib import Path\np = Path('.')\nprint(sum(1 for f in p.iterdir() if f.is_file() and f.suffix.lower() == '.pdf'))" }],
  ['exec', { code: "import json,os\nfor root,d,f in os.walk('.'):\n    for x in f:\n        print(os.path.join(root,x))\n" }],
  ['exec', { code: "import glob; print(glob.glob('**/*.pdf', recursive=True))", language: 'python' }],
  ['exec', { code: 'ls', language: 'shell' }],
  ['pwsh', { command: "gci -Recurse | Where-Object { $_.Extension -eq '.pdf' } | Sort-Object Length" }],
  ['pwsh', { command: 'dir "chat/attachments"' }],
  ['pwsh', { command: 'Get-Content notes.md | Select-Object -First 20' }],
];

const DOES_MORE = [
  ['pwsh', { command: 'Get-ChildItem *.tmp | Remove-Item' }],
  ['pwsh', { command: 'Get-ChildItem; Remove-Item notes.md' }],
  ['pwsh', { command: 'Get-ChildItem > list.txt' }],
  ['pwsh', { command: 'Get-ChildItem | Out-File list.txt' }],
  ['pwsh', { command: 'Get-ChildItem | Where-Object { Remove-Item $_ }' }],
  ['pwsh', { command: 'Get-ChildItem $(Invoke-WebRequest example.org)' }],
  ['pwsh', { command: 'Get-ChildItem\nStop-Computer' }],
  ['pwsh', { command: 'Get-ChildItem -Recurse', run_in_background: true }],
  ['pwsh', { command: 'python train.py' }],
  ['pwsh', { command: '' }],
  ['exec', { code: "find . -name '*.tmp' -delete" }],
  ['exec', { code: "import numpy as np\nprint(np.polyfit([1,2],[3,4],1))" }],
  ['exec', { code: "import os\nfor f in os.listdir('.'):\n    os.remove(f)" }],
  ['exec', { code: "import os\nfor f in os.listdir('.'):\n    print(open(f).read())" }],
  ['exec', { code: "import os, shutil\nfor f in os.listdir('.'):\n    shutil.copy(f, 'copy')" }],
  ['exec', { code: "from pathlib import Path\nfor f in Path('.').glob('*.md'):\n    f.rename(f.name + '.txt')" }],
  ['exec', { code: "from pathlib import Path\nPath('a.html').write_text('<p>')" }],
  ['exec', { code: 'print(2 + 2)' }],
  ['exec', { code: undefined }],
  ['write', { file_path: 'a.md', content: 'ls' }],
];

test('a command that only lists or shows files is recognised', () => {
  for (const [name, args] of LISTS) assert.equal(listsFiles(name, args), true, args.command ?? args.code);
});

test('a command that does anything else goes the usual way', () => {
  for (const [name, args] of DOES_MORE) assert.equal(listsFiles(name, args), false, String(args.command ?? args.code));
});
