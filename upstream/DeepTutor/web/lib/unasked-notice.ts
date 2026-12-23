// A line about something that happened on its own (ADR 0041). The learner may
// look at another program at that moment, or have DeepSteam in the tray: the
// desktop shell tells them there, and the page keeps the line until it is seen.
import { notify } from './notifications'

const READING_TIME_MS = 12_000

/** `unless` is asked when the line would appear on the page: does the page show
 *  the news already? */
export function tellWhenSeen(text: string, { unless }: { unless?: () => boolean } = {}): void {
  const show = () => {
    if (!unless?.()) notify(text, { durationMs: READING_TIME_MS })
  }
  // The shell knows whether its window is in front, and stays quiet if it is.
  void window.deepsteamDesktop?.learnerNotice?.({ title: 'DeepSteam', text })?.catch(() => undefined)
  if (!document.hidden) {
    show()
    return
  }
  const seen = () => {
    if (document.hidden) return
    document.removeEventListener('visibilitychange', seen)
    show()
  }
  document.addEventListener('visibilitychange', seen)
}
