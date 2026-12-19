import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react"
import { toast } from "sonner"
import { api, type Voice } from "@/lib/api"

type Ctx = {
  voices: Voice[]
  loading: boolean
  refresh: () => Promise<void>
  remove: (id: string) => Promise<void>
}
const VoicesContext = createContext<Ctx | null>(null)

export function VoicesProvider({ children }: { children: React.ReactNode }) {
  const [voices, setVoices] = useState<Voice[]>([])
  const [loading, setLoading] = useState(true)

  const refresh = useCallback(async () => {
    try {
      const d = await api<{ voices: Voice[] }>("/v1/voices")
      setVoices(d.voices)
    } catch (e) {
      toast.error(`Could not load voices: ${e instanceof Error ? e.message : e}`)
    } finally {
      setLoading(false)
    }
  }, [])

  const remove = useCallback(async (id: string) => {
    await api(`/v1/voices/${id}`, { method: "DELETE" })
    await refresh()
  }, [refresh])

  useEffect(() => { void refresh() }, [refresh])
  const value = useMemo(() => ({ voices, loading, refresh, remove }), [voices, loading, refresh, remove])
  return <VoicesContext.Provider value={value}>{children}</VoicesContext.Provider>
}

export function useVoices() {
  const ctx = useContext(VoicesContext)
  if (!ctx) throw new Error("useVoices must be used inside VoicesProvider")
  return ctx
}
