import { useState } from "react";
import { download, get } from "./api.js";
import { amount, Empty, Err, Status, useLoad } from "./ui.jsx";

const PAGE = 50;
const qs = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null)).toString();

const ISSUES = [["", "Any"], ["total_mismatch", "Total does not add up"], ["items_vs_subtotal", "Lines do not add up"], ["line_math", "Wrong line amount"], ["duplicate_invoice", "Duplicate invoice"],
  ["missing_field", "Missing field"], ["low_confidence", "Low confidence"], ["ambiguous_date", "Ambiguous date"], ["poor_scan", "Poor scan"]];

function Filters({ f, set }) {
  const on = (k) => (e) => set({ ...f, [k]: e.target.value });
  return <div className="filters">
    <label>Supplier<input value={f.supplier_name || ""} onChange={on("supplier_name")} /></label>
    <label>Status<select value={f.status || ""} onChange={on("status")}><option value="">Any</option><option value="needs_review">Needs review</option><option value="valid">Valid</option><option value="approved">Approved</option></select></label>
    <label>Problem<select value={f.issue || ""} onChange={on("issue")}>{ISSUES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
    <label>From<input type="date" value={f.date_from || ""} onChange={on("date_from")} /></label>
    <label>To<input type="date" value={f.date_to || ""} onChange={on("date_to")} /></label>
    <label>Minimum total<input inputMode="decimal" className="num" value={f.min_total || ""} onChange={on("min_total")} /></label>
    <label>Maximum total<input inputMode="decimal" className="num" value={f.max_total || ""} onChange={on("max_total")} /></label>
  </div>;
}

export function Invoices() {
  const [f, setF] = useState({}), [offset, setOffset] = useState(0), [e2, setE] = useState(null);
  const { data, error } = useLoad(() => get(`/records?${qs({ ...f, limit: PAGE, offset })}`), [JSON.stringify(f), offset]);
  return <main>
    <div className="bar"><h1>Invoices</h1><button onClick={() => download(`/records/export.csv?${qs(f)}`, "invoices.csv").catch(setE)}>Export CSV</button></div>
    <Filters f={f} set={(x) => { setF(x); setOffset(0); }} />
    <Err e={error || e2} />
    {data && !data.total ? <Empty title="No invoices match">Change the filters, or upload documents first.</Empty> :
      <div className="scroll"><table><thead><tr><th>Number</th><th>Date</th><th>Supplier</th><th>Customer</th><th className="num">Total</th><th>Status</th><th>File</th></tr></thead>
        <tbody>{data?.records.map((r) => <tr key={r.id}><td><a href={`#/documents/${r.document_id}/${r.id}`}>{r.invoice_number || "No number"}</a></td><td className="nowrap">{r.invoice_date || "–"}</td><td>{r.supplier_name || "–"}</td><td>{r.customer_name || "–"}</td>
          <td className="num nowrap">{amount(r.total, r.currency)}</td><td><Status s={r.status} />{r.issues ? <div className="hint">{r.issues} {r.issues === 1 ? "problem" : "problems"}</div> : null}</td><td className="hint file">{r.filename}</td></tr>)}</tbody></table></div>}
    {data && data.total > PAGE && <div className="pager"><button disabled={!offset} onClick={() => setOffset(offset - PAGE)}>Previous</button><span>{offset + 1}–{Math.min(offset + PAGE, data.total)} of {data.total}</span><button disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Next</button></div>}
  </main>;
}

// [[ ]] marks keyword hits in the server's snippet; rendered as elements, never as HTML
const Snippet = ({ s }) => <p className="snippet">{s.split(/(\[\[.*?\]\])/).map((x, i) => x.startsWith("[[") ? <mark key={i}>{x.slice(2, -2)}</mark> : x)}</p>;

export function Search() {
  const [q, setQ] = useState(""), [mode, setMode] = useState("hybrid"), [f, setF] = useState({}), [res, setRes] = useState(null), [err, setErr] = useState(null);
  const run = async (e) => { e?.preventDefault(); setErr(null); try { setRes(await get(`/search?${qs({ ...f, q, mode, limit: 30 })}`)); } catch (x) { setErr(x); } };
  return <main>
    <h1>Search</h1>
    <form className="searchbar" onSubmit={run}>
      <input type="search" aria-label="Search text" placeholder="Invoice number, supplier, or what was bought" value={q} onChange={(e) => setQ(e.target.value)} autoFocus />
      <select aria-label="Search method" value={mode} onChange={(e) => setMode(e.target.value)}><option value="hybrid">Words and meaning</option><option value="keyword">Exact words</option><option value="semantic">Meaning</option></select>
      <button className="primary" disabled={!q.trim()}>Search</button>
    </form>
    <details><summary>Filters</summary><Filters f={f} set={setF} /></details>
    <Err e={err} />
    {res && !res.results.length && <Empty title="Nothing found">Try fewer words, or search by meaning.</Empty>}
    {res?.results.length > 0 && <><p className="hint">{res.results.length} results in {res.took_ms} ms</p>
      <ul className="results">{res.results.map((r) => <li key={r.id}>
        <a href={`#/documents/${r.document_id}${r.record_id ? "/" + r.record_id : ""}`}>{r.invoice_number ? `${r.invoice_number}, ${r.supplier_name || "unknown supplier"}` : `${r.filename}, page ${r.page_no}`}</a>
        <Snippet s={r.snippet} /><p className="hint">{[r.filename, r.invoice_date, r.total && amount(r.total, r.currency)].filter(Boolean).join(" · ")}</p></li>)}</ul></>}
  </main>;
}
