import { ProgressBar } from 'react-aria-components'

export function BusyBar({ label, className }: { label: string; className?: string }) {
  return (
    <ProgressBar isIndeterminate aria-label={label} className={className ? `busy-bar ${className}` : 'busy-bar'}>
      <span className="busy-bar-fill" />
    </ProgressBar>
  )
}

export function PlanningSkeleton({ from, to }: { from: string; to: string }) {
  return (
    <section className="results planning" aria-busy="true" aria-labelledby="planning-title">
      <div className="verdict">
        <BusyBar label="Planning routes" />
        <h2 id="planning-title" className="planning-title">
          Planning {from} to {to}
        </h2>
        <p className="planning-note">Finding three routes, then the forecast for when you’d reach each stretch of them.</p>
      </div>
      <div className="route-list" aria-hidden>
        {[0, 1, 2].map((i) => (
          <div key={i} className="route-card sk-card" style={{ '--i': i } as React.CSSProperties}>
            <span className="sk sk-name" />
            <span className="sk-row">
              <span className="sk sk-fact" />
              <span className="sk sk-fact" />
              <span className="sk sk-fact" />
            </span>
            <span className="sk sk-strip" />
          </div>
        ))}
      </div>
    </section>
  )
}
