import { Eraser, Sparkles, Undo2 } from "lucide-react"
import { useState } from "react"
import { Button } from "@/components/ui/button"
import { applyStyle, autoPauses, autoTone, clearStyles, insertAt, type Edit } from "@/lib/script"

type Chip = { label: string; hint?: string }
const PAUSES: (Chip & { text: string })[] = [
  { label: "Short ,", text: ", ", hint: "Small breath" },
  { label: "Medium .", text: ". ", hint: "Sentence pause" },
  { label: "Long …", text: "... ", hint: "Longer, thoughtful pause" },
  { label: "Dramatic —", text: " —— ", hint: "Dramatic pause" },
  { label: "New paragraph", text: "\n\n", hint: "Paragraph break" },
]
const EXACT = ["0.3", "0.5", "1", "2"]
const FADES = ["1", "2", "3"]
const TONE: Chip[] = ["Excited", "Calm", "Warm", "Friendly", "Confident", "Serious", "Sad", "Whisper"].map((label) => ({ label }))
const PITCH: Chip[] = [{ label: "Higher pitch" }, { label: "Lower pitch" }, { label: "Deep voice" }]
const PACE: Chip[] = [{ label: "Fast-paced" }, { label: "Slow" }, { label: "Slightly slow" }]
const ENDING: Chip[] = [
  { label: "Falling tone at the end" }, { label: "Soft ending" }, { label: "Conclusive ending" },
]

const chip = "h-7 rounded-full px-3 text-xs font-normal"

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1.5">
      <div className="text-[11px] font-medium tracking-wide text-muted-foreground uppercase">{title}</div>
      <div className="flex flex-wrap gap-1.5">{children}</div>
    </div>
  )
}

export function ScriptToolbar({
  getSelection, onEdit,
}: {
  getSelection: () => { value: string; start: number; end: number }
  onEdit: (e: Edit) => void
}) {
  // mousedown preventDefault keeps the textarea focused, so the selection survives the click
  const keep = (e: React.MouseEvent) => e.preventDefault()
  const run = (f: (v: string, s: number, e: number) => Edit) => () => {
    const { value, start, end } = getSelection()
    onEdit(f(value, start, end))
  }
  const [undo, setUndo] = useState<string | null>(null)
  const auto = (f: (v: string) => string) => () => {
    const { value } = getSelection()
    const next = f(value)
    if (next === value) return
    setUndo(value)
    onEdit({ value: next, start: next.length, end: next.length })
  }
  const style = (c: Chip) => (
    <Button key={c.label} type="button" variant="outline" size="sm" className={chip} onMouseDown={keep}
      onClick={run((v, s, e) => applyStyle(v, s, e, c.label))}>{c.label}</Button>
  )

  return (
    <div className="space-y-3 rounded-2xl border bg-muted/40 p-3">
      <Group title="Automatic (whole script)">
        <Button type="button" variant="outline" size="sm" className={chip} title="Short pause after every sentence, longer between paragraphs" onMouseDown={keep}
          onClick={auto(autoPauses)}><Sparkles className="size-3" /> Add pauses</Button>
        <Button type="button" variant="outline" size="sm" className={chip} title="Lines ending with ! get the Excited tone" onMouseDown={keep}
          onClick={auto(autoTone)}><Sparkles className="size-3" /> Add tone from “!”</Button>
        {undo !== null && (
          <Button type="button" variant="ghost" size="sm" className={`${chip} text-muted-foreground`} onMouseDown={keep}
            onClick={() => { onEdit({ value: undo, start: undo.length, end: undo.length }); setUndo(null) }}><Undo2 className="size-3" /> Undo</Button>
        )}
      </Group>
      <Group title="Pauses (at cursor)">
        {PAUSES.map((p) => (
          <Button key={p.label} type="button" variant="outline" size="sm" className={chip} title={p.hint} onMouseDown={keep}
            onClick={run((v, s, e) => insertAt(v, s, e, p.text))}>{p.label}</Button>
        ))}
        <span className="mx-1 self-center text-xs text-muted-foreground">exact:</span>
        {EXACT.map((sec) => (
          <Button key={sec} type="button" size="sm" className={`${chip} bg-black text-white hover:bg-neutral-800`} onMouseDown={keep}
            onClick={run((v, s, e) => insertAt(v, s, e, ` [pause ${sec}] `))}>{sec} s</Button>
        ))}
      </Group>
      <Group title="Fade-out (after the line)">
        {FADES.map((sec) => (
          <Button key={sec} type="button" variant="outline" size="sm" className={chip} title="The line before this tag fades out to silence" onMouseDown={keep}
            onClick={run((v, s, e) => insertAt(v, s, e, ` [fade ${sec}] `))}>Fade {sec} s</Button>
        ))}
      </Group>
      <Group title="Tone (applies to the selected / current line)">{TONE.map(style)}</Group>
      <Group title="Pitch">{PITCH.map(style)}</Group>
      <Group title="Pace">{PACE.map(style)}</Group>
      <Group title="Ending the speech">
        {ENDING.map(style)}
        <Button type="button" variant="ghost" size="sm" className={`${chip} text-muted-foreground`} onMouseDown={keep}
          onClick={run((v, s, e) => clearStyles(v, s, e))}><Eraser className="size-3" /> Clear line style</Button>
        <Button type="button" variant="ghost" size="sm" className={`${chip} text-muted-foreground`} onMouseDown={keep}
          onClick={run((v, s, e) => clearStyles(v, s, e, true))}>Clear all styles</Button>
      </Group>
      <Group title="Punctuation">
        <Button type="button" variant="outline" size="sm" className={chip} title="Rising pitch" onMouseDown={keep}
          onClick={run((v, s, e) => insertAt(v, s, e, "? "))}>Question ?</Button>
        <Button type="button" variant="outline" size="sm" className={chip} title="Energy / higher pitch" onMouseDown={keep}
          onClick={run((v, s, e) => insertAt(v, s, e, "! "))}>Emphasis !</Button>
      </Group>
    </div>
  )
}
