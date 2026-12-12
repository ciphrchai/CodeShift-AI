/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        surface: '#F9FAFB',
        edge: '#E5E7EB',
        'edge-hover': '#D1D5DB',
        ink: '#111827',
        'ink-2': '#4B5563',
        muted: '#6B7280',
        neutral: {
          bg: '#F3F4F6',
          text: '#374151',
        },
        pass: {
          bg: '#ECFDF5',
          border: '#A7F3D0',
          text: '#065F46',
        },
        fail: {
          bg: '#FEF2F2',
          border: '#FECACA',
          text: '#991B1B',
        },
        warn: {
          bg: '#FFFBEB',
          border: '#FDE68A',
          text: '#92400E',
        },
      },
      fontFamily: {
        sans: ['Inter', '-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'Roboto', 'sans-serif'],
        mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', 'Monaco', 'Consolas', 'monospace'],
      },
    },
  },
  plugins: [],
}
