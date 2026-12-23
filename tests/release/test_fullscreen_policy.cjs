'use strict';
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(require('node:path').join(__dirname, '../../desktop/main.cjs'), 'utf8');
const { isLocalPage } = require('../../desktop/policy.cjs');
const begin = source.indexOf('  const mayReadPickedFolder = ');
const end = source.indexOf("  window.webContents.on('did-finish-load'", begin);
assert(begin >= 0 && end > begin);
let shown, request, check, restricted, prompts = 0;
const contents = { getURL: () => 'deepsteam://app/education', session: {
  setPermissionRequestHandler: fn => { request=fn; },
  setPermissionCheckHandler: fn => { check=fn; },
  on: (name, fn) => { assert.equal(name,'file-system-access-restricted'); restricted=fn; },
}, on() {} };
vm.runInNewContext(source.slice(begin,end), {
  window:{webContents:contents}, isLocalPage,
  dialog:{showMessageBox:async (_window, box) => { prompts++; shown=box; return {response:0}; }},
  currentWords: () => require('../../desktop/startup-copy.cjs').shellCopy('zh'),
});
function requestResult(wc, permission, requestingUrl, extra={}) {
  let result;
  request(wc,permission,value=>{result=value;},{requestingUrl,...extra});
  return result;
}
assert.equal(check(contents,'fullscreen','deepsteam://app'),true);
assert.equal(check(contents,'fullscreen','deepsteam://classroom'),true);
assert.equal(requestResult(contents,'fullscreen','deepsteam://app/education'),true);
assert.equal(requestResult(contents,'fullscreen','deepsteam://classroom/classroom/test'),true);
assert.equal(check(contents,'fullscreen','https://example.com'),false);
assert.equal(requestResult(contents,'fullscreen','https://example.com'),false);
assert.equal(requestResult({},'fullscreen','deepsteam://app'),false);
assert.equal(requestResult(contents,'automatic-fullscreen','deepsteam://app'),false);
assert.equal(requestResult(contents,'media','deepsteam://app',{mediaTypes:['video']}),false);
assert.equal(check(contents,'geolocation','deepsteam://app'),false);
assert.equal(prompts,0);

// The copy buttons write text to the clipboard; nothing may read it.
assert.equal(check(contents,'clipboard-sanitized-write','deepsteam://app'),true);
assert.equal(requestResult(contents,'clipboard-sanitized-write','deepsteam://app/chat'),true);
assert.equal(check(contents,'clipboard-sanitized-write','https://example.com'),false);
assert.equal(requestResult(contents,'clipboard-sanitized-write','https://example.com'),false);
assert.equal(check(contents,'clipboard-read','deepsteam://app'),false);
assert.equal(requestResult(contents,'clipboard-read','deepsteam://app/chat'),false);

// Importing old conversations reads the folder that the learner has picked.
const folder={fileAccessType:'readable',isDirectory:true,filePath:'C:/Users/me/.claude'};
assert.equal(requestResult(contents,'fileSystem','deepsteam://app/agents',folder),true);
assert.equal(check(null,'fileSystem','deepsteam://app/',folder),true); // Electron 44 names no contents here.
assert.equal(check(null,'fileSystem','https://example.com/',folder),false);
const writing={...folder,fileAccessType:'writable'};
assert.equal(requestResult(contents,'fileSystem','deepsteam://app/agents',writing),false);
assert.equal(check(null,'fileSystem','deepsteam://app/',writing),false);
assert.equal(check(null,'fileSystem','deepsteam://app/'),false);
assert.equal(requestResult(contents,'fileSystem','https://example.com/',folder),false);
assert.equal(requestResult({},'fileSystem','deepsteam://app/agents',folder),false);
assert.equal(check({},'fileSystem','deepsteam://app/',folder),false);
assert.equal(prompts,0);
// A protected folder, such as the whole user folder, is explained and the picker opens again.
restricted({},{},answer=>{
  assert.equal(answer,'tryAgain'); assert.equal(prompts,1); assert.match(shown.detail,/\.claude/);
  console.log('Text can be copied; a picked folder can be read, never written.');
});
console.log('Ten native permission handler checks passed; no microphone or external permission expansion.');
