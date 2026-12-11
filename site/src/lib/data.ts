// Reads the gitsheets store (the TOML records one level up) at build time and
// builds the indexes the pages need. Nothing here is editorial: every value
// is either a field from a record or computed from fields in records.
//
// PHL_DATA_DIR points at a checkout of phl-council-data; it defaults to the
// repository this site lives in.

import fs from "node:fs";
import path from "node:path";
import { parse } from "smol-toml";

export type VoteValue = "Ayes" | "Nays" | "Absent" | "Abstain" | "Present" | "Excused";
export type Outcome = "passed" | "died" | "in-or-held-committee" | "pending";

export interface Sponsor { member_id: string; legistar_name?: string; role: "prime" | "co"; seq: number }
export interface Action { seq: number; date?: string; body?: string; action?: string; result?: string; tally?: string; history_url?: string }
export interface RollCall { date: string; tally?: string; history_url: string; votes: Record<string, VoteValue>; legistar_names?: Record<string, string> }
export interface Bill {
  file_number: string; file_year: string; year: number; type: string; work_kind: string;
  title?: string; status?: string; outcome?: Outcome; committee?: string;
  file_created?: string; final_action?: string; url: string;
  prime_sponsor?: string; sponsors?: Sponsor[]; index_terms?: string[];
  code_sections?: { title_num?: string; section_ref?: string; src: "legistar" | "inferred" }[];
  actions?: Action[]; roll_calls?: RollCall[];
}
export interface Member {
  member_id: string; full_name: string; first_name?: string; legistar_names: string[];
  council_terms?: string; president_terms?: string; first_seen?: string; last_seen?: string;
  term_evidence?: string; note?: string; source?: string;
}
export interface AgendaItem { seq?: number; file_number: string; section?: string; type?: string; sponsor?: string; title?: string; action?: string; result?: string }
export interface Meeting {
  meeting_id: string; body: string; meeting_date: string; meeting_time?: string; location?: string;
  status: "scheduled" | "canceled"; detail_url?: string; agenda_url?: string; items?: AgendaItem[];
}

/** The site's name and the plain words that go with it in the masthead and page titles,
 *  so search engines and readers see what it is: "Second Reading: the Philadelphia City Council record". */
export const SITE_NAME = "Second Reading";
export const TAGLINE = "the Philadelphia City Council record";
export const PLACE = "Philadelphia City Council";

/** A bill's title cut to fit a page title: boilerplate tails dropped, then cut at a word near `max`. */
export function shortTitle(t: string | undefined, max = 72): string {
  if (!t) return "";
  let s = t.replace(/\s+/g, " ").trim()
    .replace(/[,;]?\s*(all )?under certain terms and conditions\.?$/i, "")
    .replace(/[,;]?\s*and making certain technical changes\.?$/i, "")
    .replace(/\.$/, "");
  if (s.length <= max) return s;
  s = s.slice(0, max);
  return s.slice(0, Math.max(s.lastIndexOf(" "), max - 15)).replace(/[,;:\s]+$/, "") + "…";
}

export const DATA_DIR = path.resolve(process.env.PHL_DATA_DIR ?? path.join(process.cwd(), ".."));
export const REPO = "https://github.com/phila-urban-future/phl-council-data";

function walk(dir: string): string[] {
  if (!fs.existsSync(dir)) return [];
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? walk(path.join(dir, e.name)) : e.name.endsWith(".toml") ? [path.join(dir, e.name)] : []);
}
const readSheet = <T>(name: string): T[] =>
  walk(path.join(DATA_DIR, name)).map((f) => parse(fs.readFileSync(f, "utf8")) as unknown as T);

// ---------------------------------------------------------------- kinds and outcomes
// The same groups PHL-viz uses, so ceremonial items and communications don't pad
// the picture of substantive work. "Substantive" matches docs/DATA_NOTES.md.
export const SUBSTANTIVE = new Set(["code_amendment", "zoning_map", "fiscal", "land_disposition", "contract", "other_substantive"]);
export type KindGroup = "sub" | "oth" | "com" | "cer";
export const KIND_GROUPS: [KindGroup, string, string][] = [
  ["sub", "Substantive (code changes, zoning, land, money, contracts, appointments)", "var(--k-sub)"],
  ["oth", "Other resolutions (hearings, advocacy, procedure)", "var(--k-oth)"],
  ["com", "Communications", "var(--k-com)"],
  ["cer", "Ceremonial", "var(--k-cer)"],
];
export function kindGroup(kind: string): KindGroup {
  if (SUBSTANTIVE.has(kind) || kind === "appointment") return "sub";
  if (kind === "communication") return "com";
  if (kind === "ceremonial") return "cer";
  return "oth";
}
export const KIND_LABELS: Record<string, string> = {
  code_amendment: "Code amendment", zoning_map: "Zoning map change", fiscal: "Budget, tax or bond",
  land_disposition: "Land sale or lease", contract: "Contract", appointment: "Appointment",
  other_substantive: "Other ordinance or action", other_resolution: "Other resolution", advocacy: "Advocacy resolution",
  hearing_authorization: "Hearing resolution", procedural: "Procedural", ceremonial: "Ceremonial", communication: "Communication",
};
export const kindLabel = (k: string) => KIND_LABELS[k] ?? k;

export type OutGroup = "passed" | "pending" | "died";
export const OUT_GROUPS: [OutGroup, string, string][] = [
  ["passed", "Passed or adopted", "var(--o-passed)"],
  ["pending", "Still pending or held", "var(--o-pending)"],
  ["died", "Lapsed, withdrawn, failed or filed", "var(--o-died)"],
];
export const outGroup = (o?: string): OutGroup => (o === "passed" ? "passed" : o === "died" ? "died" : "pending");
/** Legistar's status in sentence case: "IN COUNCIL - SECOND READING" -> "In Council, second reading". */
export function statusLabel(s?: string): string {
  if (!s) return "";
  const t = s.toLowerCase().replace(/ - /g, ", ").replace(/\bcouncil\b/g, "Council").replace(/\bmayor's\b/g, "Mayor's");
  return t.charAt(0).toUpperCase() + t.slice(1);
}
/** Legistar's body names: "CITY COUNCIL" -> "Council", "MAYOR" -> "Mayor"; committees as printed. */
export function bodyLabel(b?: string): string {
  if (!b) return "";
  if (b === "CITY COUNCIL") return "Council";
  return b === b.toUpperCase() ? b.charAt(0) + b.slice(1).toLowerCase() : b;
}
export const typeLabel = (t: string) => (t === "COMMUNICATION" ? "Communication" : t);

// ---------------------------------------------------------------- store
interface Store {
  bills: Bill[];
  billsByNumber: Map<string, Bill>;
  members: Map<string, Member>;
  sponsoredBy: Map<string, { bill: Bill; role: "prime" | "co" }[]>;
  votesBy: Map<string, number>;
  meetings: Meeting[];
  agendaFor: Map<string, { meeting: Meeting; item: AgendaItem }[]>;
}

const filed = (b: Bill) => b.file_created ?? `${b.year}-01-01`;
export const filedYear = (b: Bill) => Number(filed(b).slice(0, 4));

let store: Store | null = null;
export function getStore(): Store {
  if (store) return store;
  const bills = readSheet<Bill>("bills").sort((a, b) => filed(b).localeCompare(filed(a)) || b.file_number.localeCompare(a.file_number));
  const members = new Map(readSheet<Member>("members").map((m) => [m.member_id, m]));
  const sponsoredBy = new Map<string, { bill: Bill; role: "prime" | "co" }[]>();
  const votesBy = new Map<string, number>();
  for (const bill of bills) {
    for (const s of bill.sponsors ?? []) {
      if (!sponsoredBy.has(s.member_id)) sponsoredBy.set(s.member_id, []);
      sponsoredBy.get(s.member_id)!.push({ bill, role: s.role });
    }
    for (const rc of bill.roll_calls ?? []) for (const id of Object.keys(rc.votes)) votesBy.set(id, (votesBy.get(id) ?? 0) + 1);
  }
  const meetings = readSheet<Meeting>("meetings").sort((a, b) => b.meeting_date.localeCompare(a.meeting_date));
  const agendaFor = new Map<string, { meeting: Meeting; item: AgendaItem }[]>();
  for (const meeting of meetings) for (const item of meeting.items ?? []) {
    if (!agendaFor.has(item.file_number)) agendaFor.set(item.file_number, []);
    agendaFor.get(item.file_number)!.push({ meeting, item });
  }
  store = { bills, billsByNumber: new Map(bills.map((b) => [b.file_number, b])), members, sponsoredBy, votesBy, meetings, agendaFor };
  return store;
}

/** The newest date anywhere in the record: the "data through" line. */
export function asOf(): string {
  let d = "";
  for (const b of getStore().bills) {
    if (b.file_created && b.file_created > d) d = b.file_created;
    for (const a of b.actions ?? []) if (a.date && a.date > d) d = a.date;
  }
  return d;
}

export const memberName = (id?: string) => (id ? getStore().members.get(id)?.full_name ?? id : "");
/** A member still active when the record was last updated. */
export const isCurrent = (m: Member) => !!m.council_terms?.includes("present");

export const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
export function fmtDate(iso?: string): string {
  if (!iso) return "";
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}
/** "Zimmerman, David" for sorting people by last name; suffixes (Jr., III) are skipped. */
export function sortName(full: string): string {
  const parts = full.replace(/,/g, "").split(/\s+/).filter(Boolean);
  const suffix = /^(jr\.?|sr\.?|ii|iii|iv)$/i;
  let i = parts.length - 1;
  while (i > 0 && suffix.test(parts[i])) i--;
  return `${parts[i]}, ${parts.slice(0, i).join(" ")}`.toLowerCase();
}
export const VOTE_ORDER: Record<string, number> = { Ayes: 0, Nays: 1, Abstain: 2, Present: 3, Absent: 4, Excused: 5 };
// CPUF green and orange for Aye and Nay; the rest are no vote either way.
export const VOTE_COLORS: Record<string, string> = { Ayes: "#528F6C", Nays: "#D77A32", Abstain: "#6A1A49", Present: "#6A1A49", Absent: "#BDBDBD", Excused: "#BDBDBD" };

/** Votes counted from the per-member record. */
export function countVotes(rc: RollCall): Record<string, number> {
  const c: Record<string, number> = {};
  for (const v of Object.values(rc.votes)) c[v] = (c[v] ?? 0) + 1;
  return c;
}

// ---------------------------------------------------------------- subject areas
// taxonomy/shared_areas.csv and taxonomy/bill_areas.csv: one computed subject area per item,
// shared with the Pennsylvania record. Built by published rules (taxonomy/README.md).
export interface Area { id: string; name: string; about: string }

export function readCsv(file: string): Record<string, string>[] {
  if (!fs.existsSync(file)) return [];
  const text = fs.readFileSync(file, "utf8");
  const rows: string[][] = [];
  let row: string[] = [], cur = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) { if (c === '"' && text[i + 1] === '"') { cur += '"'; i++; } else if (c === '"') q = false; else cur += c; }
    else if (c === '"') q = true;
    else if (c === ",") { row.push(cur); cur = ""; }
    else if (c === "\n" || c === "\r") { if (c === "\r" && text[i + 1] === "\n") i++; row.push(cur); cur = ""; if (row.some(Boolean)) rows.push(row); row = []; }
    else cur += c;
  }
  if (cur || row.length) { row.push(cur); rows.push(row); }
  const [head, ...body] = rows;
  return body.map((r) => Object.fromEntries(head.map((h, i) => [h, r[i] ?? ""])));
}

let areaCache: { areas: Area[]; byBill: Map<string, string> } | null = null;
export function areas() {
  if (areaCache) return areaCache;
  const tax = path.join(DATA_DIR, "taxonomy");
  const list = readCsv(path.join(tax, "shared_areas.csv")).map((r) => ({ id: r.area_id, name: r.area, about: r["what belongs here"] ?? "" }));
  const byBill = new Map(readCsv(path.join(tax, "bill_areas.csv")).map((r) => [r.file_number, r.area_id]));
  areaCache = { areas: list, byBill };
  return areaCache;
}
export const areaOf = (b: Bill) => areas().byBill.get(b.file_number);
export const areaName = (id?: string) => areas().areas.find((a) => a.id === id)?.name ?? id ?? "";

// ---------------------------------------------------------------- what a member's output is made of
// Four groups for comparing members' prime-sponsored items (members/compare). Built from the kind of
// act (taxonomy/bill_acts.csv, the same `work_kind` on each record), the subject area, and a few title
// patterns for district business the kind of act doesn't separate out. Communications come from the
// administration, not members, and are left out.
export type OutputGroup = "policy" | "routine" | "hearing" | "ceremonial";
export const OUTPUT_GROUPS: [OutputGroup, string, string, string][] = [
  ["policy", "Policy bills", "Changes to the Code or Charter, budgets, taxes and other ordinances that set policy", "var(--mulberry)"],
  ["routine", "Routine & district business", "Zoning map changes, land sales, sidewalk cafés and other encroachments, parking and traffic rules for a block, contracts, appointments", "var(--orange)"],
  ["hearing", "Hearings & positions", "Resolutions that call a hearing, urge action or state Council's position", "var(--green)"],
  ["ceremonial", "Ceremonial", "Resolutions that honor or recognize someone, and honorary street names", "var(--terracotta)"],
];
const ROUTINE_KINDS = new Set(["zoning_map", "land_disposition", "contract", "appointment"]);
const POLICY_KINDS = new Set(["code_amendment", "charter_amendment", "fiscal", "other_substantive"]);
// Ordinances and resolutions that apply settled rules to one place: an encroachment, a block's parking
// or traffic, a city purchase, a lot sold through the Land Bank or Redevelopment Authority.
const ROUTINE_TITLE = new RegExp([
  "^(authorizing|granting permission)\\b.{0,200}\\bencroachments?\\b",
  "^(establishing|amending)\\b.{0,40}\\bparking regulations? (on|in the vicinity)",
  "^regulating the direction of (movement of )?traffic",
  "^authorizing the commissioner of public property\\b",
  "^authorizing the (philadelphia )?(land bank|redevelopment authority)\\b",
  "^approving the redevelopment (contract|proposal)",
].join("|"), "i");
export function outputGroup(b: Bill): OutputGroup | null {
  const k = b.work_kind, t = (b.title ?? "").replace(/\s+/g, " ").trim();
  if (k === "communication") return null;
  if (k === "ceremonial" || areaOf(b) === "ceremonial") return "ceremonial";
  if (ROUTINE_KINDS.has(k) || ROUTINE_TITLE.test(t)) return "routine";
  if (POLICY_KINDS.has(k)) return "policy";
  return "hearing";
}

/** The Council term an item was filed in: "2024-2027" (terms start in years divisible by 4). */
export const termOfYear = (y: number) => { const s = y - (y % 4); return `${s}-${s + 3}`; };
