import { useMemo, useState } from "react"
import { Client, handle_file } from "@gradio/client"
import { toast } from "sonner"
import {
  AudioLines, Check, Copy, Download, Loader2, Play, SlidersHorizontal, Code2, ExternalLink, Dices,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Slider } from "@/components/ui/slider"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Badge } from "@/components/ui/badge"
import { Toaster } from "@/components/ui/sonner"

type Mode = "design" | "control" | "ultimate"
const MODES = [
  { value: "design", label: "Voice design (no reference)" },
  { value: "control", label: "Controllable cloning" },
  { value: "ultimate", label: "Ultimate cloning (exact style)" },
]
const LANGS = [
  { value: "js", label: "JavaScript" },
  { value: "py", label: "Python" },
  { value: "curl", label: "cURL" },
]
const MAX_CHARS = 1000
const BACKEND = import.meta.env.VITE_GRADIO_URL || window.location.origin

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-2">
      <Label className="text-sm font-medium text-neutral-700">{label}</Label>
      {children}
      {hint && <p className="text-xs text-neutral-500">{hint}</p>}
    </div>
  )
}

function SliderRow({
  label, value, onChange, min, max, step, fmt,
}: { label: string; value: number; onChange: (v: number) => void; min: number; max: number; step: number; fmt: (v: number) => string }) {
  return (
    <Field label={label}>
      <div className="flex items-center gap-4">
        <Slider
          className="flex-1"
          min={min} max={max} step={step} value={[value]}
          onValueChange={(v) => onChange(Array.isArray(v) ? v[0] : (v as number))}
        />
        <span className="w-20 rounded-full border bg-white py-1.5 text-center text-sm tabular-nums">{fmt(value)}</span>
      </div>
    </Field>
  )
}

function ToggleRow({ title, desc, checked, onChange }: { title: string; desc: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <div className="flex items-center justify-between gap-4 py-2.5">
      <div>
        <div className="text-sm font-medium">{title}</div>
        <div className="text-xs text-neutral-500">{desc}</div>
      </div>
      <Switch checked={checked} onCheckedChange={onChange} />
    </div>
  )
}

export default function App() {
  const [mode, setMode] = useState<Mode>("design")
  const [control, setControl] = useState("")
  const [text, setText] = useState("Namaste, main aapki kaise madad kar sakta hoon?")
  const [refFile, setRefFile] = useState<File | null>(null)
  const [promptText, setPromptText] = useState("")
  const [speed, setSpeed] = useState(1.0)
  const [cfg, setCfg] = useState(2.0)
  const [steps, setSteps] = useState(10)
  const [randomSeed, setRandomSeed] = useState(true)
  const [seed, setSeed] = useState<number>(() => Math.floor(Math.random() * 2 ** 32))
  const [normalize, setNormalize] = useState(false)
  const [denoise, setDenoise] = useState(false)
  const [ambience, setAmbience] = useState(false)
  const [ambienceDb, setAmbienceDb] = useState(-30)
  const [ambienceFile, setAmbienceFile] = useState<File | null>(null)

  const [loading, setLoading] = useState(false)
  const [audioUrl, setAudioUrl] = useState<string | null>(null)
  const [usedSeed, setUsedSeed] = useState<number | null>(null)
  const [tab, setTab] = useState("code")
  const [lang, setLang] = useState("js")
  const [copied, setCopied] = useState(false)

  const needsRef = mode !== "design"
  const ultimate = mode === "ultimate"

  const code = useMemo(() => {
    const q = (s: string) => JSON.stringify(s)
    const ref = needsRef ? "handle_file(refAudio)" : "null"
    const args = [
      q(text), q(ultimate ? "" : control), ref, ultimate, q(ultimate ? promptText : ""),
      cfg, normalize, denoise, steps, seed, speed, ambience, ambienceDb, "null",
    ]
    if (lang === "py") {
      return `from gradio_client import Client, handle_file

client = Client("${BACKEND}")
audio, seed = client.predict(
    ${args.map((a) => String(a).replace("handle_file(refAudio)", 'handle_file("reference.wav")')).join(",\n    ")},
    api_name="/generate",
)
print(audio, seed)`
    }
    if (lang === "curl") {
      return `# Gradio REST: POST data array, then GET the event result
curl -X POST ${BACKEND}/gradio_api/call/generate \\
  -H "Content-Type: application/json" \\
  -d '{"data": [${args.map((a) => String(a).replace("handle_file(refAudio)", "null")).join(", ")}]}'`
    }
    return `import { Client, handle_file } from "@gradio/client";

const client = await Client.connect("${BACKEND}");
const [audio, seed] = (await client.predict("/generate", [
  ${args.join(",\n  ")},
])).data;
console.log(audio.url, seed);`
  }, [text, control, needsRef, ultimate, promptText, cfg, normalize, denoise, steps, seed, speed, ambience, ambienceDb, lang])

  async function run() {
    if (!text.trim()) return toast.error("Enter text to synthesize.")
    if (needsRef && !refFile) return toast.error("Upload a reference audio.")
    if (ultimate && !promptText.trim()) return toast.error("Enter the reference transcript.")
    const useSeed = randomSeed ? Math.floor(Math.random() * 2 ** 32) : seed
    if (randomSeed) setSeed(useSeed)
    setLoading(true)
    setTab("output")
    try {
      const client = await Client.connect(BACKEND)
      const res = await client.predict("/generate", [
        text,
        ultimate ? "" : control,
        needsRef && refFile ? handle_file(refFile) : null,
        ultimate,
        ultimate ? promptText : "",
        cfg,
        normalize,
        denoise,
        steps,
        useSeed,
        speed,
        ambience,
        ambienceDb,
        ambience && ambienceFile ? handle_file(ambienceFile) : null,
      ])
      const [audio, s] = res.data as [{ url: string }, number]
      setAudioUrl(audio.url)
      setUsedSeed(s)
      toast.success("Audio generated")
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Generation failed")
    } finally {
      setLoading(false)
    }
  }

  async function copy() {
    await navigator.clipboard.writeText(code)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  return (
    <div className="min-h-screen bg-neutral-100 p-3 text-neutral-900 md:p-6">
      <Toaster richColors position="top-center" />
      <div className="mx-auto max-w-[1400px] rounded-3xl bg-white p-6 shadow-sm md:p-8">
        <header className="mb-8 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="flex size-10 items-center justify-center rounded-2xl bg-black text-white"><AudioLines className="size-5" /></div>
            <div>
              <h1 className="text-lg font-semibold leading-tight">Goonj</h1>
              <p className="text-xs text-neutral-500">Voice studio · design, clone, control</p>
            </div>
          </div>
          <Button variant="outline" className="rounded-full" nativeButton={false} render={<a href={`${BACKEND}/?view=api`} target="_blank" rel="noreferrer" />}>
            <ExternalLink className="size-4" /> API Reference
          </Button>
        </header>

        <div className="grid gap-10 lg:grid-cols-2">
          {/* ---------- left: form ---------- */}
          <div className="space-y-6">
            <Field label="Voice mode">
              <Select items={MODES} value={mode} onValueChange={(v) => setMode(v as Mode)}>
                <SelectTrigger className="h-11 w-full rounded-full px-4"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {MODES.map((m) => <SelectItem key={m.value} value={m.value}>{m.label}</SelectItem>)}
                </SelectContent>
              </Select>
            </Field>

            {needsRef && (
              <Field label="Reference audio" hint="Your own voice or a consenting speaker. 5–30 s of clean speech works best.">
                <Input type="file" accept="audio/*" className="h-11 rounded-full file:mr-3 file:rounded-full file:border-0 file:bg-neutral-100 file:px-3 file:py-1 file:text-sm file:font-medium" onChange={(e) => setRefFile(e.target.files?.[0] ?? null)} />
              </Field>
            )}

            {ultimate && (
              <Field label="Reference transcript" hint="Exact words spoken in the reference audio.">
                <Textarea rows={2} className="rounded-2xl" value={promptText} onChange={(e) => setPromptText(e.target.value)} />
              </Field>
            )}

            {!ultimate && (
              <Field label="Control instruction" hint="Style, emotion, pitch, pace. E.g. “Warm, calm, slightly slow, falling tone at the end”.">
                <Textarea rows={2} className="rounded-2xl" value={control} onChange={(e) => setControl(e.target.value)} />
              </Field>
            )}

            <Field label="Text to synthesize *">
              <p className="-mt-1 text-xs text-neutral-500">{text.length}/{MAX_CHARS} characters</p>
              <Textarea rows={5} maxLength={MAX_CHARS} className="min-h-32 rounded-2xl bg-neutral-50" value={text} onChange={(e) => setText(e.target.value)} />
            </Field>

            <SliderRow label="Pace" value={speed} onChange={setSpeed} min={0.5} max={2} step={0.05} fmt={(v) => `${v.toFixed(2)}x`} />

            <div className="rounded-2xl border px-4 divide-y">
              <ToggleRow title="Text normalization" desc="Speak numbers and dates naturally." checked={normalize} onChange={setNormalize} />
              <ToggleRow title="Denoise reference" desc="Clean the reference audio before cloning." checked={denoise} onChange={setDenoise} />
              <ToggleRow title="Room ambience" desc="Adds quiet background, like speech in a room." checked={ambience} onChange={setAmbience} />
            </div>

            {ambience && (
              <div className="space-y-5 rounded-2xl border bg-neutral-50 p-4">
                <SliderRow label="Ambience level" value={ambienceDb} onChange={setAmbienceDb} min={-40} max={-15} step={1} fmt={(v) => `${v} dB`} />
                <Field label="Custom ambience audio (optional)" hint="Leave empty for a synthetic room tone.">
                  <Input type="file" accept="audio/*" className="h-11 rounded-full bg-white file:mr-3 file:rounded-full file:border-0 file:bg-neutral-100 file:px-3 file:py-1 file:text-sm file:font-medium" onChange={(e) => setAmbienceFile(e.target.files?.[0] ?? null)} />
                </Field>
              </div>
            )}

            <details className="group rounded-2xl border px-4 py-3">
              <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-medium">
                <SlidersHorizontal className="size-4" /> Advanced settings
              </summary>
              <div className="mt-5 space-y-5">
                <SliderRow label="CFG guidance" value={cfg} onChange={setCfg} min={1} max={3} step={0.1} fmt={(v) => v.toFixed(1)} />
                <SliderRow label="Inference steps" value={steps} onChange={setSteps} min={1} max={50} step={1} fmt={(v) => String(v)} />
                <Field label="Seed" hint="Fixed seed + same reference keeps the voice consistent.">
                  <div className="flex items-center gap-3">
                    <Input type="number" disabled={randomSeed} value={seed} className="h-11 rounded-full" onChange={(e) => setSeed(Number(e.target.value))} />
                    <div className="flex items-center gap-2 whitespace-nowrap text-sm"><Dices className="size-4" /> Random <Switch checked={randomSeed} onCheckedChange={setRandomSeed} /></div>
                  </div>
                </Field>
              </div>
            </details>

            <Button size="lg" disabled={loading} onClick={run} className="h-14 w-full rounded-full bg-black text-base text-white hover:bg-neutral-800">
              {loading ? <Loader2 className="size-5 animate-spin" /> : <Play className="size-5" />}
              {loading ? "Generating…" : "Run request"}
            </Button>
          </div>

          {/* ---------- right: code / output ---------- */}
          <div className="lg:sticky lg:top-6 lg:self-start">
            <Tabs value={tab} onValueChange={setTab}>
              <TabsList variant="line" className="w-full">
                <TabsTrigger value="code" className="flex-1 gap-2"><Code2 className="size-4" /> Code</TabsTrigger>
                <TabsTrigger value="output" className="flex-1 gap-2"><AudioLines className="size-4" /> Output</TabsTrigger>
              </TabsList>

              <TabsContent value="code" className="mt-5 rounded-3xl border p-4">
                <div className="mb-4 flex items-center justify-between">
                  <Select items={LANGS} value={lang} onValueChange={(v) => setLang(v as string)}>
                    <SelectTrigger className="h-10 w-44 rounded-full px-4"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {LANGS.map((l) => <SelectItem key={l.value} value={l.value}>{l.label}</SelectItem>)}
                    </SelectContent>
                  </Select>
                  <Button variant="outline" className="rounded-full" onClick={copy}>
                    {copied ? <Check className="size-4" /> : <Copy className="size-4" />} {copied ? "Copied" : "Copy"}
                  </Button>
                </div>
                <pre className="max-h-[640px] overflow-auto rounded-2xl bg-neutral-50 p-4 font-mono text-[13px] leading-6 whitespace-pre-wrap">{code}</pre>
              </TabsContent>

              <TabsContent value="output" className="mt-5 min-h-96 rounded-3xl border p-6">
                {loading && (
                  <div className="flex h-72 flex-col items-center justify-center gap-3 text-neutral-500">
                    <Loader2 className="size-8 animate-spin" /> Generating audio…
                  </div>
                )}
                {!loading && !audioUrl && (
                  <div className="flex h-72 flex-col items-center justify-center gap-2 text-neutral-400">
                    <AudioLines className="size-10" /> Run a request to hear the result.
                  </div>
                )}
                {!loading && audioUrl && (
                  <div className="space-y-5">
                    <audio controls src={audioUrl} className="w-full" />
                    <div className="flex flex-wrap items-center gap-3">
                      <Badge variant="secondary">Seed {usedSeed}</Badge>
                      <Button variant="outline" className="rounded-full" onClick={() => { if (usedSeed !== null) { setSeed(usedSeed); setRandomSeed(false); toast.success("Seed locked") } }}>
                        Lock this seed
                      </Button>
                      <Button variant="outline" className="rounded-full" nativeButton={false} render={<a href={audioUrl} download="goonj.wav" />}>
                        <Download className="size-4" /> Download
                      </Button>
                    </div>
                  </div>
                )}
              </TabsContent>
            </Tabs>
          </div>
        </div>
      </div>
    </div>
  )
}
