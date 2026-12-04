import type { Checkpoint } from '../api/types'
import { formatMiles } from '../lib/format'
import { riskColor, riskLabel } from '../lib/risk'
import { stretchStart } from '../lib/timeline'

interface Props {
  checkpoints: Checkpoint[]
  distanceMi: number
}

export function RiskStrip({ checkpoints, distanceMi }: Props) {
  const owning = checkpoints.filter((c) => c.owned_mi > 0)
  const runs: { start: number; miles: number; risk: Checkpoint['risk'] }[] = []
  for (const c of owning) {
    const last = runs[runs.length - 1]
    if (last && last.risk === c.risk) last.miles += c.owned_mi
    else runs.push({ start: stretchStart(c), miles: c.owned_mi, risk: c.risk })
  }
  const label = runs
    .filter((r) => r.risk !== 'low')
    .map((r) => `${riskLabel(r.risk)} from mile ${Math.round(r.start)} to ${Math.round(r.start + r.miles)}`)
    .join('; ')

  return (
    <span className="strip" role="img" aria-label={label ? `Along the route: ${label}.` : 'Low risk along the whole route.'}>
      <span className="strip-bar">
        {runs.map((r, i) => (
          <span
            key={i}
            className={r.risk ? undefined : 'unknown'}
            style={{ flexGrow: r.miles / distanceMi, background: r.risk ? riskColor(r.risk) : undefined }}
          />
        ))}
      </span>
      <span className="strip-ends" aria-hidden>
        <span>Start</span>
        <span>{formatMiles(distanceMi)}</span>
      </span>
    </span>
  )
}
