'use strict';

// Electron shows nothing on a right click. These are the entries every Windows
// program has for text, plus the two ways to copy what a page shows. A page
// that draws a menu of its own cancels the event, so it never gets both.
function editMenuItems(params, words, actions) {
  const can = params.editFlags || {};
  const items = [];
  if (params.isEditable) {
    items.push({ role: 'cut', label: words.editCut, enabled: Boolean(can.canCut) },
      { role: 'copy', label: words.editCopy, enabled: Boolean(can.canCopy) },
      { role: 'paste', label: words.editPaste, enabled: Boolean(can.canPaste) },
      { type: 'separator' },
      { role: 'selectAll', label: words.editSelectAll, enabled: Boolean(can.canSelectAll) });
  } else if (String(params.selectionText || '').trim()) {
    items.push({ role: 'copy', label: words.editCopy });
  }
  if (params.mediaType === 'image' && params.hasImageContents) items.push({ label: words.editCopyImage, click: actions.copyImage });
  if (actions.isExternalPage(params.linkURL)) items.push({ label: words.editCopyLink, click: actions.copyLink });
  return items;
}

function attachEditMenu(window, { Menu, clipboard, isExternalPage, words }) {
  if (!Menu) return;
  const contents = window.webContents;
  contents.on('context-menu', (_event, params) => {
    const items = editMenuItems(params, words(), {
      isExternalPage,
      copyImage: () => { if (!contents.isDestroyed()) contents.copyImageAt(params.x, params.y); },
      copyLink: () => clipboard.writeText(params.linkURL),
    });
    if (items.length) Menu.buildFromTemplate(items).popup({ window });
  });
}

module.exports = { attachEditMenu, editMenuItems };
