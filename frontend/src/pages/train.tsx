import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { AlertTriangle, GraduationCap, KeyRound, Loader2, Play, Square, Trash2, X } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Field, fileCls } from "@/components/field"
import { api } from "@/lib/api"

type Adapter = { id: string; run: string; checkpoint: string; mtime: number }
type Status = {
  status: "idle" | "preparing" | "running" | "finishing" | "done" | "failed" | "stopped"
  run?: string; iters?: number; clips?: number; audio_seconds?: number; last_step?: number | null
  elapsed_s?: number; busy: boolean; reloading: boolean; model_loaded: boolean; error?: string
  exit_code?: number; log_tail: string[]; adapters: Adapter[]
}

const LRS = [
  { v: "0.00005", label: "5e-5 — gentle (small data)" },
  { v: "0.0001", label: "1e-4 — default" },
  { v: "0.0002", label: "2e-4 — stronger" },
]
const mmss = (s: number) => `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`
const stem = (n: string) => n.replace(/\.[^.]+$/, "")

export default function TrainPage() {
  const [adminKey, setAdminKey] = useState(localStorage.getItem("goonj_admin_key") ?? "")
  const [draft, setDraft] = useState(adminKey)
  const [st, setSt] = useState<Status | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [name, setName] = useState("")
  const [clips, setClips] = useState<{ file: File; text: string }[]>([])
  const [iters, setIters] = useState("500")
  const [lr, setLr] = useState("0.0001")
  const [starting, setStarting] = useState(false)
  const logRef = useRef<HTMLPreElement>(null)

  const load = useCallback(async () => {
    if (!adminKey) return
    try {
      setSt(await api<Status>("/admin/train/status", { headers: { "x-admin-key": adminKey } }))
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not reach the server")
    }
  }, [adminKey])

  useEffect(() => { void load() }, [load])
  const busy = !!st && (st.busy || st.reloading)
  useEffect(() => {
    if (!adminKey) return
    const t = setInterval(() => void load(), busy ? 3000 : 10000)
    return () => clearInterval(t)
  }, [adminKey, busy, load])
  useEffect(() => { logRef.current?.scrollTo({ top: logRef.current.scrollHeight }) }, [st?.log_tail])

  function saveKey() {
    localStorage.setItem("goonj_admin_key", draft.trim())
    setAdminKey(draft.trim())
  }

  function pick(files: FileList | null) {
    if (!files) return
    // a file named "<anything>.txt" next to the audio is NOT read; transcripts are typed below
    setClips(Array.from(files).sort((a, b) => a.name.localeCompare(b.name)).map((file) => ({ file, text: "" })))
  }

  async function start() {
    const run = name.trim().toLowerCase()
    if (!/^[a-z0-9][a-z0-9_-]{0,39}$/.test(run)) return toast.error("Run name: a–z, 0–9, - or _ only.")
    if (clips.length < 3) return toast.error("Add at least 3 clips (10+ is much better).")
    if (clips.some((c) => !c.text.trim())) return toast.error("Every clip needs its exact transcript.")
    if (!window.confirm("Training uses the whole GPU. Voice generation (API + Studio) will be OFF until it finishes. Start now?")) return
    const fd = new FormData()
    fd.append("name", run)
    clips.forEach((c) => fd.append("files", c.file))
    fd.append("transcripts", JSON.stringify(clips.map((c) => c.text.trim())))
    fd.append("iters", iters)
    fd.append("learning_rate", lr)
    setStarting(true)
    try {
      await api("/admin/train/start", { method: "POST", body: fd, headers: { "x-admin-key": adminKey } })
      toast.success("Training started")
      setClips([]); setName("")
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not start training")
    } finally {
      setStarting(false)
    }
  }

  async function stop() {
    if (!window.confirm("Stop training? A checkpoint of the current step is saved.")) return
    try {
      await api("/admin/train/stop", { method: "POST", headers: { "x-admin-key": adminKey } })
      toast.success("Stopping…")
      void load()
    } catch (e) { toast.error(e instanceof Error ? e.message : "Could not stop") }
  }

  async function removeRun(run: string) {
    if (!window.confirm(`Delete run “${run}” and all its checkpoints?`)) return
    try {
      await api(`/admin/train/runs/${run}`, { method: "DELETE", headers: { "x-admin-key": adminKey } })
      toast.success("Run deleted")
      void load()
    } catch (e) { toast.error(e instanceof Error ? e.message : "Could not delete") }
  }

  if (!adminKey || (error && !st)) {
    return (
      <Card className="mx-auto max-w-md">
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><KeyRound className="size-5" /> Admin key</CardTitle>
          <CardDescription>Training is protected. Enter the server's admin key (GOONJ_ADMIN_KEY). It is kept in this browser only.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <Input type="password" className="h-11 rounded-full" placeholder="adm_…" value={draft} onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && saveKey()} />
          {error && <p className="text-sm text-red-600">{error}</p>}
          <Button className="h-11 w-full rounded-full" onClick={saveKey}>Unlock training</Button>
        </CardContent>
      </Card>
    )
  }

  const pct = st?.iters && st.last_step != null ? Math.min(100, Math.round(((st.last_step + 1) / st.iters) * 100)) : 0
  const runs = [...new Set((st?.adapters ?? []).map((a) => a.run))]
  const showJob = st && st.status !== "idle"
  const totalSec = clips.length

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div className="space-y-6">
        {busy && (
          <div className="flex items-start gap-3 rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" />
            <div>Voice generation is <b>off</b> while the model trains (API returns 503). It comes back automatically when training ends.</div>
          </div>
        )}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><GraduationCap className="size-5" /> New fine-tune (LoRA)</CardTitle>
            <CardDescription>
              Use this only when cloning from a recording isn't close enough. Train on your own voice or someone who agreed to it.
              Aim for 10–50 clips of 3–15 s, clean audio, with the exact words typed for each.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <Field label="Run name" hint="Becomes the adapter name, e.g. “rahul”. Cannot be reused.">
              <Input className="h-11 rounded-full" value={name} onChange={(e) => setName(e.target.value)} placeholder="my-voice" disabled={busy} />
            </Field>
            <Field label="Audio clips" hint="Select many files at once. Each clip needs its transcript below.">
              <Input type="file" multiple accept="audio/*" className={fileCls} disabled={busy} onChange={(e) => pick(e.target.files)} />
            </Field>
            {clips.length > 0 && (
              <div className="max-h-96 space-y-3 overflow-y-auto rounded-2xl border bg-muted/30 p-3">
                {clips.map((c, i) => (
                  <div key={i} className="space-y-1.5">
                    <div className="flex items-center justify-between text-xs text-muted-foreground">
                      <span className="truncate">{i + 1}. {stem(c.file.name)}</span>
                      <button type="button" aria-label="Remove clip" className="rounded p-1 hover:bg-muted" onClick={() => setClips(clips.filter((_, j) => j !== i))}>
                        <X className="size-3.5" />
                      </button>
                    </div>
                    <Textarea rows={2} className="rounded-xl bg-background" placeholder="Exactly what is said in this clip"
                      value={c.text} onChange={(e) => setClips(clips.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))} />
                  </div>
                ))}
              </div>
            )}
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Steps" hint="More steps = closer to the voice, but can over-fit. 300–1000 is usual.">
                <Input type="number" min={20} max={5000} className="h-11 rounded-full" value={iters} onChange={(e) => setIters(e.target.value)} disabled={busy} />
              </Field>
              <Field label="Learning rate">
                <select className="h-11 w-full rounded-full border bg-background px-4 text-sm" value={lr} onChange={(e) => setLr(e.target.value)} disabled={busy}>
                  {LRS.map((l) => <option key={l.v} value={l.v}>{l.label}</option>)}
                </select>
              </Field>
            </div>
            <Button className="h-11 w-full rounded-full" disabled={busy || starting || !totalSec} onClick={start}>
              {starting ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />}
              {starting ? "Uploading…" : `Start training${totalSec ? ` (${totalSec} clips)` : ""}`}
            </Button>
          </CardContent>
        </Card>
      </div>

      <div className="space-y-6">
        {showJob && (
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                Run “{st.run}”
                <Badge variant={st.status === "failed" ? "destructive" : "secondary"} className="capitalize">{st.reloading ? "reloading model" : st.status}</Badge>
              </CardTitle>
              <CardDescription>
                {st.clips} clips · {st.audio_seconds}s of audio · {st.iters} steps{st.elapsed_s != null ? ` · ${mmss(st.elapsed_s)}` : ""}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="h-2.5 overflow-hidden rounded-full bg-muted">
                <div className="h-full rounded-full bg-black transition-all" style={{ width: `${st.status === "done" ? 100 : pct}%` }} />
              </div>
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span>{st.last_step != null ? `step ${st.last_step + 1} / ${st.iters}` : "preparing…"}</span>
                <span>{st.status === "done" ? 100 : pct}%</span>
              </div>
              {st.error && <p className="text-sm text-red-600">{st.error}</p>}
              <pre ref={logRef} className="max-h-60 overflow-auto rounded-2xl bg-neutral-950 p-3 text-[11px] leading-relaxed text-neutral-200">
                {st.log_tail.filter((l) => l.startsWith("[train]") || /error|Traceback|Exception/i.test(l)).slice(-25).join("\n") || "waiting for the first step…"}
              </pre>
              {st.status === "running" && (
                <Button variant="outline" className="h-10 w-full rounded-full" onClick={stop}><Square className="size-4" /> Stop training</Button>
              )}
              {st.status === "done" && <p className="text-sm text-green-700">Done. Use it from Voices → New voice → Fine-tuned (pick “{st.run}/latest”).</p>}
            </CardContent>
          </Card>
        )}

        <Card>
          <CardHeader>
            <CardTitle>Trained adapters</CardTitle>
            <CardDescription>Each run is a small file on top of the same base model. “latest” is the final checkpoint.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {runs.length === 0 && <p className="text-sm text-muted-foreground">Nothing trained yet.</p>}
            {runs.map((r) => (
              <div key={r} className="flex items-center justify-between gap-3 rounded-2xl border p-3">
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium">{r}</div>
                  <div className="truncate text-xs text-muted-foreground">
                    {(st?.adapters ?? []).filter((a) => a.run === r && a.checkpoint !== "step_0000000").map((a) => a.checkpoint).join(" · ")}
                  </div>
                </div>
                <Button variant="ghost" size="icon" aria-label={`Delete ${r}`} disabled={busy && st?.run === r} onClick={() => void removeRun(r)}>
                  <Trash2 className="size-4" />
                </Button>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
