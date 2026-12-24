/** File-backed source coverage survives context compaction and task restarts. */
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { readStateFile, writeStateFile } from './state_files.mjs';

const normalized = path => String(path).replaceAll('\\','/').replace(/^\.\//,'');
const hasBeenRead = source => Boolean(source.units?.length || Object.keys(source.delivered_units ?? {}).length);
/** Inside the folder a path works at both access levels. The file of a reading material does not open by its own path. */
const placeRank = place => place.startsWith('reading:') ? 1 : /^(?:\/|[a-z]:|\.\.\/)/i.test(place) ? 2 : 0;
const betterPlace = (known, other) => known === undefined || other !== undefined && placeRank(other) < placeRank(known) ? other : known;

/** The first read takes over what was listed or noted of a file. A version that was read stays available under its own key. */
function supersede(ledger, priorKey, key) {
  const prior = ledger.sources[priorKey], source = ledger.sources[key], read = hasBeenRead(prior);
  const kept = ['supported','bytes','mtime_ns','listed', ...(read ? [] : ['source_summary','output_references','notes_provenance'])];
  for (const field of kept) if (prior[field] !== undefined) source[field] ??= prior[field];
  source.location = betterPlace(source.location, prior.location);
  for (const alias of Object.keys(ledger.aliases ?? {})) if (ledger.aliases[alias] === priorKey) ledger.aliases[alias] = key;
  if (read) { prior.archived=true; prior.superseded_by=key; } else delete ledger.sources[priorKey];
}

/** Ledgers saved by earlier versions: a list that nothing reads, and listed files beside their reading. */
function tidied(ledger) {
  delete ledger.version_aliases;
  for (const [key, source] of Object.entries(ledger.sources ?? {}))
    if (source.archived && !hasBeenRead(source)) {
      if (ledger.sources[source.superseded_by]) supersede(ledger, key, source.superseded_by); else delete ledger.sources[key];
    }
  return ledger;
}

export async function createTaskLedger(profile, options = {}) {
  const root = join(profile, 'source-ledgers');
  await mkdir(root, { recursive: true });
  const cache = new Map(); const writes = new Map(); const loads = new Map(); const operations = new Map();
  function pathFor(id) { return join(root, createHash('sha256').update(id).digest('hex') + '.json'); }
  async function load(id) {
    if (!cache.has(id) && !loads.has(id)) loads.set(id, (async () => {
      // An empty ledger claims nothing was read, so sources are read again.
      const value = await readStateFile(pathFor(id));
      cache.set(id, value ? tidied(value) : { schema: 1, session_id: id, manifest_complete: false, sources: {}, summary: '', next_steps: [] });
    })().finally(() => loads.delete(id)));
    if (loads.has(id)) await loads.get(id);
    return cache.get(id);
  }
  async function save(id, ledger) {
    ledger.updated_at = new Date().toISOString();
    const content = JSON.stringify(ledger);
    const previous = writes.get(id) ?? Promise.resolve();
    const job = previous.then(() => writeStateFile(pathFor(id), content));
    writes.set(id, job.catch(() => {})); await job;
  }
  function mergeEvidence(target, prior) {
    target.units=[...new Map([...(target.units||[]),...(prior.units||[])].map(unit=>[JSON.stringify(unit),unit])).values()];
    target.delivered_units ??= {};
    for(const [index,unit] of Object.entries(prior.delivered_units||{})) {
      const current=target.delivered_units[index];
      if(!current){target.delivered_units[index]=unit;continue;}
      if(current.text_hash!==unit.text_hash||current.total_chars!==unit.total_chars)continue;
      const spans=[...current.spans,...unit.spans].sort((a,b)=>a[0]-b[0]), merged=[];
      for(const span of spans){const last=merged.at(-1);if(last&&span[0]<=last[1])last[1]=Math.max(last[1],span[1]);else merged.push([...span]);}
      current.spans=merged;current.delivered=merged.length===1&&merged[0][0]===0&&merged[0][1]===current.total_chars;
    }
    target.unit_count ??= prior.unit_count;
    target.output_references=[...new Set([...(target.output_references||[]),...(prior.output_references||[])])];
    if(prior.source_summary && prior.source_summary!==target.source_summary)
      target.migrated_summaries=[...new Set([...(target.migrated_summaries||[]),prior.source_summary])];
    target.complete=Number.isInteger(target.unit_count)&&Object.values(target.delivered_units).filter(unit=>unit.delivered).length===target.unit_count;
    if(Number.isInteger(target.unit_count))target.pending_units=Array.from({length:target.unit_count},(_,i)=>i+1).filter(i=>!target.delivered_units[i]?.delivered);
  }
  /** The ledger's key of a source, which is made when it is new. A lookup makes nothing and may return undefined. */
  async function sourceKey(id, ledger, path, result, { lookup = false } = {}) {
    if (lookup) {
      if (ledger.sources[path]) return path;
      const place = normalized(path);
      const shown = Object.keys(ledger.sources).find(key => !ledger.sources[key].archived && placeOf(ledger.sources[key]) === place);
      if (shown) return shown;
    }
    let binding;
    try { binding = await options.resolveSource?.(id, path, result); }
    catch (cause) { if (lookup) return undefined; throw cause; }
    if(!binding) {
      // The resolver knows files. A reading material is found by the name it was recorded under.
      const recorded = lookup && Object.entries(ledger.aliases ?? {}).find(([alias, key]) =>
        alias.endsWith(']:' + normalized(path)) && ledger.sources[key] && !ledger.sources[key].archived);
      return recorded ? recorded[1] : normalized(path);
    }
    if(!binding.owner||!binding.scope||!binding.source_id||!Array.isArray(binding.aliases))throw new Error('source_identity_invalid');
    ledger.aliases ??= {};
    const scope=JSON.stringify([binding.owner,binding.scope]), aliases=[...new Set([path,...binding.aliases].map(normalized))];
    const priorKeys=[...new Set([...aliases,...aliases.map(alias=>ledger.aliases[scope+':'+alias]).filter(Boolean)])];
    // A raw file read has no extraction revision. It may use the latest exact,
    // broker-registered alias, but cannot transfer evidence across revisions.
    const existing=aliases.map(alias=>ledger.sources[ledger.aliases[scope+':'+alias]]).find(source=>source && !source.archived
      && source.source_identity?.owner===binding.owner && source.source_identity?.scope===binding.scope
      && (!binding.sha256 || source.sha256===binding.sha256));
    const location=normalized(binding.location ?? path);
    if (binding.version == null && existing) { existing.location = betterPlace(existing.location, location); return existing.path; }
    const sourceIdentity={owner:binding.owner,scope:binding.scope,source_id:normalized(binding.source_id),
      version:binding.version ?? null,sha256:binding.sha256 ?? null};
    const serialized=JSON.stringify(sourceIdentity);
    const key='source:'+createHash('sha256').update(serialized).digest('hex');
    // Notes may be saved for a file that was read with another tool, but not for one that does not exist.
    if (lookup && !ledger.sources[key] && (lookup !== 'existing file' || binding.exists === false)) return undefined;
    ledger.sources[key] ??= {path:key,location,units:[],complete:false,status:'pending',source_identity:sourceIdentity,sha256:binding.sha256 ?? null};
    // Contents that come back are the current version again.
    delete ledger.sources[key].archived; delete ledger.sources[key].superseded_by;
    for(const alias of aliases)ledger.aliases[scope+':'+alias]=key;
    for(const priorKey of priorKeys)if(priorKey!==key&&ledger.sources[priorKey]) {
      const prior=ledger.sources[priorKey];
      // Old unversioned evidence remains available by its saved key. Unknown
      // provenance never becomes proof for a newly extracted source version.
      if(JSON.stringify(prior.source_identity)===serialized)mergeEvidence(ledger.sources[key],prior);
      if(!prior.source_identity || prior.source_identity.owner===binding.owner && prior.source_identity.scope===binding.scope)
        supersede(ledger,priorKey,key);
    }
    return key;
  }
  // `path` of a source is the ledger's own key, which is often a checksum. The
  // model gets the path that its tools take.
  const placeOf = source => source.location ?? source.source_identity?.source_id ?? source.path;
  const deliveredCount = source => Object.values(source.delivered_units ?? {}).filter(unit => unit.delivered).length;
  function ranges(numbers) {
    const parts = [];
    for (const number of numbers) {
      const last = parts.at(-1);
      if (last && last[1] + 1 === number) last[1] = number; else parts.push([number, number]);
    }
    const written = parts.slice(0, 20).map(([from, to]) => from === to ? `${from}` : `${from}-${to}`).join(', ');
    return parts.length > 20 ? `${written}, ...` : written;
  }
  /** One source for the model: its path and what is left to read. Checksums, owners and times stay here. */
  function row(source) {
    return { path: placeOf(source), ...(source.title ? { title: source.title } : {}),
      complete: Boolean(source.complete), status: source.status ?? 'pending',
      ...(source.bytes != null && !source.complete ? { bytes: source.bytes } : {}),
      ...(Number.isInteger(source.unit_count) ? { unit_count: source.unit_count, delivered_unit_count: deliveredCount(source) } : {}),
      ...(!source.complete && source.pending_units?.length ? { pending_units: ranges(source.pending_units) } : {}),
      ...(source.native_delivered_locators?.length ? { pages_returned: ranges(source.native_delivered_locators) } : {}),
      ...(source.coverage?.visual_review_required ? { visual_review_required: true } : {}),
      ...(source.gone ? { no_longer_in_folder: true } : {}),
      ...(source.source_summary ? { has_saved_summary: true } : {}),
      ...(source.output_references?.length ? { output_reference_count: source.output_references.length } : {}) };
  }
  const byName = new Intl.Collator(undefined, { numeric: true }).compare;
  const isLeft = source => !source.complete && source.supported !== false && !source.gone;
  /** The files by name. The order does not change while they are read, or a reader that goes page by page skips some. */
  function listed(ledger, folder) {
    const inside = folder && normalized(folder).replace(/\/+$/, '').toLowerCase();
    return Object.values(ledger.sources).filter(source => {
      if (source.archived) return false;
      if (!inside || inside === '.') return true;
      const place = placeOf(source).toLowerCase();
      return place === inside || place.startsWith(inside + '/');
    }).map(source => ({ source, place: placeOf(source) }))
      .sort((a, b) => byName(a.place, b.place)).map(({ source }) => source);
  }
  const nextLeft = sources => sources.filter(isLeft).slice(0, 5).map(placeOf);
  function state(ledger) {
    const sources = Object.values(ledger.sources).filter(source => !source.archived && !source.gone);
    const completed = sources.filter(source => source.complete).length;
    const unsupported = sources.filter(source => source.supported === false).length;
    return { manifest_complete: ledger.manifest_complete,
      coverage: { source_count: sources.length, complete_count: completed, unsupported_count: unsupported,
        scope: 'tool_result_delivery', semantic_completeness: 'not_guaranteed',
        pending_count: sources.length - completed - unsupported,
        excluded_entries: ledger.excluded_entries ?? 0, unavailable_entries: ledger.unavailable_entries ?? 0,
        skipped_entries: ledger.skipped_entries ?? 0,
        reading_complete: ledger.manifest_complete && sources.length === completed && !(ledger.unavailable_entries > 0) } };
  }
  function summary(ledger, offset = 0, limit = 30, folder = undefined) {
    const sources = listed(ledger, folder), rows = sources.slice(offset, offset + limit).map(row);
    return { summary: ledger.summary, next_steps: ledger.next_steps, ...state(ledger),
      ...(folder ? { folder, folder_source_count: sources.length } : {}), next_unread: nextLeft(sources),
      sources: rows, offset, next_offset: offset + rows.length < sources.length ? offset + rows.length : null };
  }
  /** A source of which nothing was read, or whose content was replaced since. */
  const fresh = (key, prior) => ({ path: key, ...(prior?.location ? { location: prior.location } : {}),
    ...(prior?.source_identity ? { source_identity: prior.source_identity } : {}), units: [], complete: false, status: 'pending' });
  const knownPlaces = ledger => listed(ledger).slice(0, 12).map(placeOf);
  /** A folder is named as the tools take it. The opened folder itself is ''. */
  async function folderPlace(id, folder) {
    const binding = folder ? await Promise.resolve(options.resolveSource?.(id, folder, {})).catch(() => null) : null;
    return binding?.location ?? folder;
  }
  /** A file that the whole list of its folder no longer holds was moved or deleted. What was read of it stays. */
  function leaveOutGone(ledger, folder, list) {
    const outside = !folder || folder === '.' ? placeRank : () => 0;
    for (const source of listed(ledger, folder)) {
      if (!source.listed || source.listed === list || outside(placeOf(source))) continue;
      if (hasBeenRead(source)) source.gone = true; else delete ledger.sources[source.path];
    }
  }
  const api = {
    async recordTeaching(id, references) {
      const ledger = await load(id), keys = new Set();
      for(const ref of references || []) {
        if(ref.type !== 'reading' || typeof ref.material_id !== 'string' || !Number.isInteger(ref.material_revision) || !Number.isInteger(ref.page))continue;
        const key=await sourceKey(id,ledger,`reading:${ref.material_id}@${ref.material_revision}`,ref);keys.add(key);
        const digest=ref._source_binding?.sha256;
        const previous=ledger.sources[key];
        const source=previous && (!digest||!previous.sha256||previous.sha256===digest) ? previous : {path:key,units:[],complete:false,status:'partially_delivered',semantic_completeness:'not_guaranteed'};
        if (ref.title) source.title = ref.title;
        source.sha256=digest || source.sha256;
        source.units=[...new Map([...source.units,{page:ref.page}].map(unit=>[unit.page,unit])).values()];
        // Native references prove these locators were returned. They don't
        // include character spans or total scope, so never assert completion.
        source.native_delivered_locators=source.units.map(unit=>unit.page).sort((a,b)=>a-b);
        source.coverage_source='native_reading_tool_references';ledger.sources[key]=source;
      }
      if(keys.size)await save(id,ledger);
      return [...keys].map(key => placeOf(ledger.sources[key]));
    },
    async recordDocument(id, requestedPath, result) {
      if (!result?.ok) return;
      const ledger = await load(id);
      const key = await sourceKey(id,ledger,requestedPath,result);
      const digest = result.document?.sha256;
      let source = ledger.sources[key];
      if (!source || digest && source.sha256 && digest !== source.sha256) source = fresh(key, source);
      delete source.gone;
      source.sha256 = digest ?? source.sha256;
      source.unit_count = result.document?.unit_count ?? source.unit_count;
      source.delivered_units ??= {};
      for (const unit of result.units ?? []) {
        if (!Number.isInteger(unit.unit_index) || unit.unit_index < 1) continue;
        const unitKey = String(unit.unit_index), old = source.delivered_units[unitKey];
        const total = unit.total_chars;
        const start = unit.char_start, end = unit.char_end;
        if (![total, start, end].every(Number.isInteger) || start < 0 || end < start || end > total) continue;
        const sameText = old && old.text_hash === unit.unit_text_sha256 && old.total_chars === total;
        const spans = [...(sameText ? old.spans : []), [start, end]].sort((a, b) => a[0] - b[0]);
        const merged = [];
        for (const span of spans) {
          const last = merged.at(-1);
          if (last && span[0] <= last[1]) last[1] = Math.max(last[1], span[1]);
          else merged.push([...span]);
        }
        source.delivered_units[unitKey] = { unit_index: unit.unit_index, locator: unit.locator,
          text_hash: unit.unit_text_sha256, total_chars: total, spans: merged,
          delivered: merged.length === 1 && merged[0][0] === 0 && merged[0][1] === total,
          unresolved: unit.coverage?.unresolved ?? [], visual_review_required: unit.coverage?.visual_review_required === true };
      }
      const locators = (result.units ?? []).map(unit => unit.locator).filter(Boolean);
      source.units = [...new Map([...source.units, ...locators].map(locator => [JSON.stringify(locator), locator])).values()];
      source.next_cursor = result.next_cursor ?? result.pagination?.next_cursor ?? null;
      // Exhausting one arbitrary requested range does not imply the whole file.
      // Only parser-owned coverage metadata can certify whole-document coverage.
      source.coverage = result.coverage ?? source.coverage;
      // Only tool-returned ranges count. Extraction in another conversation or
      // an exhausted last-page cursor cannot mark this task's source as read.
      source.complete = Number.isInteger(source.unit_count) && source.unit_count >= 0
        && Object.values(source.delivered_units).filter(unit => unit.delivered).length === source.unit_count;
      source.semantic_completeness = 'not_guaranteed';
      source.pending_units = Number.isInteger(source.unit_count)
        ? Array.from({ length: source.unit_count }, (_, i) => i + 1).filter(i => !source.delivered_units[i]?.delivered) : [];
      source.status = result.status ?? 'read';
      source.engine = result.engine ?? result.parser?.engine ?? source.engine;
      ledger.sources[key] = source; await save(id, ledger);
    },
    async manifest(id, entries, complete, cursor = null, metadata = {}, folder = undefined) {
      const ledger = await load(id);
      for (const entry of entries) {
        if (!entry.path || entry.kind === 'directory' || entry.type === 'directory') continue;
        const key = await sourceKey(id,ledger,entry.path,entry);
        const source = ledger.sources[key] ??= fresh(key);
        // The next read decides: the same contents bring back what was read of
        // them, others start a new version of this source.
        if (hasBeenRead(source) && source.mtime_ns != null && entry.mtime_ns != null &&
          (source.mtime_ns !== entry.mtime_ns || source.bytes !== entry.bytes))
          Object.assign(source, { complete: false, status: 'changed_since_read' });
        Object.assign(source, { supported: entry.supported, bytes: entry.bytes, mtime_ns: entry.mtime_ns, listed: metadata.inventory_id });
        delete source.gone;
        if (entry.supported === false) source.status = 'unsupported';
      }
      if (complete && metadata.inventory_id && !metadata.unavailable_entries)
        leaveOutGone(ledger, await folderPlace(id, folder), metadata.inventory_id);
      ledger.manifest_complete = complete; ledger.manifest_cursor = cursor;
      for (const key of ['skipped_entries', 'excluded_entries', 'unavailable_entries']) {
        if (Number.isInteger(metadata[key]) && metadata[key] >= 0) ledger[key] = metadata[key];
      }
      await save(id, ledger); return summary(ledger);
    },
    async update(id, input) {
      const ledger = await load(id);
      if (typeof input.source_path === 'string') input = { ...input,
        source_path: await sourceKey(id, ledger, input.source_path, {}, { lookup: 'existing file' }) ?? '' };
      const invalid = () => Object.assign(new Error('Progress is too large or malformed. Save per-source notes with source_path/source_summary and store full outputs in task files; no existing progress was changed.'), { code: 'task_progress_size_limit' });
      if (input.summary !== undefined && (typeof input.summary !== 'string' || input.summary.length > 12000)) throw invalid();
      if (input.next_steps !== undefined && (!Array.isArray(input.next_steps) || input.next_steps.length > 100
        || input.next_steps.some(value => typeof value !== 'string' || value.length > 1000))) throw invalid();
      if (input.source_path !== undefined && (typeof input.source_path !== 'string' || !ledger.sources[input.source_path]))
        throw Object.assign(new Error('Unknown source_path. Use read_task_progress to get its recorded path. Known paths: '+knownPlaces(ledger).join(', ')),{code:'task_progress_source_unknown'});
      if (input.source_summary !== undefined && (!input.source_path || typeof input.source_summary !== 'string' || input.source_summary.length > 24000)) throw invalid();
      if (input.output_references !== undefined && (!input.source_path || !Array.isArray(input.output_references) || input.output_references.length > 100
        || input.output_references.some(value => typeof value !== 'string' || value.length > 2000))) throw invalid();
      if (typeof input.summary === 'string') ledger.summary = input.summary;
      if (input.next_steps) ledger.next_steps = [...input.next_steps];
      if (input.source_path) {
        const source = ledger.sources[input.source_path];
        if (input.source_summary !== undefined) source.source_summary = input.source_summary;
        if (input.output_references !== undefined) source.output_references = [...input.output_references];
        source.notes_provenance = 'task_summary_not_independent_verification';
      }
      await save(id, ledger);
      // The answer to every saved note. The whole list again each time filled the conversation.
      return { saved: true, ...(input.source_path ? { source_path: placeOf(ledger.sources[input.source_path]) } : {}), ...state(ledger),
        next_unread: nextLeft(listed(ledger)) };
    },
    /** The sources, or those in one folder. */
    async read(id, offset = 0, limit = 30, folder = undefined) {
      return summary(await load(id), offset, Math.min(100, Math.max(1, limit)), await folderPlace(id, folder));
    },
    async source(id, path, offset = 0, limit = 30) {
      const ledger = await load(id);
      const key = await sourceKey(id, ledger, path, {}, { lookup: true }), source = ledger.sources[key];
      if (!source) return { found: false, path, known_paths: knownPlaces(ledger) };
      const earlier = Object.values(ledger.sources).filter(version => version.archived && version.superseded_by === key)
        .map(version => ({ source_path: version.path, complete: version.complete, has_saved_summary: Boolean(version.source_summary) }));
      const count = source.unit_count ?? 0, end = Math.min(count, offset + Math.min(100, Math.max(1, limit)));
      return { found: true, path, unit_count: count, complete: source.complete, status: source.status,
        source_summary: source.source_summary ?? '', output_references: source.output_references ?? [],
        notes_provenance: source.notes_provenance, ...(earlier.length ? { earlier_versions: earlier } : {}),
        units: Array.from({ length: Math.max(0, end - offset) }, (_, i) => source.delivered_units?.[offset + i + 1]
          ?? { unit_index: offset + i + 1, delivered: false, spans: [] }),
        offset, next_offset: end < count ? end : null, next_cursor: source.next_cursor };
    },
    /** For the instructions of a turn. Empty while no source was listed or read and nothing was saved. */
    async context(id) {
      const ledger = await load(id);
      if (!Object.keys(ledger.sources).length && !ledger.summary && !ledger.next_steps.length) return '';
      return 'Persistent task source ledger as it was when this turn began. The sources below are the next ones to read; '
        + 'read_task_progress shows the present state and all of them:\n' + JSON.stringify({ summary: ledger.summary,
          next_steps: ledger.next_steps, ...state(ledger), sources: listed(ledger).filter(isLeft).slice(0, 8).map(row) });
    },
  };
  // Serialize the entire read/modify/write operation, including asynchronous
  // broker resolution, not only the final write of a stale JSON snapshot.
  return Object.fromEntries(Object.entries(api).map(([name, operation]) => [name, (id, ...args) => {
    const job=(operations.get(id) ?? Promise.resolve()).then(()=>operation(id,...args));
    const settled=job.catch(()=>{});operations.set(id,settled);
    settled.then(()=>{if(operations.get(id)===settled)operations.delete(id);});
    return job;
  }]));
}
