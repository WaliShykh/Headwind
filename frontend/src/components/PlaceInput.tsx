import { useEffect, useRef, useState } from 'react'
import { ComboBox, Input, Label, ListBox, ListBoxItem, Popover, Text, type Key } from 'react-aria-components'
import { isAbort, searchPlaces } from '../api/client'
import type { Place, PlaceSuggestion } from '../api/types'
import { Spinner } from './ui'

interface Props {
  label: string
  placeholder: string
  value: Place | null
  onChange: (place: Place | null) => void
  error?: string
  end: 'origin' | 'destination'
}

const MIN_CHARS = 3
const DEBOUNCE_MS = 250

type Item = PlaceSuggestion & { id: string }

export function PlaceInput({ label, placeholder, value, onChange, error, end }: Props) {
  const [text, setText] = useState(value?.label ?? '')
  const [items, setItems] = useState<Item[]>([])
  const [selectedKey, setSelectedKey] = useState<Key | null>(null)
  const [status, setStatus] = useState<'idle' | 'loading' | 'empty' | 'error'>('idle')
  const abortRef = useRef<AbortController | null>(null)
  const timerRef = useRef<number | undefined>(undefined)

  const [seenValue, setSeenValue] = useState(value)
  const [clearedByTyping, setClearedByTyping] = useState(false)
  if (value !== seenValue) {
    setSeenValue(value)
    setSelectedKey(null)
    if (value) setText(value.label)
    else if (!clearedByTyping) setText('')
    setClearedByTyping(false)
  }

  useEffect(
    () => () => {
      abortRef.current?.abort()
      window.clearTimeout(timerRef.current)
    },
    [],
  )

  function search(q: string) {
    window.clearTimeout(timerRef.current)
    abortRef.current?.abort()
    if (q.trim().length < MIN_CHARS) {
      setItems([])
      setStatus('idle')
      return
    }
    setStatus('loading')
    timerRef.current = window.setTimeout(async () => {
      const ctrl = new AbortController()
      abortRef.current = ctrl
      try {
        const r = await searchPlaces(q.trim(), ctrl.signal)
        setItems(r.map((s, i) => ({ ...s, id: `${i}:${s.lat},${s.lon}` })))
        setStatus(r.length ? 'idle' : 'empty')
      } catch (err) {
        if (isAbort(err)) return
        setItems([])
        setStatus('error')
      }
    }, DEBOUNCE_MS)
  }

  return (
    <ComboBox
      className="field place"
      items={items}
      inputValue={text}
      selectedKey={selectedKey}
      onInputChange={(t) => {
        if (t === text) return
        setText(t)
        setSelectedKey(null)
        if (value) {
          setClearedByTyping(true)
          onChange(null)
        }
        search(t)
      }}
      onSelectionChange={(key) => {
        if (key == null) return setSelectedKey(null)
        const s = items.find((it) => it.id === key)
        if (!s) return
        const place = { label: s.label, lat: s.lat, lon: s.lon }
        setSelectedKey(key)
        setText(s.label)
        setSeenValue(place)
        onChange(place)
      }}
      menuTrigger="input"
      allowsCustomValue
      allowsEmptyCollection={status !== 'idle'}
      isInvalid={!!error}
    >
      <Label className="field-label">{label}</Label>
      <div className={`place-box${value ? ' is-set' : ''}`}>
        <span className={`end-mark ${end}`} aria-hidden />
        <Input className="input" placeholder={placeholder} spellCheck={false} />
        {status === 'loading' && <Spinner className="in-field" />}
      </div>
      {error && (
        <Text slot="errorMessage" className="field-error">
          {error}
        </Text>
      )}
      <Popover className="pop suggest-pop" offset={6} placement="bottom start">
        <ListBox<Item>
          className="suggestions"
          renderEmptyState={() =>
            status === 'loading' ? (
              <p className="s-note s-searching">
                <Spinner /> Searching places…
              </p>
            ) : (
              <p className="s-note">
                {status === 'error' ? 'Place search is unavailable. Try again in a moment.' : `No places match “${text.trim()}”.`}
              </p>
            )
          }
        >
          {(s) => (
            <ListBoxItem id={s.id} textValue={s.label} className="suggestion">
              <span className="s-name">{s.name}</span>
              {s.context && <span className="s-context">{s.context}</span>}
            </ListBoxItem>
          )}
        </ListBox>
      </Popover>
    </ComboBox>
  )
}
