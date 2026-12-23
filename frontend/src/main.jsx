import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { get, hasKey, setKey } from "./api.js";
import { Err, useLoad } from "./ui.jsx";
import Documents from "./Documents.jsx";
import Review from "./Review.jsx";
import { Invoices, Search } from "./Search.jsx";
import CrossCheck from "./CrossCheck.jsx";

const route = () => location.hash.slice(1) || "/documents";

function Login({ onDone }) {
  const [k, setK] = useState(""), [e, setE] = useState(null), [busy, setBusy] = useState(false);
  const submit = async (ev) => {
    ev.preventDefault(); setBusy(true); setKey(k.trim());
    try { await get("/stats"); onDone(); } catch (x) { setKey(null); setE(x); }
    setBusy(false);
  };
  return <main className="login"><form onSubmit={submit}>
    <h1>Document Intelligence</h1>
    <label htmlFor="key">API key</label>
    <input id="key" type="password" autoFocus autoComplete="off" value={k} onChange={(x) => setK(x.target.value)} aria-describedby="hint" />
    <p id="hint" className="hint">The server prints this key when it starts. It is kept only for this browser tab.</p>
    <Err e={e} />
    <button className="primary" disabled={!k.trim() || busy}>{busy ? "Checking…" : "Open"}</button>
  </form></main>;
}

function App() {
  const [ready, setReady] = useState(null), [path, setPath] = useState(route());
  useEffect(() => {
    const h = () => { setPath(route()); window.scrollTo(0, 0); }, out = () => { setKey(null); setReady(false); };
    addEventListener("hashchange", h); addEventListener("docint-signout", out);
    if (!hasKey()) setKey("");
    get("/stats").then(() => setReady(true), () => setReady(false));     // also succeeds when auth is off
    return () => { removeEventListener("hashchange", h); removeEventListener("docint-signout", out); };
  }, []);
  if (ready === null) return null;
  if (!ready) return <Login onDone={() => setReady(true)} />;
  const [, page, id, sub] = path.split("/");
  return <>
    <header className="top"><a className="brand" href="#/documents">Document Intelligence</a><Nav page={page} /></header>
    {page === "documents" && !id && <Documents />}
    {page === "documents" && id && <Review key={id} id={id} recordId={sub ? +sub : null} />}
    {page === "invoices" && <Invoices />}
    {page === "search" && <Search />}
    {page === "cross-check" && <CrossCheck />}
  </>;
}

function Nav({ page }) {
  const { data } = useLoad(() => get("/stats"), [page]);
  const n = data?.records?.needs_review;
  return <nav aria-label="Main">
    {[["documents", "Documents"], ["invoices", "Invoices"], ["search", "Search"], ["cross-check", "Cross-check"]].map(([k, l]) =>
      <a key={k} href={`#/${k}`} aria-current={page === k ? "page" : undefined}>{l}{k === "invoices" && n ? <span className="count" title={`${n} need review`}>{n}</span> : null}</a>)}
  </nav>;
}

createRoot(document.getElementById("root")).render(<App />);
