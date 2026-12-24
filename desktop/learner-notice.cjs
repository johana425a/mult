'use strict';
// Something happened on its own, such as a due task, while the learner looks at
// another program or DeepSteam waits in the tray. The page cannot be seen then,
// so Windows shows the line (ADR 0041). The tray's own message is used, because
// Electron's `Notification` needs a Start menu entry that carries an
// AppUserModelID, which a portable copy does not have.

// Windows takes no more than this (NOTIFYICONDATA). A longer text ends in "…".
const TITLE_LENGTH = 63;
const TEXT_LENGTH = 255;

function fit(value, length) {
  const text = typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : '';
  return text.length > length ? text.slice(0, length - 1).replace(/[\uD800-\uDBFF]$/, '') + '…' : text;
}

/** Returns a function that shows one line and says whether it was needed. */
function createLearnerNotice({ getWindow, getTray }) {
  return (message) => {
    const window = getWindow();
    const content = fit(message?.text, TEXT_LENGTH);
    if (!content || !window || window.isDestroyed()) return false;
    if (window.isVisible() && !window.isMinimized() && window.isFocused()) return false;
    // The taskbar button blinks until the window is in front. In the tray there is none.
    if (window.isVisible()) window.flashFrame(true);
    const tray = getTray();
    if (typeof tray?.displayBalloon === 'function') {
      tray.displayBalloon({ iconType: 'info', title: fit(message.title, TITLE_LENGTH) || 'DeepSteam', content });
    }
    return true;
  };
}

module.exports = { createLearnerNotice, TITLE_LENGTH, TEXT_LENGTH };
