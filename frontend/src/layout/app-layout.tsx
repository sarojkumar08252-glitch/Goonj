import { useEffect, useState } from "react"
import { NavLink, Outlet, useLocation } from "react-router-dom"
import { AudioLines, BookOpen, Library, Activity, GraduationCap, KeyRound, Mic } from "lucide-react"
import {
  Sidebar, SidebarContent, SidebarFooter, SidebarGroup, SidebarGroupContent, SidebarGroupLabel, SidebarHeader,
  SidebarInset, SidebarMenu, SidebarMenuButton, SidebarMenuItem, SidebarProvider, SidebarRail, SidebarTrigger,
} from "@/components/ui/sidebar"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"

const NAV = [
  { to: "/", label: "Studio", icon: Mic, title: "Studio", sub: "Generate speech with any saved voice" },
  { to: "/voices", label: "Voices", icon: Library, title: "Voices", sub: "Design, clone and manage voices" },
  { to: "/train", label: "Train", icon: GraduationCap, title: "Train", sub: "Fine-tune a voice with LoRA" },
  { to: "/keys", label: "API keys", icon: KeyRound, title: "API keys", sub: "Create your key and see its usage" },
  { to: "/usage", label: "Usage", icon: Activity, title: "Usage", sub: "Requests per API key" },
  { to: "/api", label: "API", icon: BookOpen, title: "API", sub: "ElevenLabs-compatible endpoints" },
]

type Health = { status: string; model_loaded: boolean; pending: number; max_queue: number }

function useHealth() {
  const [h, setH] = useState<Health | null>(null)
  const [down, setDown] = useState(false)
  useEffect(() => {
    let alive = true
    const tick = async () => {
      try {
        const r = await fetch("/health")
        if (!r.ok) throw new Error()
        const d = (await r.json()) as Health
        if (alive) { setH(d); setDown(false) }
      } catch {
        if (alive) setDown(true)
      }
    }
    void tick()
    const t = setInterval(tick, 8000)
    return () => { alive = false; clearInterval(t) }
  }, [])
  return { h, down }
}

function StatusDot({ down, ready }: { down: boolean; ready: boolean }) {
  const color = down ? "bg-red-500" : ready ? "bg-emerald-500" : "bg-amber-500"
  return <span className={`inline-block size-2 rounded-full ${color}`} />
}

export default function AppLayout() {
  const { pathname } = useLocation()
  const { h, down } = useHealth()
  const current = NAV.find((n) => (n.to === "/" ? pathname === "/" : pathname.startsWith(n.to))) ?? NAV[0]
  const label = down ? "API offline" : h ? (h.model_loaded ? (h.pending ? `${h.pending} in queue` : "Ready") : "Loading model…") : "Connecting…"

  return (
    <TooltipProvider>
      <SidebarProvider>
        <Sidebar collapsible="icon">
          <SidebarHeader>
            <div className="flex items-center gap-3 px-1 py-1.5">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-black text-white">
                <AudioLines className="size-5" />
              </div>
              <div className="min-w-0 group-data-[collapsible=icon]:hidden">
                <div className="text-base font-semibold leading-tight">Goonj</div>
                <div className="text-xs text-muted-foreground">Voice studio</div>
              </div>
            </div>
          </SidebarHeader>
          <SidebarContent>
            <SidebarGroup>
              <SidebarGroupLabel>Workspace</SidebarGroupLabel>
              <SidebarGroupContent>
                <SidebarMenu>
                  {NAV.map((n) => (
                    <SidebarMenuItem key={n.to}>
                      <SidebarMenuButton
                        tooltip={n.label}
                        isActive={n.to === current.to}
                        render={<NavLink to={n.to} end={n.to === "/"} />}
                      >
                        <n.icon />
                        <span>{n.label}</span>
                      </SidebarMenuButton>
                    </SidebarMenuItem>
                  ))}
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          </SidebarContent>
          <SidebarFooter>
            <div className="flex items-center gap-2 rounded-lg border bg-background px-3 py-2 text-xs group-data-[collapsible=icon]:hidden">
              <StatusDot down={down} ready={!!h?.model_loaded} />
              <span className="font-medium">{label}</span>
            </div>
          </SidebarFooter>
          <SidebarRail />
        </Sidebar>

        <SidebarInset>
          <header className="sticky top-0 z-10 flex h-16 shrink-0 items-center gap-3 border-b bg-background/80 px-4 backdrop-blur">
            <SidebarTrigger />
            <div className="h-5 w-px bg-border" />
            <div className="min-w-0">
              <h1 className="truncate text-base font-semibold leading-tight">{current.title}</h1>
              <p className="hidden truncate text-xs text-muted-foreground sm:block">{current.sub}</p>
            </div>
            <div className="ml-auto flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs">
              <StatusDot down={down} ready={!!h?.model_loaded} /> {label}
            </div>
          </header>
          <main className="flex-1 bg-muted/30 p-4 md:p-8">
            <div className="mx-auto max-w-6xl"><Outlet /></div>
          </main>
        </SidebarInset>
        <Toaster richColors position="top-center" />
      </SidebarProvider>
    </TooltipProvider>
  )
}
