"use strict";
exports.SLIDE_LAYOUT_GUIDANCE = `
Readable teaching page:
Plain and compact, no poster: no accent bars, divider rules, ornamental shapes or panels without content. One title at 32px that wraps naturally, everything else at 24px or larger.
Keep a short heading and its explanation in one text box, and related short points in one text box. Prefer whole sentences or meaningful phrases to single words.
Place a figure of the material beside its explanation: the figure on one side with its whole width and height (never cropped, stretched or hidden), the text in the other column, at least 16px apart. Put on the page only figures that its text explains.
Text boxes, axis labels and diagram labels need 20px of padding: at least 100px wide and 70px high for a short 24px label, more for a longer one. Lines must not cross text boxes. Give a diagram's nodes, arrows and labels one groupId, and leave nearby paragraphs out of it.
Tables are native tables with positive column widths and the complete value in each cell. Prefer one table to repeated formulas. A native chart needs 480px by 260px at least; use one where the learner reads something off it, such as a plot of the data, with its axes named.
Room: the body of the page is 900px wide and 400px high, from top 125 to 525. A line of 24px letters is 36px high, 41px where a paragraph ends, and holds 36 Chinese characters or 60 Latin letters across the page, 17 or 28 in a column 440px wide; count every line that wraps. A text box adds 30px, a fraction needs 70px. A full page is a box of two lines above two columns of five lines each, or a figure beside seven lines.
Teach what this outline assigns to this page, on one page. Show what the learner must see: terms, relations, data, steps and results, in short phrases. The narration says the sentences around them, and nothing stands on the page twice. What does not fit goes to a second page and tears the explanation apart, so write shorter; never crop a figure or drop a condition for it.
`;
exports.SIMPLE_SLIDE_GUIDANCE = `
Make this page simple so that it certainly fits: a title, two to four text boxes across the full width, and at most one formula, one table or one offered figure. No shapes, lines, charts or groups.
`;

/** For a page that needs a second one: the writer knows best what can be said in fewer words. */
exports.tooFullGuidance = pages => `

Your last version of this page holds more than one page can show: even in the smallest readable letters it takes ${pages} pages, and the explanation is torn apart. Write the complete page again so that it fits on one. Keep every formula, number with its unit, condition, step and result. Turn sentences into short phrases, name each symbol once, leave out what the narration can say and what stands there twice, and use the whole width.`;

/** For the outline: a wish for "two or three pages" is a number of pages, not of topics that may each take several. */
exports.PAGE_COUNT_GUIDANCE = `

NUMBER OF PAGES
If the learner's request says how many slides or pages this lesson shall have (not which pages of the material it covers), plan that many slides, for a range no more than its upper end, and add "onePage": true to each of these slides. Such a slide gets one page and no second one, so give it only as much as one page can show. Without such a wish leave "onePage" out.`;

/** Such a page that is still too full when it was written again: something has to go, and the writer decides what. */
exports.ONE_PAGE_GUIDANCE = `
The learner asked for a fixed number of pages, so this topic has one page and no second one, and shortening the words was not enough. Choose what the learner has to see: the relation, the one figure or plot that shows it best and not two that show the same, the steps and results with their numbers. Put a calculation of several steps into one formula with aligned lines. The narration says everything else.`;

/** For a page that is made again while its topic goes on over other pages. */
exports.partOfTopicGuidance = (number, others) => `

This page is number ${number} of the ${others.length + 1} pages of its topic. The key points above are for all of them together. The other pages show the following; it stays there, so do not put it on this page:
${others.map(other => `PAGE ${other.number} OF THE TOPIC\n${other.text}`).join('\n')}`;

// A page that holds only decoration is written again, never narrated.
exports.findOrnamentOnlyPages = function findOrnamentOnlyPages(content) {
  const pages = [content, ...(content?.continuationSlides || [])];
  return pages.flatMap((page, index) => {
    if (!Array.isArray(page?.elements)) return [];
    const elements = page.elements;
    const title = elements.find(e => e.type === 'text' && e.top <= 130 &&
      [...String(e.content || '').matchAll(/font-size\s*:\s*([\d.]+)px/gi)].some(m => Number(m[1]) >= 28));
    if (!title) return [];
    const body = elements.filter(e => e !== title);
    const ornamentsOnly = body.length === 0 || body.every(e =>
      e.type === 'shape' && !e.text?.content && !e.groupId &&
      ((e.width > 0 && e.width <= 6) || (e.height > 0 && e.height <= 6)));
    return ornamentsOnly ? [index + 1] : [];
  });
};
