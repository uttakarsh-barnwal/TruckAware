import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { useGeocode } from '../api/hooks'
import type { LocationPoint } from '../api/types'

interface LocationAutocompleteProps {
  id: string
  label: string
  placeholder: string
  value: LocationPoint | null
  inputText: string
  error?: string
  onInputChange: (text: string) => void
  onSelect: (location: LocationPoint) => void
}

export function LocationAutocomplete({
  id,
  label,
  placeholder,
  value,
  inputText,
  error,
  onInputChange,
  onSelect,
}: LocationAutocompleteProps) {
  const listboxId = useId()
  const containerRef = useRef<HTMLDivElement>(null)
  const [debouncedQuery, setDebouncedQuery] = useState(inputText)
  const [isOpen, setIsOpen] = useState(false)
  const [activeIndex, setActiveIndex] = useState(-1)

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(inputText)
    }, 300)
    return () => window.clearTimeout(timer)
  }, [inputText])

  useEffect(() => {
    function handleOutsideClick(event: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setIsOpen(false)
      }
    }
    document.addEventListener('mousedown', handleOutsideClick)
    return () => document.removeEventListener('mousedown', handleOutsideClick)
  }, [])

  const shouldQuery = debouncedQuery.trim().length >= 3 && value?.label !== debouncedQuery
  const { data: suggestions = [], isFetching, isError } = useGeocode(
    shouldQuery ? debouncedQuery : '',
  )

  const showDropdown = isOpen && inputText.trim().length >= 3 && value?.label !== inputText

  function chooseSuggestion(item: LocationPoint) {
    onSelect(item)
    setIsOpen(false)
    setActiveIndex(-1)
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (!showDropdown || suggestions.length === 0) {
      if (event.key === 'Escape') {
        setIsOpen(false)
      }
      return
    }

    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActiveIndex((prev) => (prev + 1) % suggestions.length)
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex((prev) => (prev <= 0 ? suggestions.length - 1 : prev - 1))
    } else if (event.key === 'Enter' && activeIndex >= 0) {
      event.preventDefault()
      const selected = suggestions[activeIndex]
      if (selected) {
        chooseSuggestion(selected)
      }
    } else if (event.key === 'Escape') {
      event.preventDefault()
      setIsOpen(false)
      setActiveIndex(-1)
    }
  }

  const activeOptionId =
    activeIndex >= 0 && suggestions[activeIndex] ? `${listboxId}-option-${activeIndex}` : undefined

  return (
    <div ref={containerRef} className="relative">
      <label htmlFor={id} className="block text-xs font-medium uppercase tracking-wide text-slate-300">
        {label}
      </label>
      <input
        id={id}
        type="text"
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={showDropdown}
        aria-controls={listboxId}
        aria-activedescendant={activeOptionId}
        aria-invalid={Boolean(error)}
        autoComplete="off"
        value={inputText}
        placeholder={placeholder}
        onFocus={() => setIsOpen(true)}
        onKeyDown={handleKeyDown}
        onChange={(e) => {
          onInputChange(e.target.value)
          setIsOpen(true)
          setActiveIndex(-1)
        }}
        className={`mt-1 w-full rounded-lg border bg-slate-950 px-3 py-2 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:ring-2 ${
          error
            ? 'border-red-500 focus:ring-red-500/40'
            : 'border-slate-700 focus:border-sky-500 focus:ring-sky-500/30'
        }`}
      />
      {error && <p className="mt-1 text-xs text-red-400">{error}</p>}

      {showDropdown && (
        <ul
          id={listboxId}
          role="listbox"
          className="absolute z-20 mt-1 max-h-56 w-full overflow-auto rounded-lg border border-slate-700 bg-slate-900 py-1 shadow-xl"
        >
          {isFetching && (
            <li className="px-3 py-2 text-xs text-slate-400">Searching locations...</li>
          )}
          {isError && (
            <li className="px-3 py-2 text-xs text-red-400">Failed to fetch suggestions.</li>
          )}
          {!isFetching && !isError && suggestions.length === 0 && (
            <li className="px-3 py-2 text-xs text-slate-400">No matching US locations found.</li>
          )}
          {!isFetching &&
            !isError &&
            suggestions.map((item, idx) => {
              const isSelected = idx === activeIndex
              return (
                <li
                  key={`${item.label}-${item.lat}-${item.lon}`}
                  id={`${listboxId}-option-${idx}`}
                  role="option"
                  aria-selected={isSelected}
                  onMouseDown={(e) => {
                    e.preventDefault()
                    chooseSuggestion(item)
                  }}
                  onMouseEnter={() => setActiveIndex(idx)}
                  className={`cursor-pointer px-3 py-2 text-sm ${
                    isSelected
                      ? 'bg-sky-600 text-white'
                      : 'text-slate-200 hover:bg-slate-800'
                  }`}
                >
                  {item.label}
                </li>
              )
            })}
        </ul>
      )}
    </div>
  )
}
