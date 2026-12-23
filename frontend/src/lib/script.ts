// Helpers for the click-to-add script toolbar. They only edit text: the server understands the markup.
//   (style)line text        -> style applies to that line only
//   [pause 0.5]             -> exact silence in seconds
//   [fade 2]                -> the line before it fades out over 2 seconds
export type Edit = { value: string; start: number; end: number }

const STYLE_AT_START = /^(\s*)\(([^()]*)\)\s*/

/** Replace the selection with `str`, caret after it. */
export function insertAt(value: string, start: number, end: number, str: string): Edit {
  // avoid doubled spaces next to existing ones
  if (str.startsWith(" ") && /[ \n]$/.test(value.slice(0, start)) || (str.startsWith(" ") && start === 0)) str = str.trimStart()
  if (str.endsWith(" ") && /^[ \n]/.test(value.slice(end))) str = str.trimEnd()
  const next = value.slice(0, start) + str + value.slice(end)
  const caret = start + str.length
  return { value: next, start: caret, end: caret }
}

/** After rewriting lines [from,to) into `block`, keep the caret/selection on the same text (style prefixes shift offsets). */
function keepSelection(value: string, from: number, to: number, block: string, start: number, end: number): Edit {
  const oldLines = value.slice(from, to).split("\n")
  const newLines = block.split("\n")
  const total = block.length - (to - from)
  const map = (o: number) => {
    if (o < from) return o
    if (o >= to) return o + total
    let pos = from, npos = from
    for (let i = 0; i < oldLines.length; i++) {
      const lineEnd = pos + oldLines[i].length
      if (o <= lineEnd) {
        if (o === lineEnd) return npos + newLines[i].length
        return npos + Math.max(0, Math.min(newLines[i].length, o - pos + (newLines[i].length - oldLines[i].length)))
      }
      pos = lineEnd + 1
      npos += newLines[i].length + 1
    }
    return o + total
  }
  return { value: value.slice(0, from) + block + value.slice(to), start: map(start), end: map(end) }
}

function lineBounds(value: string, start: number, end: number): [number, number] {
  const from = value.lastIndexOf("\n", Math.max(0, start - 1)) + 1
  const nl = value.indexOf("\n", end)
  return [from, nl === -1 ? value.length : nl]
}

/** Add `style` to every line touched by the selection (current line if nothing is selected). */
export function applyStyle(value: string, start: number, end: number, style: string): Edit {
  const [from, to] = lineBounds(value, start, end)
  const lines = value.slice(from, to).split("\n").map((line) => {
    if (!line.trim()) return line
    const m = line.match(STYLE_AT_START)
    if (!m) return `(${style})${line.trimStart()}`
    const have = m[2].split(",").map((s) => s.trim().toLowerCase())
    if (have.includes(style.toLowerCase())) return line
    const joined = m[2].trim() ? `${m[2].trim()}, ${style}` : style
    return `${m[1]}(${joined})${line.slice(m[0].length)}`
  })
  const block = lines.join("\n")
  return keepSelection(value, from, to, block, start, end)
}

/** Remove the (style) from the touched lines, or from every line when `all` is set. */
export function clearStyles(value: string, start: number, end: number, all = false): Edit {
  const [from, to] = all ? [0, value.length] : lineBounds(value, start, end)
  const block = value.slice(from, to).split("\n").map((l) => l.replace(STYLE_AT_START, "$1")).join("\n")
  return keepSelection(value, from, to, block, start, end)
}

/** Quick read-out shown under the editor. */
export function summarize(value: string) {
  const pauses = [...value.matchAll(/\[\s*pause\s+([0-9]*\.?[0-9]+)\s*(ms|s)?\s*\]|<\s*break\s+time\s*=\s*["']([0-9]*\.?[0-9]+)\s*(ms|s)?["']\s*\/?>/gi)]
  const fades = [...value.matchAll(/\[\s*fade(?:[\s-]*out)?\s+[0-9]*\.?[0-9]+\s*(?:ms|s)?\s*\]/gi)].length
  const styled = value.split("\n").filter((l) => STYLE_AT_START.test(l)).length
  const secs = pauses.reduce((t, m) => {
    const v = parseFloat(m[1] ?? m[3])
    return t + ((m[2] ?? m[4] ?? "s").toLowerCase() === "ms" ? v / 1000 : v)
  }, 0)
  return { script: pauses.length > 0 || styled > 0 || fades > 0, pauses: pauses.length, pauseSeconds: secs, styled, fades }
}

/** Put a short pause after every sentence and a longer one between paragraphs. Lines that already carry
 *  pause tags are left alone, so running it twice does not stack tags. */
export function autoPauses(value: string): string {
  const paras = value.replace(/\r/g, "").split(/\n\s*\n/)
  const out = paras.map((para) =>
    para.split("\n").map((line) => {
      if (!line.trim() || /\[pause/i.test(line) || /<break/i.test(line)) return line
      // sentence end = . ? ! । (or …) followed by a space; the last sentence of the line gets no tag
      return line.replace(/([.?!।…]+["”')\]]*)\s+(?=\S)/g, "$1 [pause 0.4] ")
    }).join("\n"),
  )
  // between paragraphs: a longer pause at the end of the paragraph (unless it already ends in a tag)
  return out.map((p, i) => (i < out.length - 1 && p.trim() && !/\]\s*$/.test(p) ? `${p.trimEnd()} [pause 0.8]` : p)).join("\n\n")
}

/** Lines that end with "!" and have no style yet get (Excited); lines that are a question get a friendly tone. */
export function autoTone(value: string): string {
  return value.split("\n").map((line) => {
    const t = line.trim()
    if (!t || STYLE_AT_START.test(line)) return line
    const body = t.replace(/\s*\[(?:pause|fade)[^\]]*\]\s*$/i, "")
    if (/!+["”')]*$/.test(body) && !/[?]/.test(body)) return `(Excited)${t}`
    return line
  }).join("\n")
}
