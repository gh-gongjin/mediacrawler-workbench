import type { Config } from 'tailwindcss'

const config: Config = {
  darkMode: ['class'],
  content: [
    './index.html',
    './src/**/*.{js,ts,jsx,tsx}',
  ],
  theme: {
    extend: {
      colors: {
        app: {
          bg: 'rgb(var(--app-bg) / <alpha-value>)',
          surface: 'rgb(var(--app-surface) / <alpha-value>)',
          'surface-2': 'rgb(var(--app-surface-2) / <alpha-value>)',
          'surface-3': 'rgb(var(--app-surface-3) / <alpha-value>)',
        },
        ink: {
          DEFAULT: 'rgb(var(--app-ink) / <alpha-value>)',
          secondary: 'rgb(var(--app-ink-2) / <alpha-value>)',
          muted: 'rgb(var(--app-ink-3) / <alpha-value>)',
          faint: 'rgb(var(--app-ink-4) / <alpha-value>)',
        },
        line: {
          DEFAULT: 'rgb(var(--app-line) / <alpha-value>)',
          strong: 'rgb(var(--app-line-strong) / <alpha-value>)',
        },
        good: {
          DEFAULT: 'rgb(var(--app-good) / <alpha-value>)',
          soft: 'rgb(var(--app-good-soft) / <alpha-value>)',
        },
        warn: {
          DEFAULT: 'rgb(var(--app-warn) / <alpha-value>)',
          soft: 'rgb(var(--app-warn-soft) / <alpha-value>)',
        },
        bad: {
          DEFAULT: 'rgb(var(--app-bad) / <alpha-value>)',
          soft: 'rgb(var(--app-bad-soft) / <alpha-value>)',
        },
        unread: {
          DEFAULT: 'rgb(var(--app-unread) / <alpha-value>)',
          soft: 'rgb(var(--app-unread-soft) / <alpha-value>)',
          line: 'rgb(var(--app-unread-line) / <alpha-value>)',
        },
        info: {
          DEFAULT: 'rgb(var(--app-info) / <alpha-value>)',
          soft: 'rgb(var(--app-info-soft) / <alpha-value>)',
        },
        border: 'hsl(var(--border))',
        input: 'hsl(var(--input))',
        ring: 'hsl(var(--ring))',
        background: 'hsl(var(--background))',
        foreground: 'hsl(var(--foreground))',
        primary: {
          DEFAULT: 'hsl(var(--primary))',
          foreground: 'hsl(var(--primary-foreground))',
        },
        secondary: {
          DEFAULT: 'hsl(var(--secondary))',
          foreground: 'hsl(var(--secondary-foreground))',
        },
        destructive: {
          DEFAULT: 'hsl(var(--destructive))',
          foreground: 'hsl(var(--destructive-foreground))',
        },
        muted: {
          DEFAULT: 'hsl(var(--muted))',
          foreground: 'hsl(var(--muted-foreground))',
        },
        accent: {
          DEFAULT: 'hsl(var(--accent))',
          foreground: 'hsl(var(--accent-foreground))',
        },
        popover: {
          DEFAULT: 'hsl(var(--popover))',
          foreground: 'hsl(var(--popover-foreground))',
        },
        card: {
          DEFAULT: 'hsl(var(--card))',
          foreground: 'hsl(var(--card-foreground))',
        },
      },
      fontFamily: {
        sans: ['Inter', 'SF Pro Text', 'PingFang SC', 'Microsoft YaHei', 'system-ui', 'sans-serif'],
        mono: ['JetBrains Mono', 'SFMono-Regular', 'Consolas', 'Liberation Mono', 'monospace'],
      },
      boxShadow: {
        card: '0 1px 2px rgb(20 20 18 / 0.04)',
        pop: '0 12px 32px -8px rgb(20 20 18 / 0.18), 0 2px 6px rgb(20 20 18 / 0.06)',
      },
      animation: {
        'fade-in': 'fadeIn 0.16s ease-out both',
        'slide-up': 'slideUp 0.22s ease-out both',
        'pulse-soft': 'pulseSoft 2s ease-in-out infinite',
        'accordion-down': 'accordion-down 0.2s ease-out',
        'accordion-up': 'accordion-up 0.2s ease-out',
      },
      keyframes: {
        fadeIn: {
          from: { opacity: '0' },
          to: { opacity: '1' },
        },
        slideUp: {
          from: { opacity: '0', transform: 'translateY(6px)' },
          to: { opacity: '1', transform: 'translateY(0)' },
        },
        pulseSoft: {
          '0%, 100%': { opacity: '1' },
          '50%': { opacity: '0.45' },
        },
        'accordion-down': {
          from: { height: '0' },
          to: { height: 'var(--radix-accordion-content-height)' },
        },
        'accordion-up': {
          from: { height: 'var(--radix-accordion-content-height)' },
          to: { height: '0' },
        },
      },
      borderRadius: {
        lg: 'var(--radius)',
        md: 'calc(var(--radius) - 2px)',
        sm: 'calc(var(--radius) - 4px)',
      },
    },
  },
  plugins: [require('tailwindcss-animate')],
}

export default config
