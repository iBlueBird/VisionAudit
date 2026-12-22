"use client";
import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Search, Table2, TriangleAlert } from "lucide-react";
import { api } from "@/lib/client";
import type { Cell, Page } from "@/lib/types";
import { displayText } from "@/lib/presentation";
export const human = (value: string) => value.replaceAll("_", " ").replace(/^./, c => c.toUpperCase());
function cell(value: Cell) {
  if (value === null) return "—";
  if (typeof value === "number") return Number.isInteger(value) ? value.toLocaleString("en-US") : Number(value.toPrecision(5)).toString();
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return displayText(value);
}
type Filter = {column: string; options: string[]};
export function FindingsTable({id, table, title, description, filter}: {id: string; table: string; title: string; description?: string; filter?: Filter}) {
  const [queryDraft, setQueryDraft] = useState("");
  const [query, setQuery] = useState("");
  const [selection, setSelection] = useState("");
  const [offset, setOffset] = useState(0);
  const [retry, setRetry] = useState(0);
  const key = JSON.stringify([id, table, offset, query, selection, retry]);
  const [response, setResponse] = useState<{key: string; page?: Page; error?: string}>({key: ""});
  useEffect(() => {
    const controller = new AbortController();
    api.findings(id, table, offset, query, filter?.column, selection, controller.signal)
      .then(page => { if (!controller.signal.aborted) setResponse({key, page}); })
      .catch((err: Error) => { if (!controller.signal.aborted) setResponse({key, error: err.message}); });
    return () => controller.abort();
  }, [id, table, offset, query, selection, filter?.column, key]);
  const current = response.key === key ? response : null;
  const page = current?.page;
  return <section className="panel table-panel">
    <div className="panel-heading">
      <div><h2>{title}</h2>{description && <p className="muted text-sm">{description}</p>}<p className="muted text-xs mt-1">Long text is shortened for display; JSON preserves the complete value.</p></div>
      <Table2 size={18} className="muted" aria-hidden/>
    </div>
    <form className="filter-bar" onSubmit={e => {e.preventDefault(); setOffset(0); setQuery(queryDraft);}}>
      <label className="searchbox"><Search size={16}/><input aria-label={"Search " + title} placeholder="Search findings" maxLength={200} value={queryDraft} onChange={e => setQueryDraft(e.target.value)}/></label>
      {filter && <label className="filter-select"><span className="sr-only">Filter {human(filter.column)}</span><select value={selection} onChange={e => {setOffset(0);setSelection(e.target.value);}}>
        <option value="">All {human(filter.column).toLowerCase()} values</option>{filter.options.map(x => <option key={x} value={x}>{human(x)}</option>)}
      </select></label>}
      <button className="button secondary" type="submit">Search</button>
      {(query || selection) && <button type="button" className="button plain" onClick={() => {setQueryDraft("");setQuery("");setSelection("");setOffset(0);}}>Clear</button>}
    </form>
    {!current && <div role="status" className="empty compact">Loading findings…</div>}
    {current?.error && <div role="alert" className="notice danger"><TriangleAlert size={18}/><span>{current.error}</span><button className="button secondary" onClick={() => setRetry(x => x+1)}>Retry</button></div>}
    {page && (page.rows.length ? <>
      <div className="table-scroll" tabIndex={0} aria-label={title + " table"}>
        <table><thead><tr>{page.columns.map(column => <th key={column} scope="col">{human(column)}</th>)}</tr></thead>
          <tbody>{page.rows.map((row, index) => <tr key={page.offset+index}>{row.map((value, i) =>
            <td title={typeof value === "string" && value.length < 1024 ? value : undefined} key={i}>{cell(value)}</td>)}</tr>)}</tbody>
        </table>
      </div>
      <div className="pagination"><span>Rows {offset + 1}–{offset + page.rows.length} · 25 per page</span>
        <div className="flex gap-2"><button className="button secondary icon-button" aria-label="Previous page" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 25))}><ChevronLeft size={18}/></button>
          <button className="button secondary icon-button" aria-label="Next page" disabled={page.next_offset === null} onClick={() => setOffset(page.next_offset ?? offset)}><ChevronRight size={18}/></button></div></div>
    </> : <div className="empty compact">No observed rows match this view.{offset > 0 && <button className="button secondary" onClick={() => setOffset(0)}>First page</button>}</div>)}
  </section>;
}

export function Bars({title, data, subtitle}: {title: string; data: {label: string; value: number}[]; subtitle?: string}) {
  const max = Math.max(1, ...data.map(d => d.value));
  return <section className="panel chart-panel">
    <div className="panel-heading"><div><h2>{title}</h2>{subtitle && <p className="muted text-sm">{subtitle}</p>}</div></div>
    {data.length ? <div className="chart-list">{data.map((row, i) => <div className="bar-row" key={i}>
      <span className="bar-label" title={displayText(row.label)}>{displayText(row.label)}</span>
      <div className="bar-track" aria-hidden><div className="bar-fill" style={{width: `${row.value/max*100}%`}}/></div>
      <strong>{row.value.toLocaleString("en-US")}</strong>
    </div>)}</div> : <div className="empty compact">No observed values.</div>}
  </section>;
}

export function PagedChart({id, table, title, labelColumn, valueColumn}: {id: string; table: string; title: string; labelColumn: string; valueColumn: string}) {
  const [state, setState] = useState<{rows: {label: string; value: number}[]; error?: string} | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    api.findings(id, table, 0, "", "", "", controller.signal).then(page => {
      const label = page.columns.indexOf(labelColumn), value = page.columns.indexOf(valueColumn);
      const classId = page.columns.indexOf("class_id");
      const rows = page.rows.slice(0,8).flatMap(row => typeof row[value] === "number" ?
        [{label: String(row[label] ?? (classId !== -1 ? "Class " + row[classId] : "Unknown")), value: row[value]}] : []);
      if (!controller.signal.aborted) setState({rows});
    }).catch((err: Error) => { if (!controller.signal.aborted) setState({rows: [], error: err.message}); });
    return () => controller.abort();
  }, [id, table, labelColumn, valueColumn]);
  if (!state) return <section className="panel"><h2>{title}</h2><p role="status" className="empty compact">Loading observed distribution…</p></section>;
  if (state.error) return <section className="panel"><h2>{title}</h2><p role="alert" className="notice danger">{state.error}</p></section>;
  return <Bars title={title} data={state.rows} subtitle="First 8 observed categories; see the paginated table for all rows."/>;
}
