import { useEffect, useState } from 'react'
import { townNear } from '../api/client'

const known = new Map<string, string | null>()
const keyOf = (lat: number, lon: number) => `${lat.toFixed(2)},${lon.toFixed(2)}`

export function useTowns(points: { lat: number; lon: number }[]): (lat: number, lon: number) => string | null {
  const [, setVersion] = useState(0)
  const wanted = points.map((p) => keyOf(p.lat, p.lon)).join('|')

  useEffect(() => {
    const todo = [...new Set(wanted ? wanted.split('|') : [])].filter((k) => !known.has(k))
    if (!todo.length) return
    const ctrl = new AbortController()
    let next = 0
    const worker = async () => {
      while (next < todo.length && !ctrl.signal.aborted) {
        const k = todo[next++]
        const [lat, lon] = k.split(',').map(Number)
        try {
          known.set(k, await townNear(lat, lon, ctrl.signal))
        } catch {
          if (ctrl.signal.aborted) return
          known.set(k, null)
        }
        setVersion((v) => v + 1)
      }
    }
    void Promise.all([worker(), worker()])
    return () => ctrl.abort()
  }, [wanted])

  return (lat, lon) => known.get(keyOf(lat, lon)) ?? null
}
