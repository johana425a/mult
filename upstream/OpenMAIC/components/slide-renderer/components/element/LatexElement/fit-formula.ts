interface FormulaFonts {
  ready: Promise<unknown>;
  addEventListener?(type: 'loadingdone', listener: () => void): void;
  removeEventListener?(type: 'loadingdone', listener: () => void): void;
}

/**
 * Scale a formula to its box. KaTeX's letters arrive after the first drawing and are wider than the
 * stand-in letters, so the formula is measured again when they are there. Without that the first
 * formula of a lesson lost its last letters. Returns the end of the watch.
 */
export function fitFormula(
  formula: { scrollWidth: number; scrollHeight: number },
  box: { width: number; height: number },
  show: (scale: number) => void,
  fonts: FormulaFonts | undefined,
): () => void {
  let shown = true;
  const measure = () => {
    const { scrollWidth, scrollHeight } = formula;
    if (shown && scrollWidth > 0 && scrollHeight > 0) {
      show(Math.min(box.width / scrollWidth, box.height / scrollHeight));
    }
  };
  measure();
  fonts?.ready.then(measure, () => {});
  fonts?.addEventListener?.('loadingdone', measure);
  return () => {
    shown = false;
    fonts?.removeEventListener?.('loadingdone', measure);
  };
}
