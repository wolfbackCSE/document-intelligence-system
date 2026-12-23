import { useEffect, useRef, useState } from "react";

export const STATUS = {
  queued: ["Queued", "idle"], processing: ["Processing", "busy"], completed: ["Done", "ok"], needs_review: ["Needs review", "warn"],
  failed: ["Failed", "bad"], valid: ["Valid", "ok"], approved: ["Approved", "ok"],
  match: ["Match", "ok"], mismatch: ["Mismatch", "bad"], missing_left: ["Only in B", "warn"], missing_right: ["Only in A", "warn"],
};
export function Status({ s }) {
  const [label, tone] = STATUS[s] || [s, "idle"];
  return <span className={`status ${tone}`}>{label}</span>;
}

export const LABEL = {
  invoice_number: "Invoice number", invoice_date: "Invoice date", supplier_name: "Supplier", customer_name: "Customer", currency: "Currency",
  subtotal: "Subtotal", tax: "Tax", discount: "Discount", shipping: "Shipping", total: "Total", line_items: "Line items",
};

export const amount = (v, cur) => {
  if (v === null || v === undefined || v === "") return "–";
  const [i, d] = String(v).split(".");
  return `${i.replace(/\B(?=(\d{3})+(?!\d))/g, ",")}${d ? "." + d : ""}${cur ? " " + cur : ""}`;
};
export const when = (t) => t ? new Date(t * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "";

/** Loads data, keeps the old data while refreshing, and optionally polls. */
export function useLoad(fn, deps, pollWhile) {
  const [st, set] = useState({ data: null, error: null });
  const [tick, bump] = useState(0);
  const seq = useRef(0);
  useEffect(() => {
    const n = ++seq.current;
    fn().then((data) => n === seq.current && set({ data, error: null }), (error) => n === seq.current && set((s) => ({ ...s, error })));
  }, [...deps, tick]);
  const poll = pollWhile && st.data && pollWhile(st.data);
  useEffect(() => {
    if (!poll) return;
    const t = setInterval(() => bump((x) => x + 1), 1200);
    return () => clearInterval(t);
  }, [poll]);
  return { ...st, reload: () => bump((x) => x + 1), set: (data) => set({ data, error: null }) };
}

export const Err = ({ e }) => e ? <p className="error" role="alert">{e.message}</p> : null;
export const Empty = ({ title, children }) => <div className="empty"><strong>{title}</strong><p>{children}</p></div>;
