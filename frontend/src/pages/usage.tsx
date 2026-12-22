import { useCallback, useEffect, useRef, useState } from "react"
import { KeyRound, Loader2, RefreshCw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { api, fmtTime } from "@/lib/api"

type KeyRow = {
  key: string; requests: number; fulfilled: number; rejected_429: number; client_errors_4xx: number
  server_errors_5xx: number; success_rate: number | null; characters: number; audio_seconds: number
  latency_avg_s: number | null; latency_p95_s: number | null; last_request: string; last_epoch: number
}
type Usage = { window: string; in_flight_now: number; max_queue: number; keys: KeyRow[] }
type Owner = {
  key_id: string; name: string; email: string; prefix: string; created: string; revoked: boolean
  requests: number; fulfilled: number; characters: number; audio_seconds: number; last_request: string | null; last_epoch: number | null; created_epoch: number
}
type Recent = { epoch: number; error: string | null; date: string; ts: string; key: string; endpoint: string; voice_id: string | null; status: number; chars: number; audio_sec: number; latency_s: number }
type Point = { epoch: number; time: string; key: string; requests: number; fulfilled: number }

const WINDOWS = [
  { value: "1h", label: "Last hour" }, { value: "24h", label: "Last 24 hours" },
  { value: "7d", label: "Last 7 days" }, { value: "all", label: "All time" },
]
const n = (v: number) => v.toLocaleString()

function Kpi({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <Card>
      <CardHeader className="pb-1"><CardDescription>{label}</CardDescription></CardHeader>
      <CardContent>
        <div className="text-3xl font-semibold tabular-nums">{value}</div>
        {sub && <div className="mt-1 text-xs text-muted-foreground">{sub}</div>}
      </CardContent>
    </Card>
  )
}

export default function UsagePage() {
  const [adminKey, setAdminKey] = useState(localStorage.getItem("goonj_admin_key") ?? "")
  const [draft, setDraft] = useState(adminKey)
  const [win, setWin] = useState("24h")
  const [auto, setAuto] = useState(true)
  const [data, setData] = useState<Usage | null>(null)
  const [points, setPoints] = useState<Point[]>([])
  const [owners, setOwners] = useState<Owner[]>([])
  const [recent, setRecent] = useState<Recent[]>([])
  const [failedOnly, setFailedOnly] = useState(false)
  const [logLevel, setLogLevel] = useState("all")
  const [logLines, setLogLines] = useState<string[]>([])
  const [user, setUser] = useState("")   // "" = all users, else a key label ("Name (id)")
  const [signup, setSignup] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const load = useCallback(async () => {
    if (!adminKey) return
    setLoading(true)
    try {
      const headers = { "x-admin-key": adminKey }
      const bucket = win === "1h" ? "minute" : win === "24h" ? "hour" : "day"
      const k = user ? `&key=${encodeURIComponent(user)}` : ""
      const [u, t, o, rc, lg] = await Promise.all([
        api<Usage>(`/admin/usage?window=${win}`, { headers }),
        api<Point[]>(`/admin/usage/timeline?window=${win}&bucket=${bucket}${k}`, { headers }),
        api<{ signup_enabled: boolean; keys: Owner[] }>("/admin/keys", { headers }),
        api<Recent[]>(`/admin/recent?limit=50&window=${win}${k}${failedOnly ? "&failed=true" : ""}`, { headers }),
        api<{ lines: string[] }>(`/admin/logs?lines=300&level=${logLevel}`, { headers }),
      ])
      setLogLines(lg.lines)
      setData(u); setPoints(t); setRecent(rc); setOwners(o.keys); setSignup(o.signup_enabled); setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load usage")
      setData(null)
    } finally {
      setLoading(false)
    }
  }, [adminKey, win, user, failedOnly, logLevel])

  const logRef = useRef<HTMLPreElement>(null)
  useEffect(() => { if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight }, [logLines])
  useEffect(() => { void load() }, [load])
  useEffect(() => {
    if (!auto || !adminKey) return
    const t = setInterval(() => void load(), 10000)
    return () => clearInterval(t)
  }, [auto, adminKey, load])

  async function setRevoked(id: string, revoke: boolean) {
    if (revoke && !window.confirm("Switch this key off? Apps using it stop working immediately.")) return
    try {
      await api(`/admin/keys/${id}/${revoke ? "revoke" : "restore"}`, { method: "POST", headers: { "x-admin-key": adminKey } })
      void load()
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed")
    }
  }

  function saveKey() {
    localStorage.setItem("goonj_admin_key", draft.trim())
    setAdminKey(draft.trim())
  }

  if (!adminKey || error) {
    return (
      <Card className="mx-auto max-w-md">
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><KeyRound className="size-5" /> Admin key</CardTitle>
          <CardDescription>
            Usage data is protected. Enter the server's admin key (GOONJ_ADMIN_KEY). It is kept in this browser only.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <Input type="password" className="h-11 rounded-full" placeholder="adm_…" value={draft} onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && saveKey()} />
          {error && <p className="text-sm text-red-600">{error}</p>}
          <Button className="h-11 w-full rounded-full" onClick={saveKey}>Unlock usage</Button>
        </CardContent>
      </Card>
    )
  }

  const allRows = data?.keys ?? []
  const rows = user ? allRows.filter((r) => r.key === user) : allRows
  // user filter options: everyone who made requests in this window + every self-service key owner
  const who = new Map<string, string>()
  for (const r of allRows) who.set(r.key, r.key)
  for (const o of owners) who.set(`${o.name} (${o.key_id})`, `${o.name} · ${o.email}${o.revoked ? " (revoked)" : ""}`)
  const userItems = [{ value: "", label: "All users" }, ...[...who.entries()].map(([value, label]) => ({ value, label }))]
  const total = rows.reduce((s, r) => s + r.requests, 0)
  const ok = rows.reduce((s, r) => s + r.fulfilled, 0)
  const failed = total - ok
  const f429 = rows.reduce((s, r) => s + r.rejected_429, 0)
  const f4xx = rows.reduce((s, r) => s + r.client_errors_4xx, 0)
  const f5xx = rows.reduce((s, r) => s + r.server_errors_5xx, 0)
  const audio = rows.reduce((s, r) => s + r.audio_seconds, 0)
  const chars = rows.reduce((s, r) => s + r.characters, 0)

  // timeline: sum per time bucket
  const buckets = new Map<number, { req: number; ok: number }>()
  for (const p of points) {
    const b = buckets.get(p.epoch) ?? { req: 0, ok: 0 }
    b.req += p.requests; b.ok += p.fulfilled
    buckets.set(p.epoch, b)
  }
  const series = [...buckets.entries()]
  const peak = Math.max(1, ...series.map(([, v]) => v.req))

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-3">
        <Select items={WINDOWS} value={win} onValueChange={(v) => setWin(v as string)}>
          <SelectTrigger className="h-10 w-48 rounded-full px-4"><SelectValue /></SelectTrigger>
          <SelectContent>{WINDOWS.map((w) => <SelectItem key={w.value} value={w.value}>{w.label}</SelectItem>)}</SelectContent>
        </Select>
        <Select items={userItems} value={user} onValueChange={(v) => setUser(v as string)}>
          <SelectTrigger className="h-10 w-64 rounded-full px-4"><SelectValue /></SelectTrigger>
          <SelectContent>{userItems.map((w) => <SelectItem key={w.value || "all"} value={w.value}>{w.label}</SelectItem>)}</SelectContent>
        </Select>
        <Button variant="outline" className="rounded-full" onClick={() => void load()}>
          {loading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />} Refresh
        </Button>
        <div className="flex items-center gap-2 text-sm">Auto-refresh <Switch checked={auto} onCheckedChange={setAuto} /></div>
        <Button variant="ghost" className="ml-auto rounded-full text-muted-foreground" onClick={() => { localStorage.removeItem("goonj_admin_key"); setAdminKey(""); setDraft("") }}>
          Lock
        </Button>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
        <Kpi label="Requests" value={n(total)} sub={`${data?.in_flight_now ?? 0} in flight now · queue ${data?.max_queue ?? "-"}`} />
        <Kpi label="Fulfilled" value={n(ok)} sub={total ? `${((ok / total) * 100).toFixed(1)}% success` : "—"} />
        <Kpi label="Failed" value={n(failed)} sub={failed ? `${f5xx} server error · ${f4xx} bad request · ${f429} queue full` : "none"} />
        <Kpi label="Audio generated" value={`${(audio / 60).toFixed(1)} min`} sub={`${n(Math.round(audio))} seconds`} />
        <Kpi label="Characters" value={n(chars)} />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Requests over time</CardTitle>
          <CardDescription>Dark = fulfilled, light = all requests.</CardDescription>
        </CardHeader>
        <CardContent>
          {series.length === 0 ? (
            <div className="py-10 text-center text-sm text-muted-foreground">No requests in this window.</div>
          ) : (
            <div className="flex h-40 items-end justify-start gap-1.5">
              {series.map(([t, v]) => (
                <div key={t} className="group relative flex h-full max-w-14 min-w-2 flex-1 flex-col justify-end" title={`${fmtTime(t)}: ${v.ok}/${v.req} fulfilled`}>
                  <div className="w-full rounded-t bg-black/15" style={{ height: `${(v.req / peak) * 100}%` }}>
                    <div className="w-full rounded-t bg-black" style={{ height: `${v.req ? (v.ok / v.req) * 100 : 0}%` }} />
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>API key owners</CardTitle>
          <CardDescription>Keys people created themselves on the API keys page{signup ? "" : " (sign-up is switched off on this server)"}. Revoke stops a key at once.</CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead><TableHead>Email</TableHead><TableHead>Key</TableHead><TableHead>Created</TableHead>
                <TableHead className="text-right">Requests</TableHead><TableHead className="text-right">Characters</TableHead>
                <TableHead className="text-right">Audio</TableHead><TableHead className="text-right">Last</TableHead><TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {owners.map((o) => (
                <TableRow key={o.key_id} className={o.revoked ? "opacity-50" : ""}>
                  <TableCell className="font-medium">{o.name}</TableCell>
                  <TableCell className="text-xs">{o.email}</TableCell>
                  <TableCell className="font-mono text-xs">{o.prefix}… <span className="text-muted-foreground">({o.key_id})</span></TableCell>
                  <TableCell className="text-xs text-muted-foreground">{fmtTime(o.created_epoch)}</TableCell>
                  <TableCell className="text-right tabular-nums">{n(o.requests)}</TableCell>
                  <TableCell className="text-right tabular-nums">{n(o.characters)}</TableCell>
                  <TableCell className="text-right tabular-nums">{(o.audio_seconds / 60).toFixed(1)} min</TableCell>
                  <TableCell className="text-right text-xs text-muted-foreground">{fmtTime(o.last_epoch)}</TableCell>
                  <TableCell className="text-right">
                    <Button variant="ghost" size="sm" className="rounded-full" onClick={() => void setRevoked(o.key_id, !o.revoked)}>{o.revoked ? "Restore" : "Revoke"}</Button>
                  </TableCell>
                </TableRow>
              ))}
              {owners.length === 0 && <TableRow><TableCell colSpan={9} className="py-8 text-center text-muted-foreground">No self-service keys yet.</TableCell></TableRow>}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Recent requests{user ? ` — ${who.get(user) ?? user}` : ""}</CardTitle>
          <CardDescription className="flex flex-wrap items-center gap-4">
            <span>Latest 50 in this window{user ? " from the selected user only" : ""}.</span>
            <span className="flex items-center gap-2">Failed only <Switch checked={failedOnly} onCheckedChange={setFailedOnly} /></span>
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Time</TableHead>{!user && <TableHead>User</TableHead>}<TableHead>Endpoint</TableHead><TableHead>Voice</TableHead>
                <TableHead className="text-right">Status</TableHead><TableHead className="text-right">Chars</TableHead>
                <TableHead className="text-right">Audio</TableHead><TableHead className="text-right">Time taken</TableHead><TableHead>Reason</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {recent.map((r, i) => (
                <TableRow key={i}>
                  <TableCell className="text-xs whitespace-nowrap">{fmtTime(r.epoch)}</TableCell>
                  {!user && <TableCell className="text-xs">{r.key}</TableCell>}
                  <TableCell className="font-mono text-xs">{r.endpoint.replace("/v1/", "")}</TableCell>
                  <TableCell className="text-xs">{r.voice_id ?? "—"}</TableCell>
                  <TableCell className={`text-right tabular-nums ${r.status >= 400 ? "text-red-600" : "text-emerald-700"}`}>{r.status}</TableCell>
                  <TableCell className="text-right tabular-nums">{n(r.chars)}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.audio_sec.toFixed(1)}s</TableCell>
                  <TableCell className="text-right tabular-nums">{r.latency_s.toFixed(2)}s</TableCell>
                  <TableCell className="max-w-72 truncate text-xs text-red-600" title={r.error ?? ""}>{r.status >= 400 ? (r.error ?? "—") : ""}</TableCell>
                </TableRow>
              ))}
              {recent.length === 0 && <TableRow><TableCell colSpan={9} className="py-8 text-center text-muted-foreground">No requests.</TableCell></TableRow>}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Server log</CardTitle>
          <CardDescription className="flex flex-wrap items-center gap-3">
            <span>Newest at the bottom. Saved in usage/server.log, so it survives restarts. Times in the log are server time (UTC).</span>
            <Select items={[{ value: "all", label: "Everything" }, { value: "warn", label: "Warnings & errors only" }]} value={logLevel} onValueChange={(v) => setLogLevel(v as string)}>
              <SelectTrigger className="h-8 w-52 rounded-full px-3 text-xs"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">Everything</SelectItem>
                <SelectItem value="warn">Warnings &amp; errors only</SelectItem>
              </SelectContent>
            </Select>
          </CardDescription>
        </CardHeader>
        <CardContent>
          <pre ref={logRef} className="max-h-96 overflow-auto rounded-2xl bg-neutral-950 p-4 text-xs leading-relaxed text-neutral-200" data-testid="server-log">
            {logLines.length ? logLines.join("\n") : "No log lines yet."}
          </pre>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>By API key</CardTitle>
          <CardDescription>“Rejected” = queue full (429). Latency includes time spent waiting in the queue.</CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Key</TableHead><TableHead className="text-right">Requests</TableHead><TableHead className="text-right">Fulfilled</TableHead>
                <TableHead className="text-right">Rejected</TableHead><TableHead className="text-right">4xx</TableHead><TableHead className="text-right">5xx</TableHead>
                <TableHead className="text-right">Success</TableHead><TableHead className="text-right">Audio</TableHead>
                <TableHead className="text-right">Avg</TableHead><TableHead className="text-right">p95</TableHead><TableHead className="text-right">Last</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={r.key}>
                  <TableCell className="font-medium">{r.key}</TableCell>
                  <TableCell className="text-right tabular-nums">{n(r.requests)}</TableCell>
                  <TableCell className="text-right tabular-nums text-emerald-700">{n(r.fulfilled)}</TableCell>
                  <TableCell className="text-right tabular-nums">{n(r.rejected_429)}</TableCell>
                  <TableCell className="text-right tabular-nums">{n(r.client_errors_4xx)}</TableCell>
                  <TableCell className={`text-right tabular-nums ${r.server_errors_5xx ? "font-semibold text-red-600" : ""}`}>{n(r.server_errors_5xx)}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.success_rate ?? "—"}{r.success_rate !== null && "%"}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.audio_seconds}s</TableCell>
                  <TableCell className="text-right tabular-nums">{r.latency_avg_s ?? "—"}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.latency_p95_s ?? "—"}</TableCell>
                  <TableCell className="text-right text-xs text-muted-foreground">{fmtTime(r.last_epoch)}</TableCell>
                </TableRow>
              ))}
              {rows.length === 0 && (
                <TableRow><TableCell colSpan={11} className="py-10 text-center text-muted-foreground">No requests in this window.</TableCell></TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  )
}
