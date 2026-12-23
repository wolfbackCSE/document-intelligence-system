import { useState } from "react";
import { get, send } from "./api.js";
import { amount, Empty, Err, LABEL, Status, useLoad } from "./ui.jsx";

export default function CrossCheck() {
  const { data, error } = useLoad(() => get("/documents?limit=200"), []);
  const [a, setA] = useState(""), [b, setB] = useState(""), [tol, setTol] = useState("0.01"), [res, setRes] = useState(null), [err, setErr] = useState(null), [busy, setBusy] = useState(false), [only, setOnly] = useState(true);
  const docs = (data?.documents || []).filter((d) => d.records);
  const run = async (e) => {
    e.preventDefault(); setBusy(true); setErr(null); setRes(null);
    try { setRes(await send("POST", "/cross-verify", { left_id: a, right_id: b, tolerance: tol })); } catch (x) { setErr(x); }
    setBusy(false);
  };
  const pick = (l, v, set) => <label>{l}<select className="doc" value={v} onChange={(e) => set(e.target.value)}><option value="">Choose a document</option>{docs.map((d) => <option key={d.id} value={d.id}>{d.filename} ({d.records})</option>)}</select></label>;
  const rows = res?.results.filter((r) => !only || r.status !== "match") || [];
  return <main>
    <h1>Cross-check two documents</h1>
    <p className="lead">Compares invoices by number: a PDF against another PDF, or against an Excel or CSV ledger.</p>
    <form className="filters" onSubmit={run}>{pick("Document A", a, setA)}{pick("Document B", b, setB)}
      <label>Allowed difference<input className="num" inputMode="decimal" value={tol} onChange={(e) => setTol(e.target.value)} /></label>
      <button className="primary" disabled={!a || !b || a === b || busy}>{busy ? "Comparing…" : "Compare"}</button></form>
    <Err e={error || err} />
    {res && <>
      <dl className="summary">{["mismatch", "missing_right", "missing_left", "match"].map((k) => <div key={k}><dt><Status s={k} /></dt><dd>{res.summary[k]}</dd></div>)}</dl>
      <label className="check"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} /> Show only differences</label>
      {!rows.length ? <Empty title="No differences">All invoices in these documents agree.</Empty> :
        <div className="scroll"><table><thead><tr><th>Invoice</th><th>Result</th><th>What differs</th><th className="num">Total in A</th><th className="num">Total in B</th></tr></thead>
          <tbody>{rows.map((r, i) => <tr key={i}><td><a href={`#/documents/${r.left ? a : b}/${(r.left || r.right).record_id}`}>{(r.left || r.right).invoice_number || "No number"}</a><div className="hint">{(r.left || r.right).supplier_name}</div></td>
            <td><Status s={r.status} /></td>
            <td>{r.differences.map((d, j) => <div key={j}>{LABEL[d.field]}: {d.left} in A, {d.right} in B</div>)}
              {(r.line_differences || []).map((d, j) => <div key={"l" + j}>Line {d.line}: {d.problem === "missing_right" ? `“${d.left}” is not in B` : d.problem === "missing_left" ? `“${d.right}” is not in A` : `${d.problem.replace("_", " ")} ${d.left} in A, ${d.right} in B`}</div>)}
              {r.not_compared.length > 0 && <div className="hint">On one side only: {r.not_compared.map((k) => LABEL[k].toLowerCase()).join(", ")}</div>}</td>
            <td className="num nowrap">{amount(r.left?.total, r.left?.currency)}</td><td className="num nowrap">{amount(r.right?.total, r.right?.currency)}</td></tr>)}</tbody></table></div>}
    </>}
  </main>;
}
