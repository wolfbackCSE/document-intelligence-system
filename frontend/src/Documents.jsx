import { useRef, useState } from "react";
import { get, send, upload } from "./api.js";
import { Empty, Err, Status, useLoad, when } from "./ui.jsx";

const PAGE = 50;

export default function Documents() {
  const [status, setStatus] = useState(""), [offset, setOffset] = useState(0);
  const { data, error, reload } = useLoad(() => get(`/documents?limit=${PAGE}&offset=${offset}&status=${status}`), [status, offset],
    (d) => d.documents.some((x) => x.status === "queued" || x.status === "processing"));
  const [err, setErr] = useState(null);
  const act = (fn) => async () => { setErr(null); try { await fn(); } catch (e) { setErr(e); } reload(); };
  const reprocess = (d) => act(async () => {
    try { await send("POST", `/documents/${d.id}/reprocess`); } catch (e) {
      if (e.code !== "has_corrections" || !confirm("Reprocessing replaces the manual corrections in this document. Continue?")) { if (e.code !== "has_corrections") throw e; return; }
      await send("POST", `/documents/${d.id}/reprocess?force=true`);
    }
  });
  const remove = (d) => act(async () => { if (confirm(`Delete ${d.filename} and its extracted data? This cannot be undone.`)) await send("DELETE", `/documents/${d.id}`); });

  return <main>
    <Drop onDone={() => { setOffset(0); reload(); }} />
    <div className="bar"><h1>Documents</h1>
      <label>Status <select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
        <option value="">All</option><option value="processing">Processing</option><option value="needs_review">Needs review</option><option value="completed">Done</option><option value="failed">Failed</option>
      </select></label></div>
    <Err e={err || error} />
    {data && !data.total ? <Empty title={status ? "Nothing with this status" : "No documents yet"}>{status ? "Choose another status." : "Upload invoices above to get started."}</Empty> :
      <div className="scroll"><table><thead><tr><th>File</th><th>Status</th><th className="num">Pages</th><th className="num">Invoices</th><th>Uploaded</th><th><span className="sr">Actions</span></th></tr></thead>
        <tbody>{data?.documents.map((d) => <tr key={d.id}>
          <td className="file"><a href={`#/documents/${d.id}`}>{d.filename}</a>{d.error && <div className="hint">{d.error}</div>}</td>
          <td><Status s={d.status} />{d.status === "processing" &&
            <div className="progress"><progress max="1" value={d.progress} aria-label={`Progress of ${d.filename}`} /><span>{d.page_count ? `${d.pages_done} of ${d.page_count} pages` : ""}</span></div>}</td>
          <td className="num">{d.page_count ?? "–"}</td>
          <td className="num">{d.records || "–"}{d.to_review ? <div className="hint">{d.to_review} to review</div> : null}</td>
          <td className="nowrap">{when(d.created_at)}</td>
          <td className="actions">{!["queued", "processing"].includes(d.status) && <button onClick={reprocess(d)}>{d.status === "failed" ? "Retry" : "Reprocess"}</button>}<button onClick={remove(d)}>Delete</button></td>
        </tr>)}</tbody></table></div>}
    {data && data.total > PAGE && <div className="pager"><button disabled={!offset} onClick={() => setOffset(offset - PAGE)}>Previous</button>
      <span>{offset + 1}–{Math.min(offset + PAGE, data.total)} of {data.total}</span><button disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Next</button></div>}
  </main>;
}

function Drop({ onDone }) {
  const input = useRef(), [over, setOver] = useState(false), [busy, setBusy] = useState(0), [res, setRes] = useState([]), [err, setErr] = useState(null);
  const go = async (files) => {
    files = [...files];
    if (!files.length) return;
    setBusy(files.length); setErr(null); setRes([]);
    try {
      for (let i = 0; i < files.length; i += 20) {              // batches keep each request small
        const r = await upload(files.slice(i, i + 20));
        setRes((x) => [...x, ...r.documents.filter((d) => !d.accepted)]);
        onDone();
      }
    } catch (e) { setErr(e); }
    setBusy(0); input.current.value = "";
  };
  return <section className={`drop ${over ? "over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
    onDrop={(e) => { e.preventDefault(); setOver(false); go(e.dataTransfer.files); }}>
    <div><strong>Drop invoices here</strong><p className="hint">PDF, JPG, PNG, TIFF, XLSX, XLS or CSV. A PDF may hold many invoices.</p></div>
    <button className="primary" disabled={!!busy} onClick={() => input.current.click()}>{busy ? `Uploading ${busy}…` : "Choose files"}</button>
    <input ref={input} type="file" multiple hidden accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv" onChange={(e) => go(e.target.files)} />
    <Err e={err} />
    {res.length > 0 && <ul className="refused" role="status">{res.map((r, i) => <li key={i}><strong>{r.filename}</strong> was not added. {r.error.message}{r.duplicate_of && <> <a href={`#/documents/${r.duplicate_of}`}>Open it</a></>}</li>)}</ul>}
  </section>;
}
