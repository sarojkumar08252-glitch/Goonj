import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { AudioLines, GraduationCap, Headphones, Loader2, Mic, Sparkles, Wand2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { ScriptToolbar } from "@/components/script-toolbar"
import { summarize, type Edit } from "@/lib/script"
import { Field, SliderRow, fileCls } from "@/components/field"
import { api } from "@/lib/api"
import { useVoices } from "@/hooks/use-voices"

export function CreateVoiceDialog({
  open, onOpenChange, onCreated,
}: { open: boolean; onOpenChange: (o: boolean) => void; onCreated?: (voiceId: string) => void }) {
  const { refresh } = useVoices()
  const [mode, setMode] = useState<"design" | "clone" | "lora">("clone")
  const [adapters, setAdapters] = useState<{ id: string }[]>([])
  const [lora, setLora] = useState("")
  const [name, setName] = useState("")
  const [control, setControl] = useState("")
  const [transcript, setTranscript] = useState("")
  const [useTranscript, setUseTranscript] = useState(false)   // off = clone from the recording alone (safest)
  const [file, setFile] = useState<File | null>(null)
  const [saving, setSaving] = useState(false)

  const [previewText, setPreviewText] = useState("")
  const [denoise, setDenoise] = useState(false)
  const [transcribing, setTranscribing] = useState(false)
  const [asrLang, setAsrLang] = useState("")
  const [asrNote, setAsrNote] = useState<{ ok: boolean; text: string } | null>(null)
  const [seed, setSeed] = useState(42)
  const [randomSeed, setRandomSeed] = useState(false)
  const [lastSeed, setLastSeed] = useState<number | null>(null)  // seed of the take you last heard (when Random is on)
  const [cfg, setCfg] = useState(1.5)
  const taRef = useRef<HTMLTextAreaElement>(null)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [previewing, setPreviewing] = useState(false)

  // A preview belongs to the inputs it was made from: drop it when they change or the dialog closes.
  useEffect(() => {
    setPreviewUrl((old) => { if (old) URL.revokeObjectURL(old); return null })
  }, [mode, control, transcript, useTranscript, file, lora, denoise, seed, randomSeed, cfg, open])

  useEffect(() => {
    if (!open) return
    api<{ loras: { id: string }[] }>("/v1/loras").then((r) => setAdapters(r.loras.filter((a) => !a.id.endsWith("/step_0000000")))).catch(() => setAdapters([]))
  }, [open])

  // Fields shared by "preview" and "save". Returns null (after a toast) when something is missing.
  function buildForm(useSeed: number): FormData | null {
    if (mode === "design" && !control.trim()) { toast.error("Describe the voice you want."); return null }
    if (mode === "clone" && !file) { toast.error("Upload a recording to clone."); return null }
    if (mode === "lora" && !lora) { toast.error("Choose a fine-tuned adapter."); return null }
    const fd = new FormData()
    fd.append("seed", String(useSeed))
    fd.append("cfg_value", cfg.toFixed(1))
    if (mode === "lora") {
      fd.append("lora", lora)
      if (control.trim()) fd.append("control", control.trim())
    } else if (mode === "design") {
      fd.append("control", control.trim())
    } else {
      fd.append("files", file as File)
      if (denoise) fd.append("denoise", "true")
      if (transcript.trim()) fd.append("prompt_text", transcript.trim())
      if (useTranscript && transcript.trim()) fd.append("use_transcript", "true")
      if (control.trim()) fd.append("control", control.trim())
    }
    return fd
  }

  function getSelection() {
    const el = taRef.current
    return { value: previewText, start: el?.selectionStart ?? previewText.length, end: el?.selectionEnd ?? previewText.length }
  }

  function applyEdit(e: Edit) {
    setPreviewText(e.value.slice(0, 5000))
    requestAnimationFrame(() => {
      const el = taRef.current
      if (!el) return
      el.focus()
      el.setSelectionRange(Math.min(e.start, 5000), Math.min(e.end, 5000))
    })
  }

  // `auto` = runs by itself when a recording is chosen: the words are only filled in when Whisper is confident,
  // because a wrong transcript makes the clone speak those words in the output.
  async function transcribe(f: File | null = file, auto = false) {
    if (!f) return toast.error("Upload a recording first.")
    const fd = new FormData()
    fd.append("files", f)
    if (asrLang) fd.append("language", asrLang)
    setTranscribing(true)
    setAsrNote(null)
    try {
      const r = await api<{ text: string; confidence: number; language: string }>("/v1/voices/transcribe", { method: "POST", body: fd })
      if (!r.text) {
        setAsrNote({ ok: false, text: "No speech heard in this recording." })
        return auto ? undefined : toast.error("Could not hear any speech in this recording.")
      }
      const pct = Math.round(r.confidence * 100)
      if (auto && r.confidence < 0.8) {
        setAsrNote({ ok: false, text: `Not filled in automatically — only ${pct}% sure of the words (${r.language}). Click “Transcribe recording” and fix any mistakes, or leave the transcript empty.` })
        return
      }
      setTranscript(r.text)
      setAsrNote({ ok: r.confidence >= 0.8, text: `Transcribed automatically (${r.language}, ${pct}% sure). Read it once and fix any wrong word — or clear it to clone without a transcript.` })
      if (!auto) toast.success("Transcribed — check the words and fix any mistakes")
    } catch (e) {
      if (!auto) toast.error(e instanceof Error ? e.message : "Transcribe failed")
    } finally {
      setTranscribing(false)
    }
  }

  async function preview() {
    if (!previewText.trim()) return toast.error("Type the text you want spoken in “Text to speak”.")
    const useSeed = randomSeed ? Math.floor(Math.random() * 2 ** 31) : seed
    const fd = buildForm(useSeed)
    if (!fd) return
    fd.append("text", previewText.trim())
    setPreviewing(true)
    try {
      const res = await fetch("/v1/voices/preview", { method: "POST", body: fd })
      if (!res.ok) {
        const d = await res.json().catch(() => null)
        throw new Error(d?.detail?.message ?? `Preview failed (${res.status})`)
      }
      if (res.headers.get("x-transcript-used") === "0") toast.warning(res.headers.get("x-transcript-note") || "Transcript did not match the recording, so it was not used.", { duration: 12000 })
      const blob = await res.blob()
      setPreviewUrl((old) => { if (old) URL.revokeObjectURL(old); return URL.createObjectURL(blob) })
      setLastSeed(useSeed)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Preview failed")
    } finally {
      setPreviewing(false)
    }
  }

  async function save() {
    if (!name.trim()) return toast.error("Give the voice a name.")
    const fd = buildForm(randomSeed ? (lastSeed ?? 42) : seed)  // Random on: keep the take you last heard
    if (!fd) return
    fd.append("name", name.trim())
    setSaving(true)
    try {
      const r = await api<{ voice_id: string; transcript?: { used: boolean; message: string } }>("/v1/voices/add", { method: "POST", body: fd })
      if (r.transcript && !r.transcript.used) toast.warning(r.transcript.message, { duration: 12000 })
      else toast.success("Voice saved")
      setName(""); setControl(""); setTranscript(""); setUseTranscript(false); setFile(null); setDenoise(false); setLastSeed(null)
      await refresh()
      onOpenChange(false)
      onCreated?.(r.voice_id)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not save voice")
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange} disablePointerDismissal>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>New voice</DialogTitle>
          <DialogDescription>Design a voice from a description, or clone one from a recording. Preview it first, save only if you like it.</DialogDescription>
        </DialogHeader>
        <Tabs value={mode} onValueChange={(v) => setMode(v as "design" | "clone" | "lora")}>
          <TabsList variant="line" className="w-full">
            <TabsTrigger value="clone" className="flex-1 gap-2"><Mic className="size-4" /> Clone</TabsTrigger>
            <TabsTrigger value="design" className="flex-1 gap-2"><Wand2 className="size-4" /> Design</TabsTrigger>
            <TabsTrigger value="lora" className="flex-1 gap-2"><GraduationCap className="size-4" /> Fine-tuned</TabsTrigger>
          </TabsList>
          <TabsContent value="design" className="mt-5 space-y-4">
            <Field label="Voice description" hint="Be specific, e.g. “Mature male, calm and authoritative, warm tone, moderate pace”. One-word descriptions can sound weak.">
              <Textarea rows={3} className="rounded-2xl" value={control} onChange={(e) => setControl(e.target.value)} />
            </Field>
          </TabsContent>
          <TabsContent value="clone" className="mt-5 space-y-4">
            <Field label="Recording" hint="Your own voice or a speaker who consented. 5–30 s, clean, no background noise.">
              <Input type="file" accept="audio/*" className={fileCls} onChange={(e) => { const f = e.target.files?.[0] ?? null; setFile(f); setTranscript(""); setAsrNote(null); if (f) void transcribe(f, true) }} />
            </Field>
            <Field label="Transcript of the recording" hint="Optional. Only the words spoken INSIDE the uploaded recording — not the text you want to generate. It is used only if you switch on “Use the transcript” below and it matches the recording.">
              <Textarea rows={3} className="rounded-2xl" value={transcript} onChange={(e) => setTranscript(e.target.value)} />
              <div className="flex items-center gap-2">
                <Button type="button" variant="outline" size="sm" className="rounded-full" disabled={!file || transcribing} onClick={() => transcribe()}>
                  {transcribing ? <Loader2 className="size-3.5 animate-spin" /> : <AudioLines className="size-3.5" />}
                  {transcribing ? "Listening…" : "Transcribe recording"}
                </Button>
                <select className="h-8 rounded-full border bg-background px-3 text-xs" value={asrLang} onChange={(e) => setAsrLang(e.target.value)} aria-label="Recording language">
                  <option value="">Language: auto</option>
                  <option value="hi">हिन्दी (Hindi)</option>
                  <option value="en">English</option>
                </select>
              </div>
              <label className="flex items-start gap-2 pt-1 text-xs">
                <Switch checked={useTranscript} onCheckedChange={setUseTranscript} disabled={!transcript.trim()} />
                <span>
                  <span className="font-medium">Use the transcript to clone (advanced)</span>
                  <span className="block text-muted-foreground">Off (recommended): the voice is cloned from the recording alone and the transcript is never spoken. On: the server first listens to the recording and uses your transcript only if it matches it.</span>
                </span>
              </label>
              {asrNote && <p className={`text-xs ${asrNote.ok ? "text-muted-foreground" : "text-amber-600"}`}>{asrNote.text}</p>}
            </Field>
            <div className="flex items-start justify-between gap-4 rounded-2xl border p-3">
              <div className="space-y-0.5">
                <div className="text-sm font-medium">Remove background noise</div>
                <p className="text-xs text-muted-foreground">Cleans the recording before cloning (room noise, hiss, fan). Skip it if the recording is already clean — it can slightly change the voice.</p>
              </div>
              <Switch checked={denoise} onCheckedChange={setDenoise} />
            </div>
            <Field label="Default style (optional)" hint="Ignored when the transcript is used for cloning.">
              <Input className="h-11 rounded-full" value={control} onChange={(e) => setControl(e.target.value)} />
            </Field>
          </TabsContent>
          <TabsContent value="lora" className="mt-5 space-y-4">
            <Field label="Fine-tuned adapter" hint={adapters.length ? "Trained on the Train page. “latest” is the final checkpoint." : "No adapters yet — train one on the Train page first."}>
              <select className="h-11 w-full rounded-full border bg-background px-4 text-sm" value={lora} onChange={(e) => setLora(e.target.value)}>
                <option value="">Select…</option>
                {adapters.map((a) => <option key={a.id} value={a.id}>{a.id}</option>)}
              </select>
            </Field>
            <Field label="Default style (optional)">
              <Input className="h-11 rounded-full" value={control} onChange={(e) => setControl(e.target.value)} />
            </Field>
          </TabsContent>
        </Tabs>

        <div className="space-y-3 rounded-2xl border bg-muted/40 p-4">
          <Field label="Text to speak (preview)" hint="Type the sentence you want the voice to say. Nothing is stored — the recording is used for this preview only, then discarded.">
            <Textarea ref={taRef} rows={3} className="rounded-2xl bg-background" placeholder="e.g. Namaste, aap kaise hain?" value={previewText} onChange={(e) => setPreviewText(e.target.value)} />
          </Field>
          <details className="rounded-2xl border bg-background p-3 text-sm">
            <summary className="cursor-pointer select-none font-medium">Script tools — pauses, tone, pitch, pace, ending</summary>
            <div className="mt-3 space-y-3">
              <ScriptToolbar getSelection={getSelection} onEdit={applyEdit} />
              {(() => { const i = summarize(previewText); return i.script ? <p className="text-xs text-muted-foreground">Script mode: {i.styled} styled lines, {i.pauses} exact pauses ({Number(i.pauseSeconds.toFixed(1))} s){i.fades ? `, ${i.fades} fade-out${i.fades === 1 ? "" : "s"}` : ""}</p> : null })()}
            </div>
          </details>
          <details className="rounded-2xl border bg-background p-3 text-sm">
            <summary className="cursor-pointer select-none font-medium">Voice variation — seed &amp; CFG</summary>
            <div className="mt-3 space-y-4">
              <Field label="Seed" hint="The same seed gives the same take every time. Try a few different seeds (or Random) and keep the one that sounds best — it is saved with the voice.">
                <div className="flex items-center gap-3">
                  <Input type="number" min={0} disabled={randomSeed} value={seed} className="h-11 rounded-full" onChange={(e) => setSeed(Math.max(0, Math.floor(Number(e.target.value) || 0)))} />
                  <label className="flex items-center gap-2 whitespace-nowrap text-sm">Random <Switch checked={randomSeed} onCheckedChange={setRandomSeed} /></label>
                </div>
                {randomSeed && lastSeed !== null && (
                  <div className="flex items-center gap-2 text-xs text-muted-foreground">
                    Last take used seed <span className="font-mono text-foreground">{lastSeed}</span>
                    <Button type="button" variant="outline" size="sm" className="h-7 rounded-full px-3 text-xs" onClick={() => { setSeed(lastSeed); setRandomSeed(false) }}>Use this seed</Button>
                  </div>
                )}
              </Field>
              <SliderRow label="CFG guidance" value={cfg} onChange={setCfg} min={1} max={3} step={0.1} fmt={(v) => v.toFixed(1)} />
              <p className="text-xs text-muted-foreground">Lower (1.3–1.7) = freer, more natural variation. Higher (2.5–3) = sticks closer to your style and recording but can sound stiffer. Default 2.0.</p>
            </div>
          </details>
          <Button variant="outline" disabled={previewing || saving} onClick={preview} className="h-11 w-full rounded-full bg-background">
            {previewing ? <Loader2 className="size-4 animate-spin" /> : <Headphones className="size-4" />}
            {previewing ? "Generating preview…" : "Preview (not saved)"}
          </Button>
          {previewUrl && <audio controls autoPlay src={previewUrl} className="w-full" />}
        </div>

        <Field label="Voice name">
          <Input className="h-11 rounded-full" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Narrator" />
        </Field>
        <Button disabled={saving || previewing} onClick={save} className="h-11 w-full rounded-full">
          {saving ? <Loader2 className="size-4 animate-spin" /> : <Sparkles className="size-4" />} Save voice
        </Button>
      </DialogContent>
    </Dialog>
  )
}
