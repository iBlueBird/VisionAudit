"use client";
import { useState } from "react";
import { ChevronDown, FolderOpen, Play, SlidersHorizontal } from "lucide-react";
import { buildAudit, defaults, type Form } from "@/lib/config";
import type { AuditRequest } from "@/lib/types";

type TextField = { [K in keyof Form]: Form[K] extends string ? K : never }[keyof Form];

export default function AuditForm({onSubmit, busy}: {onSubmit: (request: AuditRequest) => Promise<void>; busy: boolean}) {
  const [form, setForm] = useState<Form>(defaults);
  const [error, setError] = useState("");
  function change<K extends keyof Form>(key: K, value: Form[K]) {
    setForm(previous => ({...previous, [key]: value}));
    setError("");
  }
  function input(key: TextField, label: string, type = "text", placeholder?: string) {
    return <label className="field" key={key}><span>{label}</span>
      <input type={type} value={String(form[key])} onChange={event => change(key, event.target.value)}
        placeholder={placeholder} step={type === "number" ? "any" : undefined} />
    </label>;
  }
  function toggle(key: "quality" | "duplicates" | "leakage" | "statistics" | "autoSplit", title: string, description: string, disabled = false) {
    return <label className={"toggle-row " + (disabled ? "opacity-50" : "")}>
      <input type="checkbox" checked={form[key] && !disabled} disabled={disabled}
        onChange={event => change(key, event.target.checked)} />
      <span><strong>{title}</strong><small>{description}</small></span>
    </label>;
  }
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    try { await onSubmit(buildAudit(form)); }
    catch (err) { setError(err instanceof Error ? err.message : "Audit could not start."); }
  }
  return <form className="space-y-5" onSubmit={submit} noValidate>
    <section className="panel">
      <div className="section-label"><FolderOpen size={18}/><h2>Dataset location</h2></div>
      <p className="muted text-sm mb-4">Choose a path relative to the backend’s allowed dataset root. No uploads or arbitrary file browsing.</p>
      {input("dataset", "Dataset-relative path", "text", "e.g. my-dataset")}
      <p className="hint">Use <code>.</code> to audit the configured root itself.</p>
    </section>
    <section className="panel">
      <div className="section-label"><SlidersHorizontal size={18}/><h2>Audit modules</h2></div>
      <div className="module-grid">
        <div className="toggle-row immutable"><span className="check-static">✓</span><span><strong>Image integrity</strong><small>Always enabled. Inspect supported files safely.</small></span></div>
        {toggle("quality", "Image quality", "Blur, brightness, contrast and geometry.")}
        {toggle("duplicates", "Duplicate detection", "Exact hashes and perceptual similarity.")}
        {toggle("leakage", "Cross-split leakage", "Direct duplicate evidence across splits.", !form.duplicates)}
        {toggle("statistics", "Dataset statistics", "Resolution, splits and class distributions.")}
        <label className="field module-select"><span>Object detection annotations</span>
          <select value={form.annotations} onChange={e => change("annotations", e.target.value)}>
            <option value="none">Disabled</option><option value="yolo">YOLO TXT</option><option value="coco">COCO JSON</option>
          </select>
          <small className="muted">Optional annotation validation.</small>
        </label>
      </div>
      {(form.annotations !== "none" || form.statistics) && <div className="border-top mt-4 pt-4">
        <h3 className="subheading">Data layout</h3>
        <div className="fields-grid">
          {input("imageDir", "Image directory (use . for root)")}
          {form.annotations === "yolo" && <>{input("labelDir", "YOLO labels directory")}{input("classFile", "Class names file (optional)", "text", "classes.txt")}</>}
          {form.annotations === "coco" && input("annotationFile", "COCO annotation JSON")}
          {form.annotations !== "none" && <label className="field"><span>Annotation coordinate space</span>
            <select value={form.coordinateSpace} onChange={e => change("coordinateSpace", e.target.value)}>
              <option value="decoded">Decoded image</option><option value="display">EXIF display orientation</option>
            </select></label>}
        </div>
      </div>}
    </section>
    <details className="panel details">
      <summary><span><SlidersHorizontal size={18}/> Quality thresholds and resource limits</span><ChevronDown size={18}/></summary>
      <div className="space-y-5 pt-4">
        {form.quality && <div><h3 className="subheading">Image quality</h3><div className="fields-grid">
          {input("blur","Blur variance threshold","number")}{input("dark","Dark threshold (0–255)","number")}
          {input("bright","Bright threshold (0–255)","number")}{input("contrast","Contrast std. dev.","number")}
          {input("minWidth","Minimum width","number")}{input("minHeight","Minimum height","number")}
          {input("minAspect","Minimum aspect ratio (optional)","number")}{input("maxAspect","Maximum aspect ratio (optional)","number")}
        </div></div>}
        {form.duplicates && <div><h3 className="subheading">Duplicate analysis</h3><div className="fields-grid">
          {input("hamming","Hamming distance (0–63)","number")}{input("maxComparisons","Comparison limit","number")}{input("maxMatches","Match limit","number")}
        </div></div>}
        {form.statistics && <div><h3 className="subheading">Class imbalance</h3><div className="fields-grid">
          {input("minObjects","Minimum class objects","number")}{input("minProportion","Minimum class proportion (0–1)","number")}
        </div></div>}
        <div><h3 className="subheading">Resource limits</h3><div className="fields-grid">
          {input("maxPixels","Maximum image pixels","number")}{input("maxBytes","Maximum file bytes","number")}
          {form.annotations !== "none" && input("maxAnnotationBytes","Maximum annotation bytes","number")}
        </div><p className="hint">The API does not allow limits above its configured safe defaults.</p></div>
      </div>
    </details>
    {(form.duplicates || form.statistics) && <details className="panel details">
      <summary><span><FolderOpen size={18}/> Dataset split configuration</span><ChevronDown size={18}/></summary>
      <div className="pt-4 space-y-3">{toggle("autoSplit","Automatically detect splits","Recognize common train, validation and test directory names.")}
        <p className="muted text-sm">Optional comma-separated dataset-relative directory prefixes. Different split prefixes must not overlap.</p>
        <div className="fields-grid">{input("train","Training prefixes","text","images/train")}{input("validation","Validation prefixes","text","images/val")}{input("test","Test prefixes","text","images/test")}</div>
      </div>
    </details>}
    {error && <div role="alert" className="notice danger">{error}</div>}
    <div className="flex flex-wrap items-center justify-between gap-3">
      <p className="muted text-sm">Your source dataset will not be modified.</p>
      <button className="button primary" disabled={busy} type="submit"><Play size={16}/>{busy ? "Starting audit…" : "Run audit"}</button>
    </div>
  </form>;
}
