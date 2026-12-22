"use client";
import { useEffect, useRef, useState } from "react";
import { Activity, AlertCircle, ArrowRight, Braces, CheckCircle2, Database, FileText,
  Image as ImageIcon, Layers3, LayoutDashboard, Menu, Moon, Plus, ScanLine, Settings, ShieldCheck,
  Split, Sun, X, PanelLeftClose, PanelLeftOpen, Download, RefreshCw, TriangleAlert } from "lucide-react";
import AuditForm from "./audit-form";
import { Bars, FindingsTable, PagedChart, human } from "./findings";
import { api, ApiError } from "@/lib/client";
import type { AuditRequest, AuditSummary, Capabilities, Coverage, Job, Results } from "@/lib/types";

const nav = [
  {name:"Overview", icon: LayoutDashboard}, {name:"New Audit", icon: Plus},
  {name:"Image Integrity & Quality", icon: ImageIcon}, {name:"Duplicate Detection", icon: Layers3},
  {name:"Data Leakage", icon: Split}, {name:"Annotation Validation", icon: ScanLine},
  {name:"Dataset Statistics", icon: Database}, {name:"Reports", icon: FileText}, {name:"Settings", icon: Settings},
] as const;
type Section = typeof nav[number]["name"];
const descriptions: Record<Section, string> = {
  Overview: "Review observed dataset quality evidence and analysis coverage.",
  "New Audit": "Configure and run a local dataset audit.",
  "Image Integrity & Quality": "Inspect recorded files and measured image quality.",
  "Duplicate Detection": "Explore exact groups and direct perceptual candidates.",
  "Data Leakage": "Review duplicate evidence across dataset splits.",
  "Annotation Validation": "Inspect supported detection annotations and validation issues.",
  "Dataset Statistics": "Explore observed resolution, split and class distributions.",
  Reports: "Review and export available audit evidence.",
  Settings: "Local connection and dashboard appearance.",
};
const coverageLabels: Record<string,string> = {integrity:"Image integrity",quality:"Image quality",duplicates:"Duplicates",leakage:"Data leakage",annotations:"Annotations",statistics:"Dataset statistics"};
function Badge({state}: {state: string}) {
  return <span className={"badge " + (["complete","completed","connected"].includes(state) ? "good" : ["incomplete","running","queued","connecting"].includes(state) ? "warn" : ["failed","disconnected"].includes(state) ? "bad" : "neutral")}><span className="dot"/>{human(state)}</span>;
}
function Metric({label,value,detail}: {label:string;value:number|null|undefined;detail?:string}) {
  return <article className="metric"><p>{label}</p><strong>{value === undefined || value === null ? "—" : value.toLocaleString("en-US")}</strong><small>{detail || (value == null ? "Not available" : "Observed evidence")}</small></article>;
}
function CoveragePanel({summary}: {summary:AuditSummary}) {
  return <section className="panel"><div className="panel-heading"><div><h2>Analysis coverage</h2><p className="muted text-sm">Completion describes inspection, not dataset quality.</p></div><ShieldCheck size={20} className="accent"/></div>
    <div className="coverage-grid">{Object.entries(coverageLabels).map(([key,label]) => <div className="coverage-row" key={key}><span>{label}</span><Badge state={summary.coverage[key] || "disabled"}/></div>)}</div>
    {Object.values(summary.coverage).includes("incomplete") && <div className="notice warning mt-4"><TriangleAlert size={18}/><span>Incomplete analysis: observed results are not proof that other issues are absent.</span></div>}
  </section>;
}
function ModuleNotice({status}: {status: Coverage | undefined}) {
  if (status === "disabled" || !status) return <div className="notice"><AlertCircle size={18}/> This module was disabled for the selected audit.</div>;
  return status === "incomplete" ? <div className="notice warning"><TriangleAlert size={18}/> Coverage is incomplete. Results represent observed evidence only.</div> : <div className="notice success"><CheckCircle2 size={18}/> Analysis complete for the configured inspection.</div>;
}
function NoAudit({onStart}: {onStart: () => void}) {
  return <section className="panel empty full"><div className="empty-icon"><ScanLine size={36}/></div><h2>No completed audit selected</h2><p>Run a dataset audit to see genuine findings here. Nothing is scored or uploaded.</p><button className="button primary" onClick={onStart}><Plus size={18}/> New audit</button></section>;
}
function Data({section, result, id}: {section: Section; result: Results; id:string}) {
  const s = result.summary;
  const c = s.coverage;
  if (section === "Overview") return <>
    <div className="overview-banner"><div><div className="eyebrow">OBSERVED DATASET EVIDENCE</div><h2>Audit results</h2><p>Completed scan · {s.integrity.total_files.toLocaleString()} files observed</p></div><Badge state="completed"/></div>
    <div className="metric-grid">
      <Metric label="Image candidates" value={s.integrity.image_candidates} detail="Supported extensions"/>
      <Metric label="Readable images" value={s.integrity.readable} detail="Decoded successfully"/>
      <Metric label="Unreadable images" value={s.integrity.unreadable} detail="Integrity findings"/>
      <Metric label="Quality warnings" value={s.quality?.warning_count} detail={s.quality ? "Heuristic warnings" : "Module disabled"}/>
      <Metric label="Exact duplicate groups" value={s.duplicates?.exact_groups} detail={s.duplicates ? "Identical bytes" : "Module disabled"}/>
      <Metric label="Near-duplicate candidates" value={s.duplicates?.near_matches} detail={s.duplicates ? "Direct heuristic matches" : "Module disabled"}/>
      <Metric label="Cross-split leakage" value={c.leakage === "disabled" ? undefined : s.duplicates?.leakage_findings} detail={c.leakage === "disabled" ? "Module disabled":"Direct evidence"}/>
      <Metric label="Annotation issues" value={s.annotations?.issues} detail={s.annotations ? "Observed issues":"Module disabled"}/>
    </div>
    <div className="overview-grid"><CoveragePanel summary={s}/>{s.statistics && s.statistics.valid_objects !== null
      ? <PagedChart key={id} id={id} table="classes" title="Class object distribution" labelColumn="name" valueColumn="object_count"/>
      : <section className="panel"><h2>Class distribution</h2><p className="empty compact">Unavailable. Enable annotation validation and statistics in a new audit.</p></section>}</div>
    <section className="panel"><h2>Interpretation notes</h2><ul className="notes-list">{s.limitations.map(x => <li key={x}>{x}</li>)}</ul></section>
  </>;
  if (section === "Image Integrity & Quality") return <>
    <ModuleNotice status={c.integrity}/><ModuleNotice status={c.quality}/>
    <div className="metric-grid"><Metric label="Readable" value={s.integrity.readable}/><Metric label="Unreadable" value={s.integrity.unreadable}/><Metric label="Skipped" value={s.integrity.skipped}/><Metric label="Quality warnings" value={s.quality?.warning_count}/></div>
    {s.quality && <Bars title="Quality warning types" data={Object.entries(s.quality.issue_counts).map(([label,value]) => ({label:human(label),value}))}/>}
    <FindingsTable key={id+"images"} id={id} table="images" title="Image records" description="Inventory includes unsupported regular files. Paths are dataset-relative. Measurements are unavailable when quality analysis is disabled or failed." filter={{column:"status",options:["readable","unreadable","unsupported","skipped"]}}/>
    <FindingsTable key={id+"discovery"} id={id} table="discovery_issues" title="Discovery issues"/>
  </>;
  if (section === "Duplicate Detection") return <><ModuleNotice status={c.duplicates}/>{s.duplicates && <>
    <div className="metric-grid"><Metric label="Exact groups" value={s.duplicates.exact_groups}/><Metric label="Redundant files" value={s.duplicates.redundant_files}/><Metric label="Near pairs" value={s.duplicates.near_matches}/><Metric label="Excluded candidates" value={s.duplicates.excluded_candidates}/></div>
    <p className="muted text-sm">Hash search: {s.duplicate_search?.comparisons.toLocaleString() ?? "—"} comparisons. {s.duplicate_search?.limit_reason ? "Limit reached: "+human(s.duplicate_search.limit_reason) : "No search limit reported."} Near matches are not deletion recommendations.</p>
    <FindingsTable key={id+"duplicates"} id={id} table="duplicates" title="Duplicate evidence" description="Exact group members and direct near-pair paths, split assignments and Hamming distance." filter={{column:"type", options:["exact","near"]}}/>
  </>}</>;
  if (section === "Data Leakage") return <><ModuleNotice status={c.leakage}/>{s.duplicates && c.leakage !== "disabled" && <>
    <div className="metric-grid"><Metric label="Cross-split findings" value={s.duplicates.leakage_findings}/><Metric label="Unassigned images" value={s.duplicates.unassigned_images}/><Metric label="Ambiguous assignments" value={s.duplicates.ambiguous_assignments}/></div>
    <FindingsTable key={id+"leakage"} id={id} table="leakage" title="Cross-split direct evidence" description="Each finding number identifies its left and right members; exact findings are not expanded into Cartesian pairs." filter={{column:"type",options:["exact","near"]}}/>
  </>}</>;
  if (section === "Annotation Validation") return <><ModuleNotice status={c.annotations}/>{s.annotations && <>
    <div className="metric-grid"><Metric label="Valid records" value={s.annotations.valid_records}/><Metric label="Invalid records" value={s.annotations.invalid_records}/><Metric label="Missing annotations" value={s.annotations.missing_annotations}/><Metric label="Skipped records" value={s.annotations.skipped_records}/><Metric label="Background images" value={s.annotations.background_images}/><Metric label="Uninspected images" value={s.annotations.uninspected_images}/></div>
    <p className="muted text-sm">Format: {result.config?.annotations?.format.toUpperCase() ?? "Unavailable"} · Geometry validation only; not semantic annotation correctness.</p>
    <FindingsTable key={id+"annissues"} id={id} table="annotation_issues" title="Annotation issues" description="Missing, orphan, invalid class, invalid bounding-box, malformed and skipped issue codes." filter={{column:"kind",options:["invalid_record","skipped_record","uninspected","issue"]}}/>
    <FindingsTable key={id+"annimages"} id={id} table="annotation_images" title="Per-image annotation status" filter={{column:"status",options:["annotated","background","missing","invalid","partial","uninspected"]}}/>
  </>}</>;
  if (section === "Dataset Statistics") return <><ModuleNotice status={c.statistics}/>{s.statistics && <>
    <div className="metric-grid"><Metric label="Images in scope" value={s.statistics.total_images}/><Metric label="Readable in scope" value={s.statistics.readable_images}/><Metric label="Valid objects" value={s.statistics.valid_objects}/><Metric label="Class imbalance ratio" value={s.statistics.imbalance_ratio} detail="Undefined when unavailable"/></div>
    {s.statistics.scope_issue && <p className="notice warning">{human(s.statistics.scope_issue)}</p>}
    <div className="overview-grid"><Bars title="Images per split" data={s.statistics.splits.map(x => ({label:human(x.split),value:x.images}))}/>
      <PagedChart key={id+"resolution"} id={id} table="resolutions" title="Resolution distribution" labelColumn="resolution" valueColumn="images"/></div>
    <FindingsTable key={id+"res"} id={id} table="resolutions" title="Resolution counts"/>
    {s.statistics.valid_objects !== null ? <>
      <div className="overview-grid"><PagedChart key={id+"objects"} id={id} table="classes" title="Class object counts" labelColumn="name" valueColumn="object_count"/>
      <PagedChart key={id+"classimages"} id={id} table="classes" title="Class image counts" labelColumn="name" valueColumn="image_count"/></div>
      <Bars title="Bounding-box area distribution" data={Object.entries(s.statistics.bbox_area_distribution || {}).map(([label,value]) => ({label:human(label),value}))}/>
      <FindingsTable key={id+"classes"} id={id} table="classes" title="Class statistics"/>
      <FindingsTable key={id+"splitclasses"} id={id} table="split_classes" title="Per-split class distribution" filter={{column:"split",options:["train","validation","test","unknown"]}}/>
    </> : <div className="notice">Class and bounding-box distributions require annotation validation.</div>}
  </>}</>;
  if (section === "Reports") return <>
    <section className="panel"><div className="panel-heading"><div><h2>Audit report</h2><p className="muted text-sm">Versioned, machine-readable evidence.</p></div><Braces size={24} className="accent"/></div>
      <dl className="metadata"><dt>Audit ID</dt><dd className="break-all">{id}</dd><dt>Schema version</dt><dd>{s.schema_version}</dd><dt>VisionAudit version</dt><dd>{s.visionaudit_version}</dd><dt>Report status</dt><dd>{result.report ? "Available" : "Full report exceeds API response limit"}</dd></dl>
      {result.report ? <button className="button primary mt-4" onClick={() => {
        const url = URL.createObjectURL(new Blob([JSON.stringify(result.report,null,2)],{type:"application/json"}));
        const anchor = document.createElement("a");anchor.href=url;anchor.download="visionaudit-"+id+".json";anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
      }}><Download size={17}/> Download JSON</button> : <div className="notice warning mt-4">Full JSON is not returned by the API. Use the CLI to export complete evidence.</div>}
    </section><CoveragePanel summary={s}/>
    <section className="panel"><h2>Full JSON, CSV and offline HTML</h2><p className="muted text-sm my-3">Use the CLI with the same audit options and a new report directory outside the dataset. The dashboard does not provide unsupported CSV or HTML download buttons.</p>
      <pre className="code-block">visionaudit scan ./dataset --quality --duplicates --statistics --report-dir ./reports</pre>
      <p className="hint">Add your annotation, leakage, split and threshold options to reproduce the selected audit.</p></section>
  </>;
  return null;
}
export default function Dashboard() {
  const [section,setSection] = useState<Section>("Overview");
  const [collapsed,setCollapsed] = useState(false);
  const [mobileOpen,setMobileOpen] = useState(false);
  const [theme,setTheme] = useState<"light"|"dark">("light");
  const [capabilities,setCapabilities] = useState<Capabilities|null>(null);
  const [connection,setConnection] = useState<"connecting"|"connected"|"disconnected">("connecting");
  const [job,setJob] = useState<Job|null>(null);
  const [jobId,setJobId] = useState<string|null>(null);
  const [resultState,setResultState] = useState<{ id: string; data: Results } | null>(null);
  const results = resultState?.id === jobId ? resultState.data : null;
  const menuRef = useRef<HTMLButtonElement>(null);
  const sidebarRef = useRef<HTMLElement>(null);
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const [pollEpoch,setPollEpoch] = useState(0);
  const [connectionEpoch,setConnectionEpoch] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api.capabilities(controller.signal).then(value => {if (!controller.signal.aborted) {setCapabilities(value);setConnection("connected");}})
      .catch(() => {if (!controller.signal.aborted) {setCapabilities(null);setConnection("disconnected");}});
    return () => controller.abort();
  }, [connectionEpoch]);
  useEffect(() => {
    document.documentElement.classList.toggle("dark",theme === "dark");
  }, [theme]);
  useEffect(() => {
    if (!jobId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const status = await api.status(jobId,controller.signal);
        if (controller.signal.aborted) return;
        setJob(status);setConnection("connected");
        if (status.state === "completed") {
          const data = await api.results(jobId,controller.signal);
          if (!controller.signal.aborted) setResultState({id:jobId,data});
        } else if (status.state === "queued" || status.state === "running") {
          timer = setTimeout(poll, 1000);
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Backend request failed.");
        if (err instanceof ApiError && err.status === 404) { setJob(null);setResultState(null); }
        else setConnection("disconnected");
      }
    };
    void poll();
    return () => {controller.abort(); if (timer) clearTimeout(timer);};
  }, [jobId,pollEpoch]);
  function closeMobile() {
    setMobileOpen(false);
    requestAnimationFrame(() => menuRef.current?.focus());
  }
  useEffect(() => {
    if (!mobileOpen) return;
    const drawer = sidebarRef.current;
    const focusable = () => Array.from(drawer?.querySelectorAll<HTMLButtonElement>(
      'button:not([disabled])'
    ) ?? []).filter(button => button.getClientRects().length > 0);
    focusable()[0]?.focus();
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setMobileOpen(false);
        requestAnimationFrame(() => menuRef.current?.focus());
      }
      if (event.key === "Tab") {
        const items = focusable();
        const first = items[0], last = items.at(-1);
        if (event.shiftKey && document.activeElement === first && last) {
          event.preventDefault(); last.focus();
        } else if (!event.shiftKey && document.activeElement === last && first) {
          event.preventDefault(); first.focus();
        }
      }
    };
    const desktop = window.matchMedia("(min-width: 761px)");
    const resize = () => { if (desktop.matches) setMobileOpen(false); };
    desktop.addEventListener("change",resize);
    document.addEventListener("keydown", close);
    return () => {
      desktop.removeEventListener("change",resize);
      document.removeEventListener("keydown", close);
    };
  }, [mobileOpen]);
  function navigate(next:Section) {setSection(next);if (mobileOpen) closeMobile();}
  async function start(request: AuditRequest) {
    setBusy(true);setError("");
    try {
      const started = await api.submit(request);
      setResultState(null);setJob(started);setJobId(started.audit_id);setPollEpoch(x=>x+1);setSection("Overview");setConnection("connected");
    } catch (err) {
      if (err instanceof ApiError && [401,502,503].includes(err.status)) setConnection("disconnected");
      throw err;
    } finally {setBusy(false);}
  }
  function reconnect() {setConnection("connecting");setConnectionEpoch(x=>x+1);}
  const running = job?.state === "queued" || job?.state === "running";
  const active = busy || (running && !error);
  return <div className={"workspace " + (collapsed ? "collapsed" : "")}>
    <a className="skip-link" href="#content" tabIndex={mobileOpen ? -1 : undefined}>Skip to content</a>
    {mobileOpen && <button className="mobile-overlay" aria-label="Close navigation" tabIndex={-1} onClick={closeMobile}/>}
    <aside ref={sidebarRef} className={"sidebar " + (mobileOpen ? "mobile-open" : "")} role={mobileOpen ? "dialog" : undefined} aria-modal={mobileOpen ? true : undefined} aria-label="Main navigation">
      <div className="brand"><div className="brand-mark"><ScanLine size={24}/></div><div className="brand-type"><strong>VisionAudit</strong><small>by BlueBird</small></div>
        <button className="mobile-close icon-button" aria-label="Close sidebar" onClick={closeMobile}><X size={20}/></button></div>
      <p className="nav-caption">WORKSPACE</p>
      <nav>{nav.map(({name,icon:Icon}) => <button key={name} title={name} aria-label={name} aria-current={section===name ? "page" : undefined} className={"nav-item "+(section===name?"selected":"")} onClick={()=>navigate(name)}><Icon size={19}/><span>{name}</span></button>)}</nav>
      <div className="sidebar-footer"><div className="local-indicator"><ShieldCheck size={18}/><span><strong>Local workspace</strong><small>No dataset uploads</small></span></div>
        <button className="button plain sidebar-toggle" onClick={()=>setCollapsed(x=>!x)} aria-expanded={!collapsed} aria-label={collapsed ? "Expand sidebar":"Collapse sidebar"}>{collapsed?<PanelLeftOpen size={19}/>:<><PanelLeftClose size={19}/><span>Collapse sidebar</span></>}</button></div>
    </aside>
    <div className="main-area" inert={mobileOpen}>
      <header className="topbar"><div className="flex items-center gap-3 min-w-0"><button ref={menuRef} className="icon-button mobile-menu" aria-label="Open navigation" aria-expanded={mobileOpen} onClick={()=>setMobileOpen(x=>!x)}><Menu size={23}/></button><span className="breadcrumb">Workspace <span>/</span> <strong>{section}</strong></span></div>
        <div className="top-actions"><Badge state={connection}/><button className="icon-button theme-toggle" title="Toggle theme" aria-label={theme==="light"?"Enable dark theme":"Enable light theme"} onClick={()=>setTheme(t=>t==="light"?"dark":"light")}>{theme==="light"?<Moon size={19}/>:<Sun size={19}/>}</button></div></header>
      <main id="content" className="content">
        <div className="page-heading"><div><p className="eyebrow">VISIONAUDIT / LOCAL AUDIT ENGINE</p><h1>{section}</h1><p>{descriptions[section]}</p></div>
          {section !== "New Audit" && <button className="button primary" onClick={()=>navigate("New Audit")} disabled={active}><Plus size={18}/> New audit</button>}</div>
        {job && <section className="job-strip" aria-live="polite">
          <div className="flex items-center gap-3 min-w-0"><div className="job-icon"><Activity size={20}/></div><div className="min-w-0"><div className="flex items-center flex-wrap gap-2"><strong>Audit {job.state==="completed" ? "completed" : job.state==="failed" ? "failed" : "in progress"}</strong><Badge state={job.state}/></div><small className="muted break-all">ID {job.audit_id}</small></div></div>
          <div className="job-detail"><span>{job.state === "completed" ? "Last stage: " : ""}{job.stage ? human(job.stage) : "Waiting"}</span><strong>{job.observed_files.toLocaleString()} files observed</strong></div>
        </section>}
        {job?.state==="failed" && <div role="alert" className="notice danger"><TriangleAlert size={18}/>{job.error==="result_limit"?"Result exceeded the retained report limit. Use the CLI.":"Audit failed. Check your local dataset path and configuration."}</div>}
        {error && <div role="alert" className="notice danger"><AlertCircle size={18}/><span>{error}</span><button className="button secondary" onClick={()=>{setError("");reconnect();setPollEpoch(x=>x+1);}}>Retry</button></div>}
        {section==="New Audit" ? <AuditForm onSubmit={start} busy={active}/> : section==="Settings" ? <>
          <section className="panel"><div className="panel-heading"><div><h2>Backend connection</h2><p className="muted text-sm">Only the configured local API is contacted.</p></div><Badge state={connection}/></div>
            <dl className="metadata"><dt>Engine version</dt><dd>{capabilities?.visionaudit_version ?? "Unavailable"}</dd><dt>Report schema</dt><dd>{capabilities?.schema_version ?? "Unavailable"}</dd><dt>Concurrent workers</dt><dd>{capabilities?.workers ?? "—"}</dd><dt>Job capacity</dt><dd>{capabilities?.retention_capacity ?? "—"}</dd><dt>Max retained report</dt><dd>{capabilities ? capabilities.max_result_bytes / 1048576 + " MiB":"—"}</dd></dl>
            <button className="button secondary mt-4" onClick={reconnect}><RefreshCw size={17}/> Test connection</button>
            <p className="hint">Authentication token and backend URL are configured server-side. The browser never receives them. Restart the dashboard to change server settings.</p></section>
          <section className="panel"><h2>Appearance</h2><p className="muted text-sm my-3">Choose a readable light or dark workspace.</p><div className="flex gap-2"><button className={"button "+(theme==="light"?"primary":"secondary")} aria-pressed={theme==="light"} onClick={()=>setTheme("light")}><Sun size={18}/> Light</button><button className={"button "+(theme==="dark"?"primary":"secondary")} aria-pressed={theme==="dark"} onClick={()=>setTheme("dark")}><Moon size={18}/> Dark</button></div></section>
        </> : results && jobId ? <Data key={jobId+section} section={section} result={results} id={jobId}/> : running ? <section className="panel empty full"><div className="empty-icon"><Activity size={36}/></div><h2>Processing local dataset</h2><p role="status">Stage and observed file count are updated while the audit runs. No estimated progress percentage is shown.</p></section> : job?.state==="completed" && !error ? <section className="panel empty full" role="status">Loading audit results…</section> : <NoAudit onStart={()=>navigate("New Audit")}/>}
        <footer className="page-footer"><span>VisionAudit v1.0.0 · BlueBird</span><span>Local-first · Observations, not a quality score <ArrowRight size={13}/></span></footer>
      </main>
    </div>
  </div>;
}
