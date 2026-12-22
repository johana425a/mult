/**
 * DeepSteam addition (ADR 0027): write the slide preview's browser code to a file.
 *
 *     tsx scripts/build-slide-client.ts <output.js>
 *
 * The Windows build runs this once, so an installed copy neither bundles thousands of source
 * files at every start nor has to install them.
 */
import { writeFile } from 'node:fs/promises';
import { buildSlideClientBundle } from '../src/preview-renderer.js';

const output = process.argv[2];
if (!output) throw new Error('Usage: tsx scripts/build-slide-client.ts <output.js>');
const code = await buildSlideClientBundle();
await writeFile(output, code);
console.log(`Slide preview: ${(code.length / 1e6).toFixed(1)} MB in ${output}`);
