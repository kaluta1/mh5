'use client'

import { useCallback } from 'react'
import { useLanguage } from '@/contexts/language-context'

/** Advertising texts from the translation files (`advertise.*` in lib/translations/en.json), with
 * `{name}` placeholders. A missing key shows the key itself, so a gap is visible instead of blank. */
export function useAdText() {
  const { t } = useLanguage()
  return useCallback((key: string, vars?: Record<string, string | number | null | undefined>) => {
    const raw = t(`advertise.${key}`) || key
    if (!vars) return raw
    return raw.replace(/\{(\w+)\}/g, (m, k) => (vars[k] === undefined || vars[k] === null ? m : String(vars[k])))
  }, [t])
}

export type AdText = ReturnType<typeof useAdText>
