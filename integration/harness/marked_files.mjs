/** The learner's files keep the mark (EF BB BF) at their beginning, by which Excel knows that a CSV table is UTF-8 and
 * Windows PowerShell 5.1 that a script is. The library drops it with every edit, and Excel then shows Chinese as noise. */
import { open, readFile } from 'node:fs/promises';
import LocalFs from '@deepseek-ai/dsh-fs-local';

const MARK = '\uFEFF', BYTES = Buffer.from(MARK);

async function isMarked(path) {
  let file;
  try {
    file = await open(path);
    const { buffer, bytesRead } = await file.read(Buffer.alloc(BYTES.length), 0, BYTES.length, 0);
    return bytesRead === BYTES.length && buffer.equals(BYTES);
  } catch { return false; } // A new file, or one that the library itself will refuse.
  finally { await file?.close(); }
}

export default class MarkedFiles extends LocalFs {
  async writeText(target, content, expected, signal) {
    const marked = !content.startsWith(MARK) && await isMarked(target.targetKey);
    return super.writeText(target, marked ? MARK + content : content, expected, signal);
  }

  async editText(target, edit, expected, signal) {
    const marked = await isMarked(target.targetKey);
    const edited = await super.editText(target, edit, expected, signal);
    if (!marked) return edited;
    const { version } = await super.writeText(target, MARK + await readFile(target.targetKey, 'utf8'),
      { kind: 'replaceIfVersion', version: edited.version }, signal);
    return { ...edited, version };
  }
}
