import type { Driver, RiskSlug } from '../api/types'

export const LEVELS: RiskSlug[] = ['low', 'moderate', 'high', 'severe', 'no_travel']

export const NIGHT = '#1d2948'

export const RISK_COLOR: Record<RiskSlug, string> = {
  low: '#2F9E6E',
  moderate: '#DFA126',
  high: '#E36A2C',
  severe: '#CC3636',
  no_travel: '#6E1F57',
}
export const UNKNOWN_COLOR = '#A7B1BA'

export const RISK_LABEL: Record<RiskSlug, string> = {
  low: 'Low',
  moderate: 'Moderate',
  high: 'High',
  severe: 'Severe',
  no_travel: 'No travel',
}

export function riskColor(level: RiskSlug | null): string {
  return level ? RISK_COLOR[level] : UNKNOWN_COLOR
}

export function riskLabel(level: RiskSlug | null): string {
  return level ? RISK_LABEL[level] : 'Unknown'
}

const RULE_TEXT: Record<string, string> = {
  wind_45_54_over_30000: 'Wind 45–54 mph with a load over 30,000 lb',
  wind_35_44_over_40000: 'Wind 35–44 mph with a load over 40,000 lb',
}

export function describeDrivers(drivers: Driver[]): string[] {
  return drivers.map((d) => {
    const lvl = RISK_LABEL[d.level]
    switch (d.type) {
      case 'wind':
        return `Wind ${d.value} mph: ${lvl}`
      case 'rain':
        return `Rain ${d.value} in/hr: ${lvl}`
      case 'snow':
        return `Snow ${d.value} in/hr: ${lvl}`
      case 'load_rule':
        return `${RULE_TEXT[d.rule ?? ''] ?? 'Load rule'}: raised to ${lvl}`
    }
  })
}

const CAUSE_WORD: Record<Driver['type'], string> = { wind: 'wind', rain: 'rain', snow: 'snow', load_rule: 'load' }

export function causesOf(risk: RiskSlug | null, drivers: Driver[]): string[] {
  if (!risk || risk === 'low') return []
  return [...new Set(drivers.filter((d) => d.level === risk).map((d) => CAUSE_WORD[d.type]))]
}
