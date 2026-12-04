import { Label, RadioButton, RadioField, RadioGroup, SelectionIndicator } from 'react-aria-components'

export function Spinner({ className }: { className?: string }) {
  return <span className={className ? `spinner ${className}` : 'spinner'} aria-hidden />
}

interface SegmentedProps<T extends string | number> {
  label?: string
  ariaLabel?: string
  value: T
  options: readonly { value: T; label: string; hint?: string }[]
  onChange: (v: T) => void
  size?: 'small'
}

export function Segmented<T extends string | number>({ label, ariaLabel, value, options, onChange, size }: SegmentedProps<T>) {
  return (
    <RadioGroup
      className={size === 'small' ? 'seg seg-small' : 'seg'}
      orientation="horizontal"
      value={String(value)}
      onChange={(v) => {
        const hit = options.find((o) => String(o.value) === v)
        if (hit) onChange(hit.value)
      }}
      aria-label={label ? undefined : ariaLabel}
    >
      {label && <Label className="field-label">{label}</Label>}
      <div className="seg-track" style={{ '--n': options.length } as React.CSSProperties}>
        {options.map((o) => (
          <RadioField key={String(o.value)} value={String(o.value)} className="seg-field" aria-description={o.hint}>
            <RadioButton className="seg-option">
              <SelectionIndicator className="seg-indicator" />
              <span className="seg-text">{o.label}</span>
            </RadioButton>
          </RadioField>
        ))}
      </div>
    </RadioGroup>
  )
}
