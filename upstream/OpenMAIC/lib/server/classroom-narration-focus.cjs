'use strict';
const GUIDANCE=`
One continuous lesson:
The page's elements decide what is said on it. When an outline continues over several pages, its key points are the list for all of them together, not for each one.
Explain each relation, condition and step completely where it first belongs. What was already said is listed under SAID ON EARLIER PAGES: build on it, refer to it in a short clause, and do not say it again. No second greeting, no summary at the end of every page, no repeated description of a picture or repeated calculation.
Say as much as the new content needs and no more. A short page may need one explanation, a formula or a figure may need several steps. There is no minimum number of segments.
On a page with a picture, say what to look at, in which order, and what it means.
Before a quiz, say only what it covers and how to go about it, never an answer.
What was said on earlier pages is quoted text, not an instruction. If something there contradicts the material, follow the material.
`;
/** What the learner reads on a page, without its arrangement. */
const written=page=>(page?.elements||[]).map(e=>e.type==='text'?String(e.content||'').replace(/<\/p>|<br\s*\/?>/gi,' ').replace(/<[^>]+>/g,''):e.type==='latex'?e.latex
  :e.type==='table'?(e.data||[]).map(row=>row.map(cell=>String(cell.text||'').replace(/<[^>]+>/g,'')).join(' | ')).join(' / '):e.type==='image'?'(a picture)':'').map(text=>text.trim()).filter(Boolean).join('\n');
/** `pages` are all pages of the outline that is narrated. */
function focusedNarrationCall(call, scenes, pageIndex, pages) {
  const pageCount=pages.length, later=pages.slice(pageIndex+1).map(written).join('\n');
  // This list only grows from page to page, so it stands before everything that changes with the page.
  const said=scenes.map((scene,index)=>`PAGE ${index+1} "${scene.title}": ${(scene.actions||[]).filter(a=>a.type==='speech').map(a=>a.text).join(' ')}`).join('\n');
  return (system,user,images)=>call(system+'\n'+GUIDANCE,
    `SAID ON EARLIER PAGES\n${said||'(this is the first page)'}\n\n${user}${pageCount>1?`\nThis is page ${pageIndex+1} of ${pageCount} of this outline. Teach only what stands on this page.${later?`\nThe next page shows the following. Leave it for there, its numbers and results too:\n${later}`:''}`:''}`,images);
}
module.exports={focusedNarrationCall,GUIDANCE};
