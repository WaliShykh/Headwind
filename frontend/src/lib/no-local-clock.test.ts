import { describe, expect, it } from 'vitest'

const sources = import.meta.glob<string>(['../**/*.{ts,tsx}', '!../**/*.test.{ts,tsx}'], {
  query: '?raw',
  import: 'default',
  eager: true,
})
const ALLOWED = new Set(['./format.ts', './tz.ts'])
const BANNED = [
  /\.get(Hours|Minutes|Date|Day|FullYear|Month)\(/,
  /\.set(Hours|Minutes)\(/,
  /toLocale(Time|Date)?String\(/,
  /DateTimeFormat\(\s*(undefined|\))/,
]

describe('no browser-local clock or locale outside the time modules', () => {
  it('reads the source files', () => {
    expect(Object.keys(sources).length).toBeGreaterThan(20)
  })

  it('finds none', () => {
    const hits: string[] = []
    for (const [path, text] of Object.entries(sources)) {
      if (ALLOWED.has(path)) continue
      text.split('\n').forEach((line, i) => {
        if (BANNED.some((re) => re.test(line))) hits.push(`${path}:${i + 1}: ${line.trim()}`)
      })
    }
    expect(hits).toEqual([])
  })
})
