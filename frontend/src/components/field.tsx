import { Label } from "@/components/ui/label"
import { Slider } from "@/components/ui/slider"
import { Switch } from "@/components/ui/switch"

export function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-2">
      <Label className="text-sm font-medium">{label}</Label>
      {children}
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  )
}

export function SliderRow({
  label, value, onChange, min, max, step, fmt,
}: { label: string; value: number; onChange: (v: number) => void; min: number; max: number; step: number; fmt: (v: number) => string }) {
  return (
    <Field label={label}>
      <div className="flex items-center gap-4">
        <Slider
          className="flex-1" min={min} max={max} step={step} value={[value]}
          onValueChange={(v) => onChange(Array.isArray(v) ? v[0] : (v as number))}
        />
        <span className="w-20 rounded-full border bg-background py-1.5 text-center text-sm tabular-nums">{fmt(value)}</span>
      </div>
    </Field>
  )
}

export function ToggleRow({ title, desc, checked, onChange }: { title: string; desc: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <div className="flex items-center justify-between gap-4 py-3">
      <div>
        <div className="text-sm font-medium">{title}</div>
        <div className="text-xs text-muted-foreground">{desc}</div>
      </div>
      <Switch checked={checked} onCheckedChange={onChange} />
    </div>
  )
}

export const fileCls =
  "h-11 rounded-full file:mr-3 file:rounded-full file:border-0 file:bg-muted file:px-3 file:py-1 file:text-sm file:font-medium"
