// Stacked bar charts drawn as SVG strings at build time, after PHL-viz's barChart.
// Each bar carries a <title>, so hovering (or a screen reader) gives the numbers.
// The bills page draws the same chart in the browser (public/charts.js) for filtered results.

export interface Series { label: string | number; parts: number[]; partial?: boolean }

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]!));
const fmt = (n: number) => n.toLocaleString("en-US");

export function niceMax(v: number): number {
  if (v <= 0) return 4;
  const q = v / 4, p = Math.pow(10, Math.floor(Math.log10(q)));
  for (const m of [1, 2, 5, 10]) if (m * p >= q) return 4 * m * p;
  return v;
}

/** Stacked bars, one per series entry; colors and names follow `keys`. */
export function stackedBars(series: Series[], keys: { name: string; color: string }[], opts: { label: string; height?: number; width?: number }): string {
  const W = opts.width ?? 940, H = opts.height ?? 240, L = 46, B = 26, T = 8, R = 6;
  const totals = series.map((d) => d.parts.reduce((a, b) => a + b, 0));
  const max = niceMax(Math.max(0, ...totals));
  const bw = (W - L - R) / Math.max(1, series.length), ph = H - T - B;
  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label)}">`;
  for (let k = 0; k <= 4; k++) {
    const y = T + ph - (ph * k) / 4;
    s += `<line x1="${L}" x2="${W - R}" y1="${y}" y2="${y}" stroke="var(--line)"/><text x="${L - 6}" y="${y + 4}" text-anchor="end">${fmt(Math.round((max * k) / 4))}</text>`;
  }
  const every = series.length > 24 ? 2 : 1;
  series.forEach((d, i) => {
    const x = L + i * bw + bw * 0.12, w = bw * 0.76;
    let acc = 0, g = "";
    d.parts.forEach((v, j) => {
      if (!v) return;
      const h = (v / max) * ph; acc += h;
      g += `<rect x="${x.toFixed(1)}" y="${(T + ph - acc).toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" fill="${keys[j].color}"/>`;
    });
    const tip = `${d.label}${d.partial ? " (so far)" : ""}: ${fmt(totals[i])}\n` +
      keys.map((k, j) => `${k.name.split(" (")[0]}: ${fmt(d.parts[j])}${totals[i] ? ` (${Math.round((d.parts[j] / totals[i]) * 100)}%)` : ""}`).join("\n");
    s += `<g><title>${esc(tip)}</title>${g}<rect x="${(L + i * bw).toFixed(1)}" y="${T}" width="${bw.toFixed(1)}" height="${ph}" fill="transparent"/></g>`;
    if (i % every === 0) s += `<text x="${(x + w / 2).toFixed(1)}" y="${H - 8}" text-anchor="middle">${esc(String(d.label))}${d.partial ? "*" : ""}</text>`;
  });
  return s + "</svg>";
}
