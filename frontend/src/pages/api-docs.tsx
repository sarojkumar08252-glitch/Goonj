import { useState } from "react"
import { Check, Copy } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { API_PUBLIC } from "@/lib/api"

function Code({ code }: { code: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="relative">
      <Button
        variant="outline" size="sm" className="absolute top-2 right-2 rounded-full bg-background"
        onClick={async () => { await navigator.clipboard.writeText(code); setCopied(true); setTimeout(() => setCopied(false), 1500) }}
      >
        {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />} {copied ? "Copied" : "Copy"}
      </Button>
      <pre className="overflow-auto rounded-2xl bg-muted/50 p-4 pr-24 font-mono text-[13px] leading-6 whitespace-pre-wrap">{code}</pre>
    </div>
  )
}

const ENDPOINTS: [string, string, string][] = [
  ["POST", "/v1/text-to-speech/{voice_id}", "Generate speech. Returns audio bytes."],
  ["POST", "/v1/text-to-speech/{voice_id}/stream", "Same, delivered as a chunked stream."],
  ["POST", "/v1/voices/add", "Save a voice once (clone from audio, or design from a description). Returns voice_id."],
  ["GET", "/v1/voices", "List saved voices."],
  ["GET", "/v1/voices/{voice_id}", "Get one voice."],
  ["DELETE", "/v1/voices/{voice_id}", "Delete a saved voice."],
  ["GET", "/v1/models", "List models."],
]
const SETTINGS: [string, string, string][] = [
  ["speed", "0.5 – 2.0", "Speaking pace. 1.0 is normal."],
  ["control", "text", "Style for this request, e.g. “calm, slow, falling tone at the end”."],
  ["ambience / ambience_db", "bool / −45 … −10", "Quiet room tone under the voice, relative to the voice level."],
  ["cfg_value", "1.0 – 3.0", "Guidance strength."],
  ["inference_timesteps", "1 – 50", "Quality vs. speed."],
  ["devanagari", "bool", "Opt-in. Roman (English-letter) words are written in Devanagari before speaking, e.g. Abhinav → अभिनव. Rule-based best guess; known names are exact. [tags] and (style) markup are left alone."],
  ["name_sentence", "bool", "Opt-in. A bare short text (up to 3 words) is spoken as “नमस्ते <text> जी।”. Much clearer names, but the audio contains the greeting."],
  ["quality_gate / quality_retries", "bool / 1 – 5", "Opt-in. Whisper listens to each piece and redoes it on another seed (up to quality_retries, default 2) when the words do not match. Slower; use when names or words come out wrong."],
  ["stability, similarity_boost, style", "—", "Accepted for ElevenLabs compatibility; no effect."],
]
const SCRIPT_EXAMPLE = `(Excited, higher pitch)Namaste doston! Aaj ka din bahut khaas hai. [pause 0.5] Taiyaar ho?

(Calm, low and slow)Chaliye shuru karte hain... [pause 1]
(Warm, soft ending, falling tone at the end)Dhanyavaad.`
const FORMATS = "mp3_44100_128 (default), mp3_*, pcm_16000, pcm_24000, pcm_44100, ulaw_8000, wav_*"

export default function ApiDocs() {
  const gen = `curl -X POST "${API_PUBLIC}/v1/text-to-speech/VOICE_ID?output_format=mp3_44100_128" \\
  -H "xi-api-key: YOUR_API_KEY" -H "content-type: application/json" \\
  -d '{"text": "Namaste, aap kaise hain?", "seed": 42, "voice_settings": {"speed": 1.0, "cfg_value": 1.5}}' \\
  --output out.mp3`
  const genPy = `import requests

r = requests.post(
    "${API_PUBLIC}/v1/text-to-speech/VOICE_ID",
    params={"output_format": "mp3_44100_128"},
    headers={"xi-api-key": "YOUR_API_KEY"},
    json={"text": "Namaste, aap kaise hain?", "seed": 42, "voice_settings": {"speed": 1.0, "cfg_value": 1.5}},
)
r.raise_for_status()
open("out.mp3", "wb").write(r.content)`
  const genJs = `const res = await fetch("${API_PUBLIC}/v1/text-to-speech/VOICE_ID?output_format=mp3_44100_128", {
  method: "POST",
  headers: { "xi-api-key": "YOUR_API_KEY", "content-type": "application/json" },
  body: JSON.stringify({ text: "Namaste, aap kaise hain?", seed: 42, voice_settings: { speed: 1.0, cfg_value: 1.5 } }),
});
const audio = await res.blob();`
  const clone = `# Clone: upload a recording once, get a voice_id
curl -X POST ${API_PUBLIC}/v1/voices/add -H "xi-api-key: YOUR_API_KEY" \\
  -F name="Narrator" -F "files=@recording.wav" -F prompt_text="exact words spoken in the recording" -F use_transcript=true

# Design: no audio, just a description
curl -X POST ${API_PUBLIC}/v1/voices/add -H "xi-api-key: YOUR_API_KEY" \\
  -F name="Calm host" -F control="Mature male, calm and authoritative, warm tone"`

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Connect your app</CardTitle>
          <CardDescription>
            This is an ElevenLabs-compatible API. In your existing app, change the base URL and the API key — nothing else.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <Code code={`Base URL : ${API_PUBLIC}\nHeader   : xi-api-key: YOUR_API_KEY`} />
          <p className="text-xs text-muted-foreground">Output formats: {FORMATS}.</p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>Generate speech</CardTitle></CardHeader>
        <CardContent>
          <Tabs defaultValue="curl">
            <TabsList variant="line">
              <TabsTrigger value="curl">cURL</TabsTrigger><TabsTrigger value="py">Python</TabsTrigger><TabsTrigger value="js">JavaScript</TabsTrigger>
            </TabsList>
            <TabsContent value="curl" className="mt-4"><Code code={gen} /></TabsContent>
            <TabsContent value="py" className="mt-4"><Code code={genPy} /></TabsContent>
            <TabsContent value="js" className="mt-4"><Code code={genJs} /></TabsContent>
          </Tabs>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Save a voice once</CardTitle>
          <CardDescription>Then only send the voice_id with each request.</CardDescription>
        </CardHeader>
        <CardContent><Code code={clone} /></CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Script markup</CardTitle>
          <CardDescription>Control pauses, tone, pitch and the ending inside the text itself. Plain text is unchanged.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <Code code={SCRIPT_EXAMPLE} />
          <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
            <li><code>(style)text</code> at the start of a line styles that line only: tone, pitch, pace, ending.</li>
            <li><code>[pause 0.5]</code> or <code>&lt;break time="0.5s" /&gt;</code> inserts exact silence (max 5 s each).</li>
            <li>A blank line is a paragraph pause. Punctuation also shapes pauses: <code>,</code> short, <code>.</code> medium, <code>...</code> long, <code>?</code> rising, <code>!</code> energetic.</li>
            <li>Each line is generated separately with the same seed, so the voice stays the same. Up to 40 spoken parts per request.</li>
          </ul>
        </CardContent>
      </Card>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Endpoints</CardTitle></CardHeader>
          <CardContent>
            <Table>
              <TableBody>
                {ENDPOINTS.map(([m, p, d]) => (
                  <TableRow key={m + p}>
                    <TableCell className="w-20"><Badge variant={m === "GET" ? "secondary" : "default"}>{m}</Badge></TableCell>
                    <TableCell><code className="text-xs">{p}</code><div className="text-xs text-muted-foreground">{d}</div></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>voice_settings</CardTitle><CardDescription>All optional.</CardDescription></CardHeader>
          <CardContent>
            <Table>
              <TableHeader><TableRow><TableHead>Field</TableHead><TableHead>Range</TableHead><TableHead>What it does</TableHead></TableRow></TableHeader>
              <TableBody>
                {SETTINGS.map(([f, r, d]) => (
                  <TableRow key={f}><TableCell><code className="text-xs">{f}</code></TableCell><TableCell className="text-xs">{r}</TableCell><TableCell className="text-xs text-muted-foreground">{d}</TableCell></TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
