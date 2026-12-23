/**
 * Listing files needs no command (ADR 0088).
 *
 * Small models like to look around first and ask for `Get-ChildItem -Recurse`
 * or a few lines of Python with `os.walk`. In "workspace only" every command
 * puts a permission card in front of the learner, who only asked about the
 * attached lecture. The file tools show the same without a card, so the first
 * such command of a turn is not run: the model is told which tools to use.
 * A later one goes the usual way, for what those tools do not show.
 */
const SHELL_WORDS = new Set(['get-childitem', 'gci', 'ls', 'dir', 'find', 'tree', 'get-location', 'pwd',
  'get-content', 'gc', 'cat', 'type', 'head', 'tail', 'wc',
  'select-object', 'select', 'where-object', 'where', '?', 'sort-object', 'sort', 'measure-object', 'measure',
  'format-list', 'fl', 'format-table', 'ft', 'format-wide', 'fw', 'out-string', 'convertto-json']);
// More than one statement, a redirection, a call, or a word that changes or starts something.
const SHELL_DOES_MORE = /[;&>`\n]|\$\(|-(?:delete|exec\w*|ok)\b|\b(?:remove|move|copy|rename|set|new|start|stop|invoke|clear|add|out)-(?!string)\w+|(?:^|[\s{])(?:rm|del|mv|cp|iex)\s/i;
const PYTHON_LISTS = /\bos\.(?:walk|listdir|scandir)\s*\(|\.(?:iterdir|glob|rglob|iglob)\s*\(/;
const PYTHON_DOES_MORE = /\bopen\s*\(|\.(?:read|write|unlink|remove|rename|replace|rmdir|mkdir|touch|chmod|symlink|hardlink)\w*\s*\(|\bos\.(?:system|popen|exec|spawn|kill|startfile|environ|getenv)|\b(?:eval|exec|compile|__import__)\s*\(/;
const PYTHON_MODULES = new Set(['os', 'os.path', 'sys', 'glob', 'pathlib', 'fnmatch', 'json']);

function shellLists(command) {
  // What stands in quotes is an argument, such as a folder's name.
  const text = command.trim().replace(/'[^']*'|"[^"]*"/g, 'x');
  if (!text || SHELL_DOES_MORE.test(text)) return false;
  return text.replace(/\{[^{}]*\}/g, 'x').split('|')
    .every(part => SHELL_WORDS.has(part.trim().split(/\s+/)[0].toLowerCase()));
}

function pythonLists(code) {
  if (!PYTHON_LISTS.test(code) || PYTHON_DOES_MORE.test(code)) return false;
  const imports = [...code.matchAll(/\bfrom[ \t]+([\w.]+)[ \t]+import\b|^[ \t]*import[ \t]+([^\n;]+)/gm)];
  return imports.every(([, from, plain]) => (from ? [from] : plain.split(',').map(name => name.trim().split(/\s+/)[0]))
    .every(name => PYTHON_MODULES.has(name)));
}

/** True when a pwsh or exec call does nothing but show which files there are or what stands in one. */
export function listsFiles(name, args = {}) {
  const command = name === 'exec' ? args.code : name === 'pwsh' ? args.command : undefined;
  if (typeof command !== 'string' || args.run_in_background) return false;
  // Models also write shell commands into exec's default language, Python.
  return shellLists(command) || (name === 'exec' && pythonLists(command));
}

export const LIST_WITHOUT_COMMAND = 'Not run, and the user was not asked: listing and reading files needs no command. '
  + 'Use glob or catalog_workspace to see which files there are, read or read_document to read one, and read_source for an attached source. '
  + 'If you need something these do not show, such as sizes or dates, send the command again; the user is then asked to allow it.';
