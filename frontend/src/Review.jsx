import { useEffect, useState } from "react";
import { blob, download, get, send } from "./api.js";
import { Empty, Err, LABEL, Status, useLoad, when } from "./ui.jsx";

const FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "discount", "shipping", "tax", "total"];
const ITEM = ["description", "quantity", "unit_price", "amount"];

export default function Review({ id, recordId }) {
  const { data: d, error, reload } = useLoad(() => get(`/documents/${id}`), [id], (x) => ["queued", "processing"].includes(x.status));
  const [page, setPage] = useState(1);
  const recs = d?.records || [];
  const current = recordId ?? (recs.find((r) => r.status === "needs_review") || recs[0])?.id;
  const rec = recs.find((r) => r.id === current);
  useEffect(() => { if (rec) setPage(rec.page_from || 1); }, [rec?.id]);
  if (!d) return <main><Err e={error} /></main>;
  const idx = recs.indexOf(rec), go = (r) => { location.hash = `/documents/${id}/${r.id}`; };
  return <main className="wide">
    <div className="bar"><div><a href="#/documents" className="back">Documents</a><h1>{d.filename}</h1></div>
      <div className="right"><Status s={d.status} /><button onClick={() => download(`/documents/${id}/file`, d.filename)}>Download original</button></div></div>
    <Err e={error} />
    {["queued", "processing"].includes(d.status) && <div className="notice"><progress max="1" value={d.progress} aria-label="Progress" /> {d.page_count ? `${d.pages_done} of ${d.page_count} pages read` : "Waiting to start"}</div>}
    {d.error && <p className={d.status === "failed" ? "error" : "notice"}>{d.error}</p>}
    {d.pages_failed > 0 && <p className="notice">{d.pages_failed} {d.pages_failed === 1 ? "page" : "pages"} could not be read: {d.pages.filter((p) => p.method === "failed").slice(0, 20).map((p) => p.page_no).join(", ")}.</p>}
    <div className="split">
      <PageView d={d} page={page} setPage={setPage} />
      <div>
        {recs.length > 1 && <div className="switch"><button disabled={idx <= 0} onClick={() => go(recs[idx - 1])}>Previous</button>
          <select aria-label="Invoice" value={current} onChange={(e) => go({ id: e.target.value })}>
            {recs.map((r, i) => <option key={r.id} value={r.id}>{`${i + 1} of ${recs.length}: ${r.invoice_number || "no number"}${r.status === "needs_review" ? " (needs review)" : ""}`}</option>)}
          </select><button disabled={idx >= recs.length - 1} onClick={() => go(recs[idx + 1])}>Next</button></div>}
        {current ? <Editor key={current} id={current} onSaved={reload} onPage={setPage} /> :
          !["queued", "processing", "failed"].includes(d.status) && <Empty title="No invoice found">The text was read and can be searched, but it does not look like an invoice.</Empty>}
        <History items={d.history} rec={current} />
      </div>
    </div>
  </main>;
}

function PageView({ d, page, setPage }) {
  const visual = ["pdf", "image"].includes(d.kind);
  const [mode, setMode] = useState(visual ? "image" : "text"), [src, setSrc] = useState(null), [text, setText] = useState(null), [err, setErr] = useState(null);
  const info = d.pages.find((p) => p.page_no === page);
  useEffect(() => {
    let url, dead = false;
    setErr(null);
    if (!info) return;
    if (mode === "image") blob(`/documents/${d.id}/pages/${page}/image`).then((b) => { if (!dead) { url = URL.createObjectURL(b); setSrc(url); } }, (e) => !dead && setErr(e));
    else get(`/documents/${d.id}/pages/${page}`).then((x) => !dead && setText(x.text), (e) => !dead && setErr(e));
    return () => { dead = true; if (url) URL.revokeObjectURL(url); setSrc(null); setText(null); };
  }, [d.id, page, mode, !!info]);
  if (!info) return <section className="page" />;
  return <section className="page" aria-label="Original document">
    <div className="pagebar">
      <button disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="Previous page">←</button>
      <span>{info.label || "Page"} {page} of {d.page_count}</span>
      <button disabled={page >= d.page_count} onClick={() => setPage(page + 1)} aria-label="Next page">→</button>
      <span className="hint">{info.method === "ocr" ? `Scanned, read with ${Math.round((info.ocr_conf || 0) * 100)}% confidence` : info.method === "text" ? "Digital text" : info.method === "failed" ? "Unreadable" : ""}</span>
      {visual && <button className="end" onClick={() => setMode(mode === "image" ? "text" : "image")}>{mode === "image" ? "Show text" : "Show page"}</button>}
    </div>
    <Err e={err} />
    {mode === "image" ? src && <img src={src} alt={`Page ${page} of ${d.filename}`} /> : <pre tabIndex="0">{text}</pre>}
  </section>;
}

function Editor({ id, onSaved, onPage }) {
  const { data: r, error, set } = useLoad(() => get(`/records/${id}`), [id]);
  const [f, setF] = useState({}), [items, setItems] = useState(null), [msg, setMsg] = useState(null), [busy, setBusy] = useState(false);
  if (!r) return <Err e={error} />;
  const rows = items || r.line_items;
  const dirty = Object.keys(f).length > 0 || items !== null;
  const byField = (k) => r.issues.filter((i) => i.field === k);
  const general = r.issues.filter((i) => !i.field || i.field === "line_items");
  const save = async (approve) => {
    setBusy(true); setMsg(null);
    try {
      set(await send("PATCH", `/records/${id}`, { version: r.version, fields: f, ...(items ? { line_items: items } : {}), approve }));
      setF({}); setItems(null); setMsg({ ok: approve ? "Approved." : "Saved and checked again." }); onSaved();
    } catch (e) { setMsg({ e }); }
    setBusy(false);
  };
  const setItem = (i, k, v) => setItems(rows.map((x, j) => j === i ? { ...x, [k]: v } : x));
  return <section className="editor" aria-label="Extracted data">
    <div className="bar"><h2>Extracted data</h2><Status s={r.status} /></div>
    <div className="fields">{FIELDS.map((k) => {
      const x = r.fields[k], iss = byField(k), worst = iss.some((i) => i.severity === "error") ? "bad" : iss.some((i) => i.severity === "warning") ? "warn" : "";
      return <div key={k} className={`field ${worst}`}>
        <label htmlFor={k}>{LABEL[k]}</label>
        <input id={k} value={f[k] ?? x?.value ?? ""} placeholder={["discount", "shipping"].includes(k) ? "None" : "Not found"} onChange={(e) => setF({ ...f, [k]: e.target.value })} aria-describedby={`${k}-n`} />
        <div id={`${k}-n`} className="note">
          {iss.map((i, n) => <p key={n} className={i.severity}>{i.message}</p>)}
          {x && <p className="hint">{x.source === "manual" ? "Entered by a person" : <>{Math.round(x.confidence * 100)}% sure{x.evidence && <>, from “{x.evidence.replace(/\s+/g, " ")}”</>}</>}
            {x.page && x.source !== "manual" ? <> <button className="link" onClick={() => onPage(x.page)}>page {x.page}</button></> : null}</p>}
        </div></div>;
    })}</div>
    <h3>Line items</h3>
    {general.map((i, n) => <p key={n} className={`note ${i.severity}`}>{i.message}</p>)}
    <div className="scroll"><table className="items"><thead><tr><th>Description</th><th className="num">Quantity</th><th className="num">Unit price</th><th className="num">Amount</th><th><span className="sr">Remove</span></th></tr></thead>
      <tbody>{rows.map((it, i) => <tr key={i}>{ITEM.map((k) => <td key={k}><input aria-label={`${k.replace("_", " ")}, line ${i + 1}`} className={k === "description" ? "" : "num"} value={it[k] ?? ""} onChange={(e) => setItem(i, k, e.target.value)} /></td>)}
        <td><button className="link" aria-label={`Remove line ${i + 1}`} onClick={() => setItems(rows.filter((_, j) => j !== i))}>Remove</button></td></tr>)}</tbody></table></div>
    <button onClick={() => setItems([...rows, { description: "", quantity: "", unit_price: "", amount: "" }])}>Add line</button>
    <div className="savebar"><div role="status">{msg?.ok}</div><Err e={msg?.e} />
      {dirty && <button onClick={() => { setF({}); setItems(null); }}>Discard</button>}
      <button disabled={!dirty || busy} onClick={() => save(false)}>Save</button>
      <button className="primary" disabled={busy || (r.status === "approved" && !dirty)} onClick={() => save(true)}>{dirty ? "Save and approve" : "Approve"}</button></div>
  </section>;
}

const EVENT = { uploaded: "Uploaded", opened: "Opened", processed: "Processed", corrected: "Corrected", approved: "Approved", reprocess: "Sent for reprocessing", failed: "Failed", job_retry: "Retried after an error" };
function describe(h) {
  const x = h.detail;
  if (h.event === "corrected") return Object.entries(x).map(([k, c]) => k === "line_items" ? "line items changed" : `${LABEL[k]}: ${c.from ?? "empty"} → ${c.to ?? "empty"}`).join("; ");
  if (h.event === "processed") return `${x.records} ${x.records === 1 ? "invoice" : "invoices"}, ${x.needs_review} to review`;
  if (h.event === "opened") return `${x.pages} ${x.pages === 1 ? "page" : "pages"}`;
  return x.error || "";
}
function History({ items, rec }) {
  const shown = items.filter((h) => !h.record_id || h.record_id === rec);
  return <details className="history"><summary>History</summary><ol>{shown.map((h) => <li key={h.id}><span className="hint">{when(h.at)}, {h.actor}</span><br />{EVENT[h.event] || h.event}{describe(h) && `: ${describe(h)}`}</li>)}</ol></details>;
}

