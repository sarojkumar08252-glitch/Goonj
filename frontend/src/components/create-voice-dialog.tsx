import { useEffect, useState } from "react"
import { toast } from "sonner"
import { Headphones, Loader2, Mic, Sparkles, Wand2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import { Field, fileCls } from "@/components/field"
import { api } from "@/lib/api"
import { useVoices } from "@/hooks/use-voices"

export function CreateVoiceDialog({
  open, onOpenChange, onCreated,
}: { open: boolean; onOpenChange: (o: boolean) => void; onCreated?: (voiceId: string) => void }) {
  const { refresh } = useVoices()
  const [mode, setMode] = useState<"design" | "clone">("design")
  const [name, setName] = useState("")
  const [control, setControl] = useState("")
  const [transcript, setTranscript] = useState("")
  const [file, setFile] = useState<File | null>(null)
  const [saving, setSaving] = useState(false)

  const [previewText, setPreviewText] = useState("Namaste, main aapki kaise madad kar sakta hoon?")
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [previewing, setPreviewing] = useState(false)

  // A preview belongs to the inputs it was made from: drop it when they change or the dialog closes.
  useEffect(() => {
    setPreviewUrl((old) => { if (old) URL.revokeObjectURL(old); return null })
  }, [mode, control, transcript, file, open])

  // Fields shared by "preview" and "save". Returns null (after a toast) when something is missing.
  function buildForm(): FormData | null {
    if (mode === "design" && !control.trim()) { toast.error("Describe the voice you want."); return null }
    if (mode === "clone" && !file) { toast.error("Upload a recording to clone."); return null }
    const fd = new FormData()
    if (mode === "design") {
      fd.append("control", control.trim())
    } else {
      fd.append("files", file as File)
      if (transcript.trim()) fd.append("prompt_text", transcript.trim())
      if (control.trim()) fd.append("control", control.trim())
    }
    return fd
  }

  async function preview() {
    if (!previewText.trim()) return toast.error("Enter a line to preview.")
    const fd = buildForm()
    if (!fd) return
    fd.append("text", previewText.trim())
    setPreviewing(true)
    try {
      const res = await fetch("/v1/voices/preview", { method: "POST", body: fd })
      if (!res.ok) {
        const d = await res.json().catch(() => null)
        throw new Error(d?.detail?.message ?? `Preview failed (${res.status})`)
      }
      const blob = await res.blob()
      setPreviewUrl((old) => { if (old) URL.revokeObjectURL(old); return URL.createObjectURL(blob) })
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Preview failed")
    } finally {
      setPreviewing(false)
    }
  }

  async function save() {
    if (!name.trim()) return toast.error("Give the voice a name.")
    const fd = buildForm()
    if (!fd) return
    fd.append("name", name.trim())
    setSaving(true)
    try {
      const r = await api<{ voice_id: string }>("/v1/voices/add", { method: "POST", body: fd })
      toast.success("Voice saved")
      setName(""); setControl(""); setTranscript(""); setFile(null)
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
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>New voice</DialogTitle>
          <DialogDescription>Design a voice from a description, or clone one from a recording. Preview it first, save only if you like it.</DialogDescription>
        </DialogHeader>
        <Tabs value={mode} onValueChange={(v) => setMode(v as "design" | "clone")}>
          <TabsList variant="line" className="w-full">
            <TabsTrigger value="design" className="flex-1 gap-2"><Wand2 className="size-4" /> Design</TabsTrigger>
            <TabsTrigger value="clone" className="flex-1 gap-2"><Mic className="size-4" /> Clone</TabsTrigger>
          </TabsList>
          <TabsContent value="design" className="mt-5 space-y-4">
            <Field label="Voice description" hint="Be specific, e.g. “Mature male, calm and authoritative, warm tone, moderate pace”. One-word descriptions can sound weak.">
              <Textarea rows={3} className="rounded-2xl" value={control} onChange={(e) => setControl(e.target.value)} />
            </Field>
          </TabsContent>
          <TabsContent value="clone" className="mt-5 space-y-4">
            <Field label="Recording" hint="Your own voice or a speaker who consented. 5–30 s, clean, no background noise.">
              <Input type="file" accept="audio/*" className={fileCls} onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
            </Field>
            <Field label="What is said in the recording" hint="Exact words give the closest clone. Optional but recommended.">
              <Textarea rows={2} className="rounded-2xl" value={transcript} onChange={(e) => setTranscript(e.target.value)} />
            </Field>
            <Field label="Default style (optional)" hint="Ignored when a transcript is given.">
              <Input className="h-11 rounded-full" value={control} onChange={(e) => setControl(e.target.value)} />
            </Field>
          </TabsContent>
        </Tabs>

        <div className="space-y-3 rounded-2xl border bg-muted/40 p-4">
          <Field label="Try it first" hint="Nothing is stored — the recording is used for this preview only, then discarded.">
            <Input className="h-11 rounded-full bg-background" value={previewText} onChange={(e) => setPreviewText(e.target.value)} />
          </Field>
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
