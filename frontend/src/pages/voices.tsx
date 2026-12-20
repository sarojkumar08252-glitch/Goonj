import { useState } from "react"
import { Link } from "react-router-dom"
import { toast } from "sonner"
import { Check, Copy, Mic, Play, Plus, Trash2, Wand2 } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "@/components/ui/card"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"
import { CreateVoiceDialog } from "@/components/create-voice-dialog"
import { useVoices } from "@/hooks/use-voices"
import type { Voice } from "@/lib/api"

export default function Voices() {
  const { voices, loading, remove } = useVoices()
  const [dialog, setDialog] = useState(false)
  const [toDelete, setToDelete] = useState<Voice | null>(null)
  const [copied, setCopied] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)

  async function copyId(id: string) {
    await navigator.clipboard.writeText(id)
    setCopied(id)
    setTimeout(() => setCopied((c) => (c === id ? null : c)), 1500)
  }

  async function confirmDelete() {
    if (!toDelete) return
    setDeleting(true)
    try {
      await remove(toDelete.voice_id)
      toast.success("Voice deleted")
      setToDelete(null)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Delete failed")
    } finally {
      setDeleting(false)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <p className="text-sm text-muted-foreground">{voices.length} voice{voices.length === 1 ? "" : "s"} · generate with any of them by voice ID.</p>
        <Button className="rounded-full" onClick={() => setDialog(true)}><Plus className="size-4" /> New voice</Button>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {loading && Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-48 rounded-2xl" />)}
        {voices.map((v) => (
          <Card key={v.voice_id}>
            <CardHeader>
              <div className="flex items-start justify-between gap-2">
                <CardTitle className="truncate">{v.name}</CardTitle>
                <Badge variant="secondary" className="shrink-0 gap-1">
                  {v.type === "clone" ? <Mic className="size-3" /> : <Wand2 className="size-3" />}
                  {v.type === "clone" ? "Cloned" : v.type === "finetuned" ? "Fine-tuned" : "Designed"}
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="space-y-3">
              <p className="line-clamp-3 min-h-12 text-sm text-muted-foreground">
                {v.control ? `“${v.control}”` : v.description || "No description."}
              </p>
              <button
                onClick={() => copyId(v.voice_id)}
                className="flex w-full items-center justify-between gap-2 rounded-lg border bg-muted/40 px-3 py-2 font-mono text-xs hover:bg-muted"
                title="Copy voice ID"
              >
                <span className="truncate">{v.voice_id}</span>
                {copied === v.voice_id ? <Check className="size-3.5 shrink-0" /> : <Copy className="size-3.5 shrink-0" />}
              </button>
            </CardContent>
            <CardFooter className="gap-2">
              <Button className="flex-1 rounded-full" nativeButton={false} render={<Link to={`/?voice=${v.voice_id}`} />}>
                <Play className="size-4" /> Use in Studio
              </Button>
              {v.category === "cloned" && (
                <Button variant="outline" size="icon" className="rounded-full" aria-label="Delete voice" onClick={() => setToDelete(v)}>
                  <Trash2 className="size-4" />
                </Button>
              )}
            </CardFooter>
          </Card>
        ))}
        {!loading && voices.length === 0 && (
          <Card className="sm:col-span-2 xl:col-span-3"><CardContent className="py-12 text-center text-muted-foreground">No voices yet. Create your first one.</CardContent></Card>
        )}
      </div>

      <CreateVoiceDialog open={dialog} onOpenChange={setDialog} />

      <Dialog open={!!toDelete} onOpenChange={(o) => !o && setToDelete(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Delete “{toDelete?.name}”?</DialogTitle>
            <DialogDescription>
              The saved recording is removed and its voice ID stops working. Any app still using this ID will get a 404.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" className="rounded-full" onClick={() => setToDelete(null)}>Cancel</Button>
            <Button disabled={deleting} className="rounded-full bg-red-600 text-white hover:bg-red-700" onClick={confirmDelete}>
              {deleting ? "Deleting…" : "Delete voice"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
