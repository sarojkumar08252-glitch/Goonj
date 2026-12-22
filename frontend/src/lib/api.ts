export type Voice = {
  voice_id: string
  name: string
  type: "design" | "clone" | "finetuned"
  control: string
  has_transcript: boolean
  category: string
  description?: string | null
  lora?: string | null
}

// Public address other apps should call (the UI itself reaches the API through its own /v1 proxy).
export const API_PUBLIC = `${window.location.protocol}//${window.location.hostname}:8809`

/** Seconds since 1970 (what the server sends) -> date and time in the viewer's own timezone. */
export function fmtTime(epoch: number | null | undefined): string {
  return epoch ? new Date(epoch * 1000).toLocaleString([], { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—"
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init)
  if (!res.ok) {
    let msg = `Request failed (${res.status})`
    try {
      const d = await res.json()
      msg = d?.detail?.message ?? (typeof d?.detail === "string" ? d.detail : JSON.stringify(d?.detail ?? d))
    } catch { /* not json */ }
    throw new Error(msg)
  }
  return res.json() as Promise<T>
}
