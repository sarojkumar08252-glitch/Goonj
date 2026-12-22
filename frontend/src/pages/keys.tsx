import { useCallback, useEffect, useState } from "react"
import { Check, Copy, KeyRound, Loader2 } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Field } from "@/components/field"
import { api, API_PUBLIC, fmtTime } from "@/lib/api"

type Created = { api_key: string; key_id: string; name: string; email: string; note: string }
type Totals = { requests: number; fulfilled: number; characters: number; audio_seconds: number; last_request: string | null; last_epoch: number | null }
type Mine = {
  key_id: string | null; name: string; email: string | null
  windows: Record<"24h" | "7d" | "all", Totals>
  recent: { epoch: number; time: string; endpoint: string; voice_id: string | null; status: number; chars: number; audio_sec: number; latency_s: number }[]
}
const STORE = "goonj_my_key"
const n = (v: number) => v.toLocaleString()

export default function KeysPage() {
  const [name, setName] = useState("")
  const [email, setEmail] = useState("")
  const [busy, setBusy] = useState(false)
  const [created, setCreated] = useState<Created | null>(null)
  const [copied, setCopied] = useState(false)
  const [myKey, setMyKey] = useState(localStorage.getItem(STORE) ?? "")
  const [mine, setMine] = useState<Mine | null>(null)
  const [mineErr, setMineErr] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const loadMine = useCallback(async (key: string) => {
    if (!key.trim()) return
    setLoading(true)
    try {
      setMine(await api<Mine>("/account/usage", { headers: { "xi-api-key": key.trim() } }))
      setMineErr(null)
      localStorage.setItem(STORE, key.trim())
    } catch (e) {
      setMine(null)
      setMineErr(e instanceof Error ? e.message : "Could not load usage")
    } finally {
      setLoading(false)
    }
  }, [])
  useEffect(() => { if (myKey) void loadMine(myKey) }, []) // eslint-disable-line react-hooks/exhaustive-deps

  async function create() {
    setBusy(true)
    try {
      const r = await api<Created>("/account/keys", {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ name, email }),
      })
      setCreated(r); setMyKey(r.api_key); setCopied(false)
      localStorage.setItem(STORE, r.api_key)
      void loadMine(r.api_key)
      toast.success("API key created")
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not create the key")
    } finally {
      setBusy(false)
    }
  }

  async function revoke() {
    if (!window.confirm("Switch this key off? Apps using it will stop working immediately.")) return
    try {
      await api("/account/key", { method: "DELETE", headers: { "xi-api-key": myKey.trim() } })
      toast.success("Key revoked")
      localStorage.removeItem(STORE); setMine(null); setMyKey(""); setCreated(null)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not revoke")
    }
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><KeyRound className="size-5" /> Create an API key</CardTitle>
          <CardDescription>Your own key for the Goonj API. All requests made with it are counted under your name.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name"><Input className="h-11 rounded-full" placeholder="Your name or app name" value={name} onChange={(e) => setName(e.target.value)} /></Field>
            <Field label="Email"><Input type="email" className="h-11 rounded-full" placeholder="you@example.com" value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
          </div>
          <Button className="h-11 rounded-full px-6" disabled={busy || name.trim().length < 2 || !email.includes("@")} onClick={() => void create()}>
            {busy && <Loader2 className="size-4 animate-spin" />} Create key
          </Button>
          {created && (
            <div className="space-y-2 rounded-2xl border border-emerald-300 bg-emerald-50 p-4">
              <div className="text-sm font-medium">Copy your key now — it is shown only once.</div>
              <div className="flex items-center gap-2">
                <code className="flex-1 overflow-x-auto rounded-xl bg-white px-3 py-2 text-sm" data-testid="new-key">{created.api_key}</code>
                <Button variant="outline" className="rounded-full" onClick={() => { void navigator.clipboard?.writeText(created.api_key); setCopied(true) }}>
                  {copied ? <Check className="size-4" /> : <Copy className="size-4" />} {copied ? "Copied" : "Copy"}
                </Button>
              </div>
              <div className="text-xs text-muted-foreground">Send it as the <code>xi-api-key</code> header (see the API page).</div>
              <div className="space-y-1 pt-2 text-xs">
                <div className="font-medium">1. Get voice IDs (you see the sample voices and the ones you create):</div>
                <pre className="overflow-x-auto rounded-xl bg-white p-3">{`curl ${API_PUBLIC}/v1/voices -H "xi-api-key: ${created.api_key}"`}</pre>
                <div className="font-medium">2. Generate speech with a voice_id:</div>
                <pre className="overflow-x-auto rounded-xl bg-white p-3">{`curl -X POST ${API_PUBLIC}/v1/text-to-speech/demo_voice \\\n  -H "xi-api-key: ${created.api_key}" -H "content-type: application/json" \\\n  -d '{"text":"Namaste, aap kaise hain?","seed":42,"voice_settings":{"cfg_value":1.5}}' -o out.mp3`}</pre>
                <div className="text-muted-foreground"><code>cfg_value</code> 1.0–3.0 (default 1.5) and <code>seed</code> are optional.</div>
                <div className="text-muted-foreground">To use your own voice, create one on the Voices page or with <code>POST /v1/voices/add</code>; its voice_id is returned.</div>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>My usage</CardTitle>
          <CardDescription>Paste your key to see how much it has been used. It stays in this browser only.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex gap-2">
            <Input className="h-11 rounded-full" placeholder="gk_…" type="password" value={myKey} onChange={(e) => setMyKey(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && void loadMine(myKey)} />
            <Button variant="outline" className="h-11 rounded-full px-5" onClick={() => void loadMine(myKey)}>
              {loading && <Loader2 className="size-4 animate-spin" />} Show usage
            </Button>
          </div>
          {mineErr && <p className="text-sm text-red-600">{mineErr}</p>}
          {mine && (
            <>
              <div className="text-sm text-muted-foreground">{mine.name}{mine.email ? ` · ${mine.email}` : ""}{mine.key_id ? ` · key ${mine.key_id}` : ""}</div>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Period</TableHead><TableHead className="text-right">Requests</TableHead><TableHead className="text-right">Fulfilled</TableHead>
                    <TableHead className="text-right">Characters</TableHead><TableHead className="text-right">Audio</TableHead><TableHead className="text-right">Last</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {([["24h", "Last 24 hours"], ["7d", "Last 7 days"], ["all", "All time"]] as const).map(([k, label]) => {
                    const w = mine.windows[k]
                    return (
                      <TableRow key={k}>
                        <TableCell className="font-medium">{label}</TableCell>
                        <TableCell className="text-right tabular-nums">{n(w.requests)}</TableCell>
                        <TableCell className="text-right tabular-nums">{n(w.fulfilled)}</TableCell>
                        <TableCell className="text-right tabular-nums">{n(w.characters)}</TableCell>
                        <TableCell className="text-right tabular-nums">{(w.audio_seconds / 60).toFixed(1)} min</TableCell>
                        <TableCell className="text-right text-xs text-muted-foreground">{fmtTime(w.last_epoch)}</TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
              {mine.recent.length > 0 && (
                <Table>
                  <TableHeader><TableRow><TableHead>Time</TableHead><TableHead>Voice</TableHead><TableHead className="text-right">Status</TableHead><TableHead className="text-right">Chars</TableHead><TableHead className="text-right">Audio</TableHead><TableHead className="text-right">Time taken</TableHead></TableRow></TableHeader>
                  <TableBody>
                    {mine.recent.map((r, i) => (
                      <TableRow key={i}>
                        <TableCell className="text-xs">{fmtTime(r.epoch)}</TableCell><TableCell className="text-xs">{r.voice_id ?? "preview"}</TableCell>
                        <TableCell className={`text-right tabular-nums ${r.status >= 400 ? "text-red-600" : "text-emerald-700"}`}>{r.status}</TableCell>
                        <TableCell className="text-right tabular-nums">{n(r.chars)}</TableCell><TableCell className="text-right tabular-nums">{r.audio_sec}s</TableCell>
                        <TableCell className="text-right tabular-nums">{r.latency_s}s</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
              {mine.key_id && <Button variant="ghost" className="rounded-full text-red-600" onClick={() => void revoke()}>Revoke this key</Button>}
            </>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
