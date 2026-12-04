import { useId, useState } from 'react'
import { Input, Label, NumberField, Switch as AriaSwitch, Text } from 'react-aria-components'
import type { AddonId, AddonInfo, AddonsRequest, HosSettings } from '../api/types'
import { DEFAULT_HOS, enabledAddons } from '../lib/share'
import { Segmented } from './ui'

interface Props {
  offered: AddonInfo[]
  value: AddonsRequest
  onChange: (next: AddonsRequest) => void
  errors?: Record<string, string>
}

const COPY: Record<AddonId, { title: string; body: string }> = {
  hos: {
    title: 'Driving-hour limits',
    body: 'Adds the 30-minute breaks and 10-hour rests US rules require',
  },
  parking: {
    title: 'Truck parking at stops',
    body: 'Truck stops, truck parking and rest areas you can reach before each stop',
  },
  departure_window: {
    title: 'Best time to leave',
    body: '',
  },
  night: {
    title: 'Night driving',
    body: '',
  },
}

function Hours({
  id,
  label,
  value,
  max,
  error,
  onChange,
}: {
  id: string
  label: string
  value: number
  max: number
  error?: string
  onChange: (v: number) => void
}) {
  return (
    <NumberField
      id={id}
      className="hos-field"
      value={value}
      minValue={0}
      maxValue={max}
      step={0.25}
      formatOptions={{ maximumFractionDigits: 2 }}
      isInvalid={!!error}
      onChange={(v) => onChange(Number.isNaN(v) ? 0 : v)}
    >
      <Label className="field-label small">{label}</Label>
      <div className="suffixed">
        <Input className="input small" />
        <span aria-hidden>h</span>
      </div>
      {error && (
        <Text slot="errorMessage" className="field-error">
          {error}
        </Text>
      )}
    </NumberField>
  )
}

export function AddonsPanel({ offered, value, onChange, errors = {} }: Props) {
  const uid = useId()
  const on = enabledAddons(value)
  const [openPick, setOpen] = useState(on.length > 0)
  const open = openPick || Object.keys(errors).length > 0
  if (!offered.length) return null
  const ids = new Set(offered.map((a) => a.id))
  const hos: HosSettings = { ...DEFAULT_HOS, ...value.hos }

  const toggle = (id: AddonId) => {
    const next: AddonsRequest = { ...value }
    if (value[id]?.enabled) {
      delete next[id]
      if (id === 'hos') delete next.parking
    } else {
      next[id] = id === 'hos' ? { enabled: true, ...hos } : { enabled: true }
    }
    onChange(next)
  }
  const setHos = (patch: Partial<HosSettings>) => onChange({ ...value, hos: { enabled: true, ...hos, ...patch } })

  return (
    <div className={`addons${open ? ' open' : ''}`}>
      <button type="button" className="addons-toggle" aria-expanded={open} aria-controls={`${uid}-list`} onClick={() => setOpen(!open)}>
        <span>Add-ons</span>
        <span className="addons-count">{on.length ? `${on.length} on` : 'Off'}</span>
        <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden>
          <path d="M3 4.5l3 3 3-3" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      </button>
      <div className="addons-body" id={`${uid}-list`} inert={!open}>
        <ul className="addon-list">
          {(['hos', 'parking', 'departure_window', 'night'] as AddonId[])
            .filter((id) => ids.has(id))
            .map((id) => {
              const needsHos = id === 'parking' && !value.hos?.enabled
              const isOn = !!value[id]?.enabled
              return (
                <li key={id} className={isOn ? 'on' : undefined}>
                  <AriaSwitch className="addon-row" isSelected={isOn} isDisabled={needsHos && !isOn} onChange={() => toggle(id)}>
                    <span className="addon-text">
                      <span className="addon-title">{COPY[id].title}</span>
                      <span className="addon-body">
                        {needsHos ? 'Turn on driving-hour limits first: parking is found for each stop.' : COPY[id].body}
                      </span>
                    </span>
                    <span className="switch-track" aria-hidden>
                      <span className="switch-thumb" />
                    </span>
                  </AriaSwitch>
                  {id === 'hos' && isOn && (
                    <div className="hos-settings">
                      <div className="hos-grid">
                        <Hours id={`${uid}-d`} label="Driven today" value={hos.driven_today_h} max={11} error={errors.driven_today_h} onChange={(v) => setHos({ driven_today_h: v })} />
                        <Hours id={`${uid}-w`} label="On duty today" value={hos.window_used_h} max={14} error={errors.window_used_h} onChange={(v) => setHos({ window_used_h: v })} />
                        <Hours id={`${uid}-b`} label="Driven since a break" value={hos.since_break_h} max={8} error={errors.since_break_h} onChange={(v) => setHos({ since_break_h: v })} />
                        <Hours id={`${uid}-c`} label="Used this cycle" value={hos.cycle_used_h} max={hos.cycle === '60_7' ? 60 : 70} error={errors.cycle_used_h} onChange={(v) => setHos({ cycle_used_h: v })} />
                      </div>
                      <div className="hos-choices">
                        <Segmented
                          size="small"
                          ariaLabel="Duty cycle"
                          value={hos.cycle}
                          options={[
                            { value: '70_8', label: '70 h / 8 days' },
                            { value: '60_7', label: '60 h / 7 days' },
                          ]}
                          onChange={(c) => setHos({ cycle: c })}
                        />
                        <Segmented
                          size="small"
                          ariaLabel="When to stop"
                          value={hos.placement}
                          options={[
                            { value: 'weather', label: 'Stop to dodge weather', hint: 'Stop up to 3 hours early when that keeps you off the road in bad weather' },
                            { value: 'latest', label: 'Stop at the limit', hint: 'Stop only when a limit is reached' },
                          ]}
                          onChange={(p) => setHos({ placement: p })}
                        />
                      </div>
                    </div>
                  )}
                </li>
              )
            })}
        </ul>
      </div>
    </div>
  )
}
