import type { ExpressionSpecification } from 'maplibre-gl'
import type { Checkpoint } from '../api/types'
import { NIGHT, riskColor } from '../lib/risk'
import { stretchStart } from '../lib/timeline'

const CLEAR = 'rgba(0,0,0,0)'

type Progress = (mile: number) => number

export function routeGradient(
  checkpoints: Checkpoint[],
  distanceMi: number,
  drawn = 1,
  progress: Progress = (mi) => mi / distanceMi,
): ExpressionSpecification {
  const owning = checkpoints.filter((c) => c.owned_mi > 0)
  const stops: [number, string][] = []
  if (owning.length > 0 && distanceMi > 0) {
    let last = 0
    for (const cp of owning.slice(1)) {
      const f = Math.min(1, progress(stretchStart(cp)))
      if (f <= last) continue
      stops.push([f, riskColor(cp.risk)])
      last = f
    }
  }
  const first = riskColor(owning[0]?.risk ?? checkpoints[0]?.risk ?? null)
  return stepGradient(first, stops, drawn)
}

export function nightCasing(
  checkpoints: Checkpoint[],
  distanceMi: number,
  drawn = 1,
  progress: Progress = (mi) => mi / distanceMi,
): ExpressionSpecification {
  const owning = checkpoints.filter((c) => c.owned_mi > 0)
  const tone = (c?: Checkpoint) => (c?.dark ? NIGHT : '#ffffff')
  const stops: [number, string][] = []
  let last = 0
  let prev = tone(owning[0])
  if (distanceMi > 0) {
    for (const cp of owning.slice(1)) {
      const f = Math.min(1, progress(stretchStart(cp)))
      if (f <= last || tone(cp) === prev) continue
      stops.push([f, tone(cp)])
      prev = tone(cp)
      last = f
    }
  }
  return stepGradient(tone(owning[0]), stops, drawn)
}

export function solidGradient(colour: string, drawn = 1): ExpressionSpecification {
  return stepGradient(colour, [], drawn)
}

function stepGradient(first: string, stops: [number, string][], drawn: number): ExpressionSpecification {
  const kept = drawn >= 1 ? stops : stops.filter(([f]) => f < drawn)
  if (drawn < 1) kept.push([Math.max(drawn, 1e-6), CLEAR])
  if (kept.length === 0) return ['interpolate', ['linear'], ['line-progress'], 0, first, 1, first]
  return ['step', ['line-progress'], first, ...kept.flat()] as ExpressionSpecification
}
