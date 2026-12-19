import { useState } from "react"
import { toast } from "sonner"
import { Loader2, Mic, Sparkles, Wand2 } from "lucide-react"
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

  async function save() {
    if (!name.trim()) return toast.error("Give the voice a name.")
    if (mode === "design" && !control.trim()) return toast.error("Describe the voice you want.")
    if (mode === "clone" && !file) return toast.error("Upload a recording to clone.")
    const fd = new FormData()
    fd.append("name", name.trim())
    if (mode === "design") {
      fd.append("control", control.trim())
    } else {
      fd.append("files", file as File)
      if (transcript.trim()) fd.append("prompt_text", transcript.trim())
      if (control.trim()) fd.append("control", control.trim())
    }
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
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>New voice</DialogTitle>
          <DialogDescription>Design a voice from a description, or clone one from a recording. You get a voice ID to use anywhere.</DialogDescription>
        </DialogHeader>
        <Tabs value={mode} onValueChange={(v) => setMode(v as "design" | "clone")}>
          <TabsList variant="line" className="w-full">
            <TabsTrigger value="design" className="flex-1 gap-2"><Wand2 className="size-4" /> Design</TabsTrigger>
            <TabsTrigger value="clone" className="flex-1 gap-2"><Mic className="size-4" /> Clone</TabsTrigger>
          </TabsList>
          <TabsContent value="design" className="mt-5 space-y-4">
            <Field label="Voice description" hint="E.g. “Mature male, calm and authoritative, warm tone, moderate pace”.">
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
        <Field label="Voice name">
          <Input className="h-11 rounded-full" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Narrator" />
        </Field>
        <Button disabled={saving} onClick={save} className="h-11 w-full rounded-full">
          {saving ? <Loader2 className="size-4 animate-spin" /> : <Sparkles className="size-4" />} Save voice
        </Button>
      </DialogContent>
    </Dialog>
  )
}
