import { useEffect, useMemo, useRef, useState } from "react"
import { Link, useSearchParams } from "react-router-dom"
import { toast } from "sonner"
import { AudioLines, Download, Loader2, Mic, Play, Plus, Wand2 } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { Field, SliderRow, ToggleRow } from "@/components/field"
import { CreateVoiceDialog } from "@/components/create-voice-dialog"
import { ScriptToolbar } from "@/components/script-toolbar"
import { summarize, type Edit } from "@/lib/script"
import { useVoices } from "@/hooks/use-voices"

const MAX_CHARS = 1000

export default function Studio() {
  const { voices, loading } = useVoices()
  const [params, setParams] = useSearchParams()
  const [voiceId, setVoiceId] = useState(params.get("voice") ?? "")
  const [dialog, setDialog] = useState(false)

  const [text, setText] = useState("Namaste, main aapki kaise madad kar sakta hoon?")
  const taRef = useRef<HTMLTextAreaElement>(null)
  const info = useMemo(() => summarize(text), [text])
  const [style, setStyle] = useState("")
  const [speed, setSpeed] = useState(1.0)
  const [ambience, setAmbience] = useState(false)
  const [ambienceDb, setAmbienceDb] = useState(-30)
  const [fadeOut, setFadeOut] = useState(0)
  const [cfg, setCfg] = useState(1.5)
  const [qualityGate, setQualityGate] = useState(false)
  const [devanagari, setDevanagari] = useState(false)
  const [nameSentence, setNameSentence] = useState(false)
  const [steps, setSteps] = useState(10)
  const [fmt, setFmt] = useState<"mp3" | "wav">(localStorage.getItem("goonj_format") === "wav" ? "wav" : "mp3")
  const [audioExt, setAudioExt] = useState<"mp3" | "wav">("mp3")
  const [randomSeed, setRandomSeed] = useState(false)
  const [seed, setSeed] = useState(42)

  const [busy, setBusy] = useState(false)
  const [audioUrl, setAudioUrl] = useState<string | null>(null)
  const [took, setTook] = useState<number | null>(null)

  useEffect(() => {
    if (!voices.length) return
    if (!voices.some((v) => v.voice_id === voiceId)) setVoiceId(voices[0].voice_id)
  }, [voices, voiceId])

  const voice = voices.find((v) => v.voice_id === voiceId)
  const items = useMemo(() => voices.map((v) => ({ value: v.voice_id, label: v.name })), [voices])

  function getSelection() {
    const el = taRef.current
    return { value: text, start: el?.selectionStart ?? text.length, end: el?.selectionEnd ?? text.length }
  }

  function applyEdit(e: Edit) {
    setText(e.value.slice(0, MAX_CHARS))
    requestAnimationFrame(() => {
      const el = taRef.current
      if (!el) return
      el.focus()
      el.setSelectionRange(Math.min(e.start, MAX_CHARS), Math.min(e.end, MAX_CHARS))
    })
  }

  function pick(id: string) {
    setVoiceId(id)
    setParams(id ? { voice: id } : {}, { replace: true })
  }

  async function generate() {
    if (!voiceId) return toast.error("Select or create a voice first.")
    if (!text.trim()) return toast.error("Enter text to synthesize.")
    const vs: Record<string, unknown> = { speed }
    if (style.trim()) vs.control = style.trim()
    if (ambience) { vs.ambience = true; vs.ambience_db = ambienceDb }
    if (fadeOut > 0) vs.fade_out = fadeOut
    if (cfg !== 1.5) vs.cfg_value = cfg
    if (qualityGate) vs.quality_gate = true
    if (devanagari) vs.devanagari = true
    if (nameSentence) vs.name_sentence = true
    if (steps !== 10) vs.inference_timesteps = steps
    const body: Record<string, unknown> = { text, voice_settings: vs, seed: randomSeed ? Math.floor(Math.random() * 2 ** 32) : seed }
    setBusy(true)
    const t0 = performance.now()
    try {
      const res = await fetch(`/v1/text-to-speech/${voiceId}?output_format=${fmt === "wav" ? "wav_48000" : "mp3_44100_128"}`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
      })
      if (!res.ok) {
        const d = await res.json().catch(() => null)
        throw new Error(d?.detail?.message ?? `Request failed (${res.status})`)
      }
      const blob = await res.blob()
      setAudioExt(fmt)
      setAudioUrl((old) => { if (old) URL.revokeObjectURL(old); return URL.createObjectURL(blob) })
      setTook((performance.now() - t0) / 1000)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Generation failed")
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-5">
      <div className="space-y-6 lg:col-span-3">
        <Card>
          <CardHeader>
            <CardTitle>Voice</CardTitle>
            <CardDescription>Pick a saved voice, or create a new one.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex items-center gap-2">
              <Select items={items} value={voiceId} onValueChange={(v) => pick(v as string)}>
                <SelectTrigger className="h-11 flex-1 rounded-full px-4">
                  <SelectValue placeholder={loading ? "Loading voices…" : "Select a voice"} />
                </SelectTrigger>
                <SelectContent>
                  {voices.map((v) => <SelectItem key={v.voice_id} value={v.voice_id}>{v.name}</SelectItem>)}
                </SelectContent>
              </Select>
              <Button variant="outline" className="h-11 rounded-full" onClick={() => setDialog(true)}>
                <Plus className="size-4" /> New voice
              </Button>
            </div>
            {voice && (
              <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                <Badge variant="secondary" className="gap-1">
                  {voice.type === "clone" ? <Mic className="size-3" /> : <Wand2 className="size-3" />}
                  {voice.type === "clone" ? "Cloned" : voice.type === "finetuned" ? "Fine-tuned" : "Designed"}
                </Badge>
                {voice.control && <span className="truncate">“{voice.control}”</span>}
                <Link to="/voices" className="ml-auto underline-offset-4 hover:underline">Manage voices</Link>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Script</CardTitle>
            <CardDescription>
              {text.length}/{MAX_CHARS} characters
              {info.script && ` · script mode: ${info.styled} styled line${info.styled === 1 ? "" : "s"}, ${info.pauses} exact pause${info.pauses === 1 ? "" : "s"} (${info.pauseSeconds.toFixed(1)} s)${info.fades ? `, ${info.fades} fade-out${info.fades === 1 ? "" : "s"}` : ""}`}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-5">
            <Textarea ref={taRef} rows={8} maxLength={MAX_CHARS} className="min-h-44 rounded-2xl font-mono text-sm leading-6" value={text} onChange={(e) => setText(e.target.value)} />
            <p className="-mt-2 text-xs text-muted-foreground">
              A line starting with <code>(style)</code> is spoken in that style, only for that line. <code>[pause 0.5]</code> adds exact silence. <code>[fade 2]</code> fades the line before it out over 2 s. Plain text works as before.
            </p>
            <ScriptToolbar getSelection={getSelection} onEdit={applyEdit} />
            <Field label="Default style for the whole script (optional)" hint="Used for lines without their own (style).">
              <Input className="h-11 rounded-full" value={style} onChange={(e) => setStyle(e.target.value)} />
            </Field>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Settings</CardTitle></CardHeader>
          <CardContent className="space-y-5">
            <SliderRow label="Pace" value={speed} onChange={setSpeed} min={0.5} max={2} step={0.05} fmt={(v) => `${v.toFixed(2)}x`} />
            <Field label="Audio format" hint="MP3 is small (~1 MB/min), good for sending. WAV is lossless 48 kHz (~6 MB/min), good for editing.">
              <Select items={[{ value: "mp3", label: "MP3" }, { value: "wav", label: "WAV (lossless)" }]} value={fmt}
                onValueChange={(v) => { setFmt(v as "mp3" | "wav"); localStorage.setItem("goonj_format", v as string) }}>
                <SelectTrigger className="h-11 w-full rounded-full px-4"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="mp3">MP3</SelectItem>
                  <SelectItem value="wav">WAV (lossless)</SelectItem>
                </SelectContent>
              </Select>
            </Field>
            <SliderRow label="Fade-out at the end" value={fadeOut} onChange={setFadeOut} min={0} max={5} step={0.5} fmt={(v) => (v ? `${v} s` : "Off")} />
            <div className="divide-y rounded-2xl border px-4">
              <ToggleRow title="Room ambience" desc="Quiet background, like speech in a room." checked={ambience} onChange={setAmbience} />
              {ambience && (
                <div className="py-4">
                  <SliderRow label="Ambience level" value={ambienceDb} onChange={setAmbienceDb} min={-40} max={-15} step={1} fmt={(v) => `${v} dB`} />
                </div>
              )}
            </div>
            <details className="rounded-2xl border px-4 py-3">
              <summary className="cursor-pointer list-none text-sm font-medium">Advanced</summary>
              <div className="mt-5 space-y-5">
                <Field label="Write Roman words in Devanagari" hint="Names and words typed in English letters (Abhinav) are converted to Devanagari (अभिनव) before speaking. Best-guess spelling for unusual names - check the text with Preview if a name sounds off.">
                  <div className="flex items-center gap-2 text-sm">Off <Switch checked={devanagari} onCheckedChange={setDevanagari} /> On</div>
                </Field>
                <Field label="Name inside a greeting" hint="A very short text (a bare name) is spoken as 'नमस्ते <name> जी।'. Names come out much clearer, but the audio then contains the greeting too.">
                  <div className="flex items-center gap-2 text-sm">Off <Switch checked={nameSentence} onCheckedChange={setNameSentence} /> On</div>
                </Field>
                <Field label="Quality check (slower)" hint="Listens to each line with Whisper and redoes it on another seed when the words come out wrong (names, mumbling, repeats). Turn on only when the audio is not good - it makes a request about 2-4x slower.">
                  <div className="flex items-center gap-2 text-sm">Off <Switch checked={qualityGate} onCheckedChange={setQualityGate} /> On</div>
                </Field>
                <SliderRow label="CFG guidance" value={cfg} onChange={setCfg} min={1} max={3} step={0.1} fmt={(v) => v.toFixed(1)} />
                <SliderRow label="Inference steps" value={steps} onChange={setSteps} min={1} max={50} step={1} fmt={(v) => String(v)} />
                <Field label="Seed" hint="Keep fixed for a consistent voice across lines. Random gives a new take each time.">
                  <div className="flex items-center gap-3">
                    <Input type="number" disabled={randomSeed} value={seed} className="h-11 rounded-full" onChange={(e) => setSeed(Number(e.target.value))} />
                    <div className="flex items-center gap-2 whitespace-nowrap text-sm">Random <Switch checked={randomSeed} onCheckedChange={setRandomSeed} /></div>
                  </div>
                </Field>
              </div>
            </details>
          </CardContent>
        </Card>
      </div>

      <div className="lg:col-span-2">
        <div className="space-y-4 lg:sticky lg:top-24">
          <Button size="lg" disabled={busy || !voiceId} onClick={generate} className="h-14 w-full rounded-full bg-black text-base text-white hover:bg-neutral-800">
            {busy ? <Loader2 className="size-5 animate-spin" /> : <Play className="size-5" />}
            {busy ? "Generating…" : "Generate"}
          </Button>
          <Card>
            <CardHeader><CardTitle>Output</CardTitle></CardHeader>
            <CardContent>
              {busy && (
                <div className="flex h-56 flex-col items-center justify-center gap-3 text-muted-foreground">
                  <Loader2 className="size-8 animate-spin" /> Generating audio…
                </div>
              )}
              {!busy && !audioUrl && (
                <div className="flex h-56 flex-col items-center justify-center gap-2 text-muted-foreground/60">
                  <AudioLines className="size-10" /> Generate to hear the result.
                </div>
              )}
              {!busy && audioUrl && (
                <div className="space-y-4">
                  <audio controls src={audioUrl} className="w-full" />
                  <div className="flex items-center gap-3">
                    {took !== null && <Badge variant="secondary">{took.toFixed(1)} s</Badge>}
                    <Button variant="outline" className="rounded-full" nativeButton={false} render={<a href={audioUrl} download={`goonj.${audioExt}`} />}>
                      <Download className="size-4" /> Download
                    </Button>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
      <CreateVoiceDialog open={dialog} onOpenChange={setDialog} onCreated={pick} />
    </div>
  )
}
