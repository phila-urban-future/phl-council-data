// "Who votes together": the tables analysis/divided.py writes (build/votes/*.csv), read as is.
// The site computes nothing about divided votes itself, so it can never disagree with the
// published analysis: a divided decision is a full-Council roll call, not ceremonial, with at
// least one Yes and one No, and a package voted together counts once (analysis/decisions.py).
// CI runs scripts/build_csv.py and analysis/divided.py before the site build. Locally, run them
// yourself, or point VOTES_DIR at their output; without the tables the page says so.
import fs from "node:fs";
import path from "node:path";
import { DATA_DIR, readCsv } from "./data";

export const VOTES_DIR = path.resolve(process.env.VOTES_DIR ?? path.join(DATA_DIR, "build", "votes"));
/** A pair's agreement is shown only when they shared at least this many divided votes (divided.py's MIN_SHARED). */
export const MIN_SHARED = 10;

export interface Decision {
  id: string; date: string; term: string; files: string[]; ayes: number; nays: number; notCast: number;
  rollCalls: number; votes: Map<string, string>;
}
export interface MemberTerm {
  term: string; member: string; cast: number; no: number; noRate: number; losing: number;
  cosponsored: number; partners: string[]; partnerRate: number; cosigners: string[]; cosignerItems: number;
}
export interface Pair { term: string; a: string; b: string; n: number; same: number; rate: number; bothNo: number }
export interface MemberYear { year: number; member: string; cast: number; no: number; losing: number }

const num = (s: string) => (s === "" ? 0 : Number(s));
const list = (s: string) => (s ? s.split(";") : []);

let cache: ReturnType<typeof load> | null = null;
function load() {
  const read = (f: string) => readCsv(path.join(VOTES_DIR, f));
  const available = fs.existsSync(path.join(VOTES_DIR, "divided_decisions.csv"));
  const votes = new Map<string, Map<string, string>>();
  for (const r of read("divided_votes.csv")) {
    if (!votes.has(r.decision_id)) votes.set(r.decision_id, new Map());
    votes.get(r.decision_id)!.set(r.member_id, r.vote);
  }
  const decisions: Decision[] = read("divided_decisions.csv").map((r) => ({
    id: r.decision_id, date: r.date, term: r.term, files: list(r.file_numbers), ayes: num(r.ayes), nays: num(r.nays),
    notCast: num(r.not_cast), rollCalls: num(r.n_roll_calls), votes: votes.get(r.decision_id) ?? new Map(),
  }));
  const terms: MemberTerm[] = read("member_terms.csv").map((r) => ({
    term: r.term, member: r.member_id, cast: num(r.divided_cast), no: num(r.voted_no), noRate: num(r.no_rate),
    losing: num(r.losing_side), cosponsored: num(r.cosponsored), partners: list(r.top_agreement_partners),
    partnerRate: num(r.top_agreement_rate), cosigners: list(r.top_cosigners), cosignerItems: num(r.top_cosigner_items),
  }));
  const pairs: Pair[] = read("pair_agreement.csv").map((r) => ({
    term: r.term, a: r.a, b: r.b, n: num(r.n), same: num(r.same), rate: num(r.agree_rate), bothNo: num(r.both_no),
  }));
  const years: MemberYear[] = read("member_years.csv").map((r) => ({
    year: num(r.year), member: r.member_id, cast: num(r.divided_cast), no: num(r.voted_no), losing: num(r.losing_side),
  }));
  const termList = [...new Set(decisions.map((d) => d.term))].sort();
  const asOf = read("divided_decisions.csv")[0]?.as_of ?? "";
  return { available, decisions, terms, pairs, years, termList, currentTerm: termList.at(-1) ?? "", asOf };
}
export const votesData = () => (cache ??= load());

/** A member's row for a term, or their most recent term with divided votes. */
export function memberTerm(member: string, term?: string): MemberTerm | undefined {
  const rows = votesData().terms.filter((t) => t.member === member && t.cast > 0);
  return term ? rows.find((t) => t.term === term) : rows.sort((a, b) => a.term.localeCompare(b.term)).at(-1);
}

/** Members in an order that puts those who vote alike next to each other: average-linkage
 *  clustering on disagreement, then the tree's leaf order. Pairs below MIN_SHARED count as
 *  the term's median, so a thin record neither pulls members together nor pushes them apart. */
export function blocOrder(members: string[], pairs: Pair[]): string[] {
  const rate = new Map<string, number>();
  for (const p of pairs) if (p.n >= MIN_SHARED) { rate.set(`${p.a}|${p.b}`, p.rate); rate.set(`${p.b}|${p.a}`, p.rate); }
  const known = [...rate.values()].sort((a, b) => a - b);
  const median = known.length ? known[Math.floor(known.length / 2)] : 0.5;
  const dist = (a: string, b: string) => 1 - (rate.get(`${a}|${b}`) ?? median);
  let clusters = members.map((m) => [m]);
  const link = (x: string[], y: string[]) => x.reduce((s, a) => s + y.reduce((t, b) => t + dist(a, b), 0), 0) / (x.length * y.length);
  while (clusters.length > 1) {
    let best = [0, 1], bestD = Infinity;
    for (let i = 0; i < clusters.length; i++)
      for (let j = i + 1; j < clusters.length; j++) {
        const d = link(clusters[i], clusters[j]);
        if (d < bestD) { bestD = d; best = [i, j]; }
      }
    const [i, j] = best;
    const merged = [...clusters[i], ...clusters[j]];
    clusters = clusters.filter((_, k) => k !== i && k !== j).concat([merged]);
  }
  return clusters[0] ?? [];
}

/** Agreement bins, drawn in brand colors only, darkest for the closest pairs. */
export const AGREE_BINS = [
  { min: 0.9, label: "90% or more", fill: "#6A1A49", text: "#FFFFFF" },
  { min: 0.75, label: "75–89%", fill: "#A74F39", text: "#FFFFFF" },
  { min: 0.6, label: "60–74%", fill: "#D77A32", text: "#000000" },
  { min: 0.45, label: "45–59%", fill: "#FBB571", text: "#000000" },
  { min: 0, label: "under 45%", fill: "#FFE587", text: "#000000" },
];
export const agreeBin = (r: number) => AGREE_BINS.find((b) => r >= b.min)!;
export const termLabel = (t: string) => t.replace("-", "–");
