/** Offline policy checks for the source checkout and the installed application. */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile, mkdtemp, rm, realpath} from 'node:fs/promises';
import {existsSync} from 'node:fs';
import {registerHooks, syncBuiltinESMExports} from 'node:module';
import childProcess from 'node:child_process';
import {tmpdir} from 'node:os';
import {join, dirname, basename} from 'node:path';

const root = dirname(import.meta.dirname);
const registry = 'https://registry.npmjs.org/';
const read = name=>readFile(join(root,name),'utf8');

test('locked npm tarballs come from the official registry',async()=>{
  const paths=['desktop','installer/desktop-build-tools','integration/harness'];
  for (const dir of paths) {
    assert.ok((await read(dir+'/.npmrc')).split(/\r?\n/).includes('registry='+registry),dir);
  }
  const locks=paths.map(dir=>dir+'/package-lock.json');
  const manifest='runtime/native-frontend.json';
  if (existsSync(join(root,manifest))) {
    const {build_id}=JSON.parse(await read(manifest));
    assert.match(build_id,/^[a-zA-Z0-9_-]+$/);
    locks.push('runtime/native-frontends/'+build_id+'/node_modules/.package-lock.json',
      'runtime/harness/package-lock.json','runtime/render-service/package-lock.json','runtime/pglite/package-lock.json');
  } else {
    locks.push('upstream/DeepTutor/web/package-lock.json','upstream/OpenMAIC/render-service/package-lock.json',
      'runtime-dependencies/pglite/package-lock.json','upstream/DeepSeekHarness/scripts/dependency-catalog/package-lock.json');
    assert.ok((await read('upstream/DeepTutor/web/.npmrc')).includes('registry='+registry));
  }
  for(const path of locks) {
    const entries=Object.values(JSON.parse(await read(path)).packages).filter(p=>p.resolved && !p.link);
    assert.ok(entries.length,path);
    for(const pkg of entries) assert.ok(pkg.resolved.startsWith(registry),path+' has an unexpected tarball host');
  }
});

test('managed MCP installs isolate npm config and pin the registry without running npm',async t=>{
  const temp=await realpath(tmpdir());
  const cwd=await mkdtemp(join(temp,'ds-official-npm-'));
  const hooks=registerHooks({resolve(id,ctx,next){
    if(id==='@deepseek-ai/dsh-tools') return {url:'data:text/javascript,export const defineTool=t=>t',shortCircuit:true};
    return next(id,ctx);
  }});
  const previous=process.env.npm_config_registry;
  t.after(async()=>{
    t.mock.restoreAll();
    syncBuiltinESMExports();
    hooks.deregister();
    if (previous===undefined) delete process.env.npm_config_registry;
    else process.env.npm_config_registry=previous;
    assert.equal(dirname(await realpath(cwd)),temp);
    assert.match(basename(cwd),/^ds-official-npm-[a-zA-Z0-9]+$/);
    await rm(cwd,{recursive:true,force:true});
  });
  process.env.npm_config_registry='https://wrong.invalid/';
  const spawn=t.mock.method(childProcess,'spawn',()=>{throw Error('offline fixture');});
  syncBuiltinESMExports();
  const variant=process.env.DEEPSTEAM_TEST_RUNTIME==='1'?'runtime':'integration';
  const {installExtensionTools}=await import('../'+variant+'/harness/extensions.mjs');
  let tool;
  await installExtensionTools({effect:fn=>fn(),tools:{register:t=>{tool=t;}}},
    {profile:join(cwd,'profile'),fullAccess:()=>true,extensionsRoot:join(cwd,'extensions')});
  const result=await tool.execute({action:'install_mcp',id:'test',package:'@example/tool',version:'1.0.0',
    source_repository:'https://github.com/example/tool'},{signal:new AbortController().signal});
  assert.equal(result.status,'failed');
  assert.equal(spawn.mock.callCount(),1);
  const [,args,opts]=spawn.mock.calls[0].arguments;
  const value=flag=>{assert.ok(args.includes(flag));return args[args.indexOf(flag)+1];};
  assert.equal(value('--registry'),registry);
  assert.equal(opts.cwd,value('--prefix'));
  assert.equal(dirname(value('--globalconfig')),opts.cwd);
  assert.equal(await readFile(value('--userconfig'),'utf8'),'registry='+registry+'\n');
  assert.ok(!Object.keys(opts.env).some(k=>/registry|userconfig|globalconfig/i.test(k)));
  assert.ok(args.includes('--ignore-scripts'));
  assert.equal(args.at(-1),'@example/tool@1.0.0');
});
