/** @type {import('tailwindcss').Config} */
/**
 * Theme colours live in CSS variables that hold whole colour values (`#f1ede2`,
 * and `rgba(255,255,255,0.06)` in the glass theme) rather than channel
 * triplets. Tailwind cannot fold an opacity modifier into such a value, so it
 * dropped the declaration entirely: `bg-muted/70` and every
 * `bg-[var(--muted)]/70` in the tree emitted no rule at all, which is why
 * dialogs had no scrim and rows no hover state.
 *
 * `color-mix` gives the modifier somewhere to land. At full opacity it
 * resolves to the variable untouched, so existing utilities keep their exact
 * colour, and it composes correctly with the variables that already carry an
 * alpha of their own.
 */
const alpha = name => `color-mix(in srgb, var(${name}) calc(<alpha-value> * 100%), transparent)`

const THEME_COLOURS = [
  '--border', '--input', '--ring', '--background', '--foreground',
  '--primary', '--primary-foreground', '--secondary', '--secondary-foreground',
  '--destructive', '--destructive-foreground', '--muted', '--muted-foreground',
  '--accent', '--accent-foreground', '--popover', '--popover-foreground', '--card', '--card-foreground',
  '--success', '--success-foreground', '--success-surface',
  '--warning', '--warning-foreground', '--warning-surface',
  '--info', '--info-foreground', '--info-surface',
]
// Tailwind looks a colour up by the text in the class, brackets included, so
// the arbitrary form gets the same treatment as the named one.
const byVariable = Object.fromEntries(THEME_COLOURS.map(name => [`[var(${name})]`, alpha(name)]))
// Secondary text is already as light as small print can be. The fainter tints
// written for it were never on screen, and at 50% nobody could read them.
const MUTED_TEXT = 'color-mix(in srgb, var(--muted-foreground) calc(max(<alpha-value>, 0.8) * 100%), transparent)'
// Every whole percent: `/8` and `/12` are not on Tailwind's own scale.
const percents = Object.fromEntries(Array.from({ length: 101 }, (_, i) => [i, String(i / 100)]))

module.exports = {
  // `dark:` also applies on the night sidebar of the light Moonlit River theme
  // (app/scenic-themes.css). `:where` keeps the specificity `.dark` alone had.
  darkMode: ['variant', '&:is(.dark *, :where(.theme-snow [data-app-sidebar]) *)'],
  content: [
    './pages/**/*.{js,ts,jsx,tsx,mdx}',
    './components/**/*.{js,ts,jsx,tsx,mdx}',
    './features/**/*.{js,ts,jsx,tsx,mdx}',
    './shared/**/*.{js,ts,jsx,tsx,mdx}',
    './app/**/*.{js,ts,jsx,tsx,mdx}',
    // Classes named outside a component count too: without these folders the
    // reader's bullets and tables and the file icons' colours had no rule.
    './context/**/*.{js,ts,jsx,tsx,mdx}',
    './hooks/**/*.{js,ts,jsx,tsx,mdx}',
    './i18n/**/*.{js,ts,jsx,tsx,mdx}',
    './lib/**/*.{js,ts,jsx,tsx,mdx}',
  ],
  theme: {
    extend: {
      // Bare `transition-*` utilities share the app's motion tokens
      // (app/globals.css) instead of Tailwind's own 150ms curve.
      transitionDuration: { DEFAULT: 'var(--motion-fast)' },
      transitionTimingFunction: { DEFAULT: 'var(--motion-ease)' },
      // `scale` carries the press motion (app/interaction-motion.css), so the
      // utilities controls use must not switch its transition off.
      transitionProperty: {
        colors: 'color, background-color, border-color, text-decoration-color, fill, stroke, scale',
        opacity: 'opacity, scale',
        shadow: 'box-shadow, scale',
        transform: 'transform, scale',
        DEFAULT:
          'color, background-color, border-color, text-decoration-color, fill, stroke, opacity, box-shadow, transform, scale, translate, filter, backdrop-filter',
      },
      fontFamily: {
        // Geist and Lora are Latin-only. Without an explicit CJK face after
        // them, Chinese fell through to the browser's generic `serif`/`sans`,
        // which differs per machine and per OS — a serif heading rendered its
        // Latin in Lora and its Chinese in whatever the browser happened to
        // pick. Naming the CJK faces makes both scripts deterministic and
        // pairs a Latin serif with a proper 宋体 rather than a stray fallback.
        sans: [
          'var(--font-sans)',
          'system-ui',
          'sans-serif',
        ],
        serif: [
          'var(--font-serif)',
          'Georgia',
          'serif',
        ],
      },
      opacity: percents,
      textColor: { '[var(--muted-foreground)]': MUTED_TEXT },
      colors: {
        ...byVariable,
        border: alpha('--border'),
        input: alpha('--input'),
        ring: alpha('--ring'),
        background: alpha('--background'),
        foreground: alpha('--foreground'),
        primary: {
          DEFAULT: alpha('--primary'),
          foreground: alpha('--primary-foreground'),
        },
        secondary: {
          DEFAULT: alpha('--secondary'),
          foreground: alpha('--secondary-foreground'),
        },
        destructive: {
          DEFAULT: alpha('--destructive'),
          foreground: alpha('--destructive-foreground'),
        },
        muted: {
          DEFAULT: alpha('--muted'),
          foreground: alpha('--muted-foreground'),
        },
        accent: {
          DEFAULT: alpha('--accent'),
          foreground: alpha('--accent-foreground'),
        },
        popover: {
          DEFAULT: alpha('--popover'),
          foreground: alpha('--popover-foreground'),
        },
        card: {
          DEFAULT: alpha('--card'),
          foreground: alpha('--card-foreground'),
        },
        success: {
          DEFAULT: alpha('--success'),
          foreground: alpha('--success-foreground'),
          surface: alpha('--success-surface'),
        },
        warning: {
          DEFAULT: alpha('--warning'),
          foreground: alpha('--warning-foreground'),
          surface: alpha('--warning-surface'),
        },
        info: {
          DEFAULT: alpha('--info'),
          foreground: alpha('--info-foreground'),
          surface: alpha('--info-surface'),
        },
      },
      backgroundImage: {
        'gradient-radial': 'radial-gradient(var(--tw-gradient-stops))',
        'gradient-conic': 'conic-gradient(from 180deg at 50% 50%, var(--tw-gradient-stops))',
      },
    },
  },
  plugins: [],
}
