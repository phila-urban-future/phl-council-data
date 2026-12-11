// Compact index of every item, fetched once by the bills page for filtering in the browser.
// Members and committees are listed once and referred to by position to keep the file small.
import type { APIRoute } from "astro";
import { areaOf, areas, getStore, sortName } from "../../lib/data";

export const GET: APIRoute = () => {
  const { bills, members } = getStore();
  const people = [...members.values()].sort((a, b) => sortName(a.full_name).localeCompare(sortName(b.full_name)));
  const personIx = new Map(people.map((m, i) => [m.member_id, i]));
  const committees = [...new Set(bills.map((b) => b.committee).filter((c): c is string => !!c))].sort();
  const committeeIx = new Map(committees.map((c, i) => [c, i]));
  const rows = bills.map((b) => {
    const t = b.title ?? "";
    return [
      b.file_number, b.file_created ?? `${b.year}-01-01`, b.type, b.work_kind, b.outcome ?? "", b.status ?? "",
      t.length > 220 ? t.slice(0, 219) + "…" : t,
      (b.sponsors ?? []).slice().sort((x, y) => x.seq - y.seq).map((s) => personIx.get(s.member_id) ?? -1).filter((i) => i >= 0),
      b.committee ? committeeIx.get(b.committee)! : -1,
      areaOf(b) ?? "",
      (b.index_terms ?? []).join("|"),
      b.roll_calls?.length ?? 0,
    ];
  });
  return new Response(JSON.stringify({
    fields: ["fn", "filed", "type", "kind", "outcome", "status", "title", "sp", "committee", "area", "terms", "rc"],
    members: people.map((m) => [m.member_id, m.full_name]),
    committees,
    areas: areas().areas.map((a) => [a.id, a.name]),
    rows,
  }), { headers: { "content-type": "application/json" } });
};
