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
