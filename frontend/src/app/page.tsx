"use client";

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import styles from "./dashboard.module.css";

const DEMO_MODE = process.env.NEXT_PUBLIC_DEMO_MODE === "true";
const CLOUD_MODE = process.env.NEXT_PUBLIC_CLOUD_MODE === "true";
const API = CLOUD_MODE || DEMO_MODE ? "" : (process.env.NEXT_PUBLIC_API_BASE_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000");
const DEMO_NOTICE = "Portfolio Demo — Synthetic Data Only";
type Account = { username: string; role: "admin" | "auditor" };
class APIError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}
async function authenticatedFetch(url: string, options: RequestInit = {}) {
  const response = await fetch(url, {...options, credentials: "include", cache: "no-store"});
  if (response.status === 401) window.dispatchEvent(new Event("ledgermatch:expired"));
  return response;
}
const number = (n: number | undefined) => n == null ? "—" : n.toLocaleString("en-IN");
const money = (p: number) => (p / 100).toLocaleString("en-IN", { style: "currency", currency: "INR" });
const label = (s: string) => s.replaceAll("_", " ");
type Finding = { exception_id: number; control_name: string; record_id: string; description: string; severity: string; exposure_paise: number; status: string };
type Audit = { total_findings: number; findings: Finding[] };
type Procurement = { counts: { total_cases: number; total_events: number; distinct_vendors: number; distinct_purchase_documents: number }; activities: { activity: string; event_count: number }[]; purchase_categories: { category: string; case_count: number }[]; invoice_clearing_duration: { average_days: number | null }; cases_with_cancellation_or_reversal: number };
type Anomaly = { invoice_id: string; vendor_id: string; invoice_amount_paise: number; paid_amount_paise: number; anomaly_score: number; signals: { feature: string; label: string; observed: number; reference_median: number }[] };
type ML = { model: string; implementation: string; invoices_analyzed: number; total_flagged: number; findings: Anomaly[] };
type Imported = { invoice_count: number; audit: Audit; ml: ML | null };
type Upload = { name: string; text: string };
type Preview = { headers: string[]; sample: string[][]; row_count: number; sheets: string[]; sheet: string | null; targets: string[]; optional: string[]; mapping: Record<string,string> };
type Saved = {id: string; name: string; created_at: string; invoice_count: number};
type MappedResult = Imported & {csv_text: string; saved_id: string | null; name?: string};
async function datasetRequest<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  if (DEMO_MODE) throw new Error("Uploads and saved datasets are unavailable in this read-only demo.");
  const response = await authenticatedFetch(`${API}/api/datasets${path}`, {method, cache:"no-store", ...(body === undefined ? {} : {headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)})});
  const result = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof result?.detail === "string" ? result.detail : `HTTP ${response.status}`);
  return result as T;
}
type VendorMetric = {vendor_id:string; vendor_name:string; invoice_count:number; flagged_invoices:number; findings:number; high_findings:number; invoice_paise:number; paid_paise:number; potential_overpayment_paise:number; flagged_rate:number|null};
type VendorInvoice = {invoice_id:string; invoice_number:string; invoice_date:string; invoice_paise:number; paid_paise:number; findings:number; potential_overpayment_paise:number};
type VendorDetail = {vendor:VendorMetric; invoices:VendorInvoice[]};
type Evidence = {invoice:{invoice_id:string; invoice_number:string; invoice_date:string; vendor_id:string; vendor_name:string}; lines:{invoice_item_id:string; po_id:string; product_name:string; order_date:string; approval_date:string|null; ordered_quantity:number; received_by_invoice_date:number; billed_quantity:number; po_unit_price_paise:number; unit_price_paise:number; tax_paise:number}[]; receipts:{receipt_id:string; po_item_id:string; receipt_date:string; received_quantity:number}[]; payments:{payment_id:string; payment_date:string; amount_paise:number; transaction_reference:string|null}[]; invoice_paise:number; paid_paise:number; potential_overpayment_paise:number; outstanding_paise:number; findings:Omit<Finding,"exception_id"|"status">[]};
async function investigationRequest<T>(path:string, body:unknown):Promise<T>{
 const res=await authenticatedFetch(`${API}/api/investigations/${path}`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),cache:"no-store"});
 const data=await res.json().catch(()=>null);
 if(!res.ok) throw new Error(typeof data?.detail==="string"?data.detail:`HTTP ${res.status}`);
 return data as T;
}
type View = "Audit workflow" | "Vendor intelligence" | "Data imports" | "Overview" | "Reconciliation" | "Process intelligence" | "AI risk monitor";
const views: View[] = ["Overview", "Reconciliation", "Process intelligence", "AI risk monitor", "Data imports", "Vendor intelligence", "Audit workflow"];

async function request<T>(path: string, method = "GET"): Promise<T> {
  const response = await authenticatedFetch(`${API}${path}`, { method, cache: "no-store" });
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    throw new APIError(typeof result?.detail === "string" ? result.detail : `${path}: HTTP ${response.status}`, response.status);
  }
  return response.json() as Promise<T>;
}

async function analyzeUpload(upload: Upload): Promise<Imported> {
  if (DEMO_MODE) throw new Error("Financial uploads are unavailable in this read-only demo.");
  const response = await authenticatedFetch(`${API}/api/imports/analyze`, {method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({csv_text: upload.text}), cache: "no-store"});
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : `HTTP ${response.status}`);
  return result as Imported;
}

type ReviewEvent = {status:string; assignee:string; note:string; updated_at:string|null};
type ReviewFinding = Omit<Finding,"exception_id"|"status"> & ReviewEvent & {finding_key:string; history:ReviewEvent[]};
type ReviewState = {dataset_key:string; dataset_name:string; invoice_count:number; total_findings:number; by_status:Record<string,number>; findings:ReviewFinding[]};
const reviewStatuses = ["Open","Under investigation","Resolved","Dismissed"];
async function workflowRequest<T>(path:string,body:unknown):Promise<T>{
 const res=await authenticatedFetch(`${API}/api/workflow/${path}`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),cache:"no-store"});
 const data=await res.json().catch(()=>null);
 if(!res.ok)throw new Error(typeof data?.detail==="string"?data.detail:`HTTP ${res.status}`);
 return data as T;
}

type IconName = "overview" | "reconcile" | "process" | "ai" | "upload" | "vendor" | "review" | "sun" | "moon" | "refresh" | "arrow" | "database" | "alert" | "check";
const iconPaths: Record<IconName, string> = {
 overview:"M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
 reconcile:"M3 7h17m-5-5 5 5-5 5M21 17H4m5-5-5 5 5 5",
 process:"M4 4h6v6H4z M14 14h6v6h-6z M7 10v7h7M17 14V7h-7",
 ai:"M12 2v3m0 14v3M2 12h3m14 0h3M6 6l2 2m8 8 2 2M6 18l2-2m8-8 2-2M12 7l5 5-5 5-5-5z",
 upload:"M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5",
 vendor:"M4 21V3h11v18M15 10h5v11M8 7h3m-3 4h3m-3 4h3M2 21h20",
 review:"M7 3h10v3H7z M5 5H3v16h18V5h-2M7 13l3 3 7-7",
 sun:"M12 2v2m0 16v2M2 12h2m16 0h2M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10z",
 moon:"M20 15.5A9 9 0 0 1 8.5 4 9 9 0 1 0 20 15.5z",
 refresh:"M20 7v5h-5M4 17v-5h5M5 9a7 7 0 0 1 12-4l3 4M19 15a7 7 0 0 1-12 4l-3-4",
 arrow:"M5 12h14m-6-6 6 6-6 6",
 database:"M3 6a9 3 0 1 0 18 0 9 3 0 1 0-18 0M3 6v12c0 4 18 4 18 0V6M3 12c0 4 18 4 18 0",
 alert:"M12 3 2 21h20L12 3zm0 6v5m0 3v.1",
 check:"M12 3 3 7v6c0 4 5 7 9 9 4-2 9-5 9-9V7l-9-4zm-4 9 3 3 5-6"
};
function Icon({name}: {name:IconName}) {
 return <svg aria-hidden="true" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round"><path d={iconPaths[name]}/></svg>;
}
function BrandMark(){return <svg aria-hidden="true" viewBox="0 0 40 40" width="40" height="40"><rect width="40" height="40" rx="10" fill="#167d6c"/><path d="M11 11h12M11 17h9M11 23h6M11 29h8" stroke="#d3f5e9" strokeWidth="2.5" strokeLinecap="round"/><path d="m20 23 4 4 8-11" fill="none" stroke="white" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round"/></svg>}
const navigationIcons: IconName[] = ["overview","reconcile","process","ai","upload","vendor","review"];

function Dashboard({account, onLogout}: {account: Account; onLogout: () => Promise<void>}) {
  const [theme, setTheme] = useState<"light"|"dark">("light");
  useEffect(() => { try { if(window.localStorage.getItem("ledgermatch.theme")==="dark") setTheme("dark"); } catch {} }, []);
  function toggleTheme(){const next=theme==="light"?"dark":"light";setTheme(next);try{window.localStorage.setItem("ledgermatch.theme",next);}catch{}}
  const [logoutError, setLogoutError] = useState("");
  const [loggingOut, setLoggingOut] = useState(false);
  async function signOut(){setLoggingOut(true);setLogoutError("");try{await onLogout();}catch(e){setLogoutError(String(e));setLoggingOut(false);}}
  async function downloadTemplate(){
    try {const res=await authenticatedFetch(`${API}/api/datasets/template`);if(!res.ok)throw new Error(`HTTP ${res.status}`);const url=URL.createObjectURL(await res.blob());const a=document.createElement("a");a.href=url;a.download="ledgermatch_template.csv";document.body.appendChild(a);a.click();a.remove();window.setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){setUploadMessage(`Template download failed: ${String(e)}`);}
  }
  const [view, setView] = useState<View>("Overview");
  const [audit, setAudit] = useState<Audit | null>(null);
  const [procurement, setProcurement] = useState<Procurement | null>(null);
  const [procurementUnavailable, setProcurementUnavailable] = useState(false);
  const [ml, setML] = useState<ML | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [running, setRunning] = useState(false);
  const [query, setQuery] = useState("");
  const [severity, setSeverity] = useState("All");
  const [selected, setSelected] = useState<string | null>(null);

  const [activeUpload, setActiveUpload] = useState<Upload | null>(null);
  const [review,setReview]=useState<ReviewState|null>(null);
  const [reviewError,setReviewError]=useState("");
  const [reviewLoading,setReviewLoading]=useState(false);
  const [reviewKey,setReviewKey]=useState("");
  const [reviewStatus,setReviewStatus]=useState("Open");
  const [assignee,setAssignee]=useState("");
  const [reviewNote,setReviewNote]=useState("");
  const [reviewFilter,setReviewFilter]=useState("All");
  const [reviewMessage,setReviewMessage]=useState("");
  const [reviewSource,setReviewSource]=useState<Upload|null|undefined>(undefined);
  const currentReview=reviewSource===activeUpload?review:null;
  const reviewPayload=()=>({csv_text:DEMO_MODE?null:activeUpload?.text??null,name:DEMO_MODE?"Original synthetic demo":activeUpload?.name??"Original synthetic demo"});
  useEffect(()=>{
    let live=true;
    setReview(null);setReviewSource(undefined);setReviewKey("");setReviewMessage("");setReviewError("");setReviewLoading(true);
    workflowRequest<ReviewState>("list",{csv_text:DEMO_MODE?null:activeUpload?.text??null,name:DEMO_MODE?"Original synthetic demo":activeUpload?.name??"Original synthetic demo"}).then(r=>{if(live){setReview(r);setReviewSource(activeUpload);}}).catch(e=>{if(live)setReviewError(String(e));}).finally(()=>{if(live)setReviewLoading(false);});
    return ()=>{live=false;};
  },[activeUpload,audit]);
  function selectReview(f:ReviewFinding){setReviewKey(f.finding_key);setReviewStatus(f.status);setAssignee(f.assignee);setReviewNote("");setReviewMessage("");}
  async function saveReview(){
    if (DEMO_MODE) return;
    setBusy(true);setReviewError("");setReviewMessage("");
    try{const r=await workflowRequest<ReviewState>("update",{...reviewPayload(),finding_key:reviewKey,status:reviewStatus,assignee,note:reviewNote});setReview(r);setReviewSource(activeUpload);setReviewNote("");setReviewMessage("Review decision saved locally.");}
    catch(e){setReviewError(String(e));}finally{setBusy(false);}
  }
  async function downloadReport(format:"csv"|"xlsx"|"html"){
    setBusy(true);setReviewError("");
    try{const res=await authenticatedFetch(`${API}/api/workflow/export`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...reviewPayload(),format})});if(!res.ok){const r=await res.json().catch(()=>null);throw new Error(typeof r?.detail==="string"?r.detail:`HTTP ${res.status}`);}const url=URL.createObjectURL(await res.blob());const a=document.createElement("a");a.href=url;a.download=`ledgermatch_audit.${format}`;document.body.appendChild(a);a.click();a.remove();window.setTimeout(()=>URL.revokeObjectURL(url),1000);}
    catch(e){setReviewError(String(e));}finally{setBusy(false);}
  }
  const reviewSelected=currentReview?.findings.find(f=>f.finding_key===reviewKey);

  const [evidence,setEvidence]=useState<Evidence|null>(null);
  const [vendorMetrics,setVendorMetrics]=useState<VendorMetric[]>([]);
  const [vendorDetail,setVendorDetail]=useState<VendorDetail|null>(null);
  const [vendorQuery,setVendorQuery]=useState("");
  const [investError,setInvestError]=useState("");
  const [vendorLoading,setVendorLoading]=useState(false);
  useEffect(()=>{
    if(view!=="Vendor intelligence") return;
    let live=true;
    setVendorLoading(true); setVendorMetrics([]); setVendorDetail(null); setInvestError("");
    investigationRequest<{vendors:VendorMetric[]}>("vendors",{csv_text:DEMO_MODE?null:activeUpload?.text??null}).then(r=>{if(live)setVendorMetrics(r.vendors);}).catch(e=>{if(live)setInvestError(String(e));}).finally(()=>{if(live)setVendorLoading(false);});
    return ()=>{live=false;};
  },[view,activeUpload,audit]);
  async function inspectRecord(record_id:string,control_name="invoice"){
    setBusy(true);setEvidence(null);setInvestError("");
    try{setEvidence(await investigationRequest<Evidence>("record",{record_id,control_name,csv_text:DEMO_MODE?null:activeUpload?.text??null}));}
    catch(e){setInvestError(String(e));}finally{setBusy(false);}
  }
  async function inspectVendor(vendor_id:string){
    setBusy(true);setVendorDetail(null);setInvestError("");
    try{setVendorDetail(await investigationRequest<VendorDetail>("vendor",{vendor_id,csv_text:DEMO_MODE?null:activeUpload?.text??null}));}
    catch(e){setInvestError(String(e));}finally{setBusy(false);}
  }
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [uploadMessage, setUploadMessage] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [encoded, setEncoded] = useState("");
  const [mapping, setMapping] = useState<Record<string,string>>({});
  const [unit, setUnit] = useState("");
  const [saveDataset, setSaveDataset] = useState(false);
  const [history, setHistory] = useState<Saved[]>([]);
  const [historyError, setHistoryError] = useState("");
  const loadHistory = useCallback(async () => {
    if (DEMO_MODE) return;
    try {setHistory(await datasetRequest<Saved[]>("/history")); setHistoryError("");}
    catch(e) {setHistoryError(String(e));}
  }, []);
  useEffect(() => {if(view === "Data imports") void loadHistory();}, [view, loadHistory]);
  const sourceLabel = activeUpload ? `Uploaded dataset: ${activeUpload.name}` : "Synthetic financial records";
  const refresh = useCallback(async () => {
    setBusy(true);
    const results = await Promise.allSettled([
      request<Audit>("/api/audit/findings"),
      request<Procurement>("/api/procurement/summary"),
      request<ML>("/api/ml/anomalies?limit=50"),
    ] as const);
    const [a, p, m] = results;
    setAudit(a.status === "fulfilled" ? a.value : null);
    setProcurement(p.status === "fulfilled" ? p.value : null);
    const bpiMissing = p.status === "rejected" && p.reason instanceof APIError && p.reason.status === 503;
    setProcurementUnavailable(bpiMissing);
    setML(m.status === "fulfilled" ? m.value : null);
    setErrors(results.flatMap((r, i) => r.status === "rejected" && !(i === 1 && bpiMissing) ? [`${["Audit", "Procurement", "Machine learning"][i]}: ${String(r.reason)}`] : []));
    setBusy(false);
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(()=>{document.title=`${view} | LedgerMatch AI`;},[view]);

  async function previewFile(sheet?: string) {
    if (DEMO_MODE) return;
    if (!pendingFile) return;
    setBusy(true); setUploadMessage(""); setPreview(null);
    try {
      if (pendingFile.size > 2000000) throw new Error("File exceeds 2 MB.");
      const bytes = new Uint8Array(await pendingFile.arrayBuffer());
      let binary = "";
      for(let i=0;i<bytes.length;i+=8192) binary += String.fromCharCode(...bytes.subarray(i,i+8192));
      const content_base64 = btoa(binary);
      const result = await datasetRequest<Preview>("/preview", "POST", {name:pendingFile.name,content_base64,sheet});
      setEncoded(content_base64); setPreview(result); setMapping(result.mapping);
      const monetary = result.targets.filter(c=>c.endsWith("_paise") && result.mapping[c]);
      setUnit(monetary.length && monetary.every(c=>result.mapping[c].toLowerCase().endsWith("paise")) ? "paise" : "");
    } catch(e) {setUploadMessage(`Preview failed: ${String(e)}`);}
    finally {setBusy(false);}
  }
  function activate(name: string, result: MappedResult) {
    setEvidence(null);setVendorDetail(null);setInvestError("");setActiveUpload({name, text:result.csv_text}); setAudit(result.audit); setML(result.ml); setErrors([]); setSelected(null);
    setUploadMessage(`${result.invoice_count} invoices analyzed; ${result.audit.total_findings} control findings. ${result.ml ? "ML analysis completed." : "ML requires at least 20 invoices."} ${result.saved_id ? "Saved to local history." : "Not saved to history."}`);
  }
  async function useUpload() {
    if (DEMO_MODE) return;
    if (!pendingFile || !preview || !unit) return;
    setBusy(true); setUploadMessage("");
    try {
      const result = await datasetRequest<MappedResult>("/analyze","POST", {name:pendingFile.name,content_base64:encoded,sheet:preview.sheet,mapping,money_unit:unit,save:saveDataset});
      activate(pendingFile.name,result); await loadHistory();
    } catch(e) {setUploadMessage(`Import failed: ${String(e)}`);}
    finally {setBusy(false);}
  }
  async function useSaved(item: Saved) {
    if (DEMO_MODE) return;
    setBusy(true);setUploadMessage("");
    try {const result = await datasetRequest<MappedResult>(`/history/${item.id}`); activate(item.name,result);}
    catch(e) {setUploadMessage(`Load failed: ${String(e)}`);}
    finally {setBusy(false);}
  }
  async function removeSaved(item: Saved) {
    if (DEMO_MODE) return;
    if (!window.confirm(`Delete saved dataset ${item.name}? An already active session copy will remain until you return to the demo.`)) return;
    setBusy(true);
    try {await datasetRequest(`/history/${item.id}`,"DELETE"); await loadHistory();}
    catch(e) {setHistoryError(String(e));}
    finally {setBusy(false);}
  }
  async function refreshActive() {
    setEvidence(null);setVendorDetail(null);setInvestError("");
    if (!activeUpload) { await refresh(); return; }
    setBusy(true);
    try {
      const result = await analyzeUpload(activeUpload);
      setAudit(result.audit); setML(result.ml);
      setProcurement(await request<Procurement>("/api/procurement/summary"));
      setErrors([]);
    } catch(e) { setErrors([String(e)]); }
    finally {setBusy(false);}
  }
  async function runAudit() {
    if (DEMO_MODE) return;
    setEvidence(null);setVendorDetail(null);setInvestError("");
    if (activeUpload) { await refreshActive(); return; }
    setRunning(true);
    try {
      await request("/api/audit/run", "POST");
      await refresh();
    } catch (e) {
      setErrors(old => [...old, `Audit execution: ${String(e)}`]);
    } finally { setRunning(false); }
  }
  const controls = useMemo(() => Object.entries((audit?.findings ?? []).reduce<Record<string, number>>((acc, f) => {
    acc[f.control_name] = (acc[f.control_name] || 0) + 1; return acc;
  }, {})).sort((a, b) => b[1] - a[1]), [audit]);
  const filtered = (audit?.findings ?? []).filter(f => (severity === "All" || f.severity === severity) && `${f.record_id} ${f.control_name} ${f.description}`.toLowerCase().includes(query.toLowerCase()));
  const high = audit?.findings.filter(f => f.severity === "High").length;
  const metrics = [
    ["Control exceptions", number(audit?.total_findings), sourceLabel],
    ["High-severity findings", number(high), "Rule-based controls"],
    ["ML review candidates", number(ml?.total_flagged), sourceLabel],
    ["Procurement cases", number(procurement?.counts.total_cases), procurementUnavailable ? "BPI event log unavailable" : "Real BPI 2019 event log"],
  ];
  function bars(items: [string, number][], interactive=false) {
    const max = Math.max(1, ...items.map(i => i[1]));
    return items.length ? items.map(([name, value]) => {
      const content = <><div className={styles.barLabel}><span>{label(name)}</span><strong>{number(value)}</strong></div><div className={styles.track}><div style={{ width: `${100 * value / max}%` }} /></div></>;
      return interactive ? <button type="button" key={name} className={`${styles.barRow} ${styles.barButton}`} title={`Inspect ${number(value)} ${label(name)} findings`} onClick={()=>{setQuery(name);setSeverity("All");setEvidence(null);setView("Reconciliation");}}>{content}</button> : <div className={styles.barRow} key={name}>{content}</div>;
    }) : <p className={styles.muted}>No data available.</p>;
  }
  return <div className={styles.shell} data-theme={theme}>
    <aside className={styles.sidebar}>
      <div className={styles.brand}><BrandMark/><div>LedgerMatch <b>AI</b><small>FINANCIAL ASSURANCE</small></div></div>
      <div className={styles.navLabel}>WORKSPACE</div>
      <nav aria-label="Workspace">{views.map((v, i) => <button key={v} onClick={() => setView(v)} aria-current={view === v ? "page" : undefined} className={view === v ? styles.active : ""}><span className={styles.navIcon}><Icon name={navigationIcons[i]}/></span>{v}</button>)}</nav>
      <div className={styles.sideFoot}><span className={styles.localLabel}><span className={styles.dot}/> {DEMO_MODE ? "PORTFOLIO DEMO" : "LOCAL WORKSPACE"}</span><small>Portfolio prototype · Independent review required</small><button type="button" className={styles.themeButton} aria-pressed={theme==="dark"} onClick={toggleTheme}><Icon name={theme==="light"?"moon":"sun"}/>{theme==="light"?"Dark mode":"Light mode"}</button></div>
    </aside>
    <main className={styles.main}>
      {DEMO_MODE && <div className={styles.demoNotice} role="note"><b>{DEMO_NOTICE}</b><span>Explore findings and reports with a restricted auditor account.</span></div>}
      <header className={styles.top}><div><div className={styles.eyebrow}>WORKSPACE <span>/</span> {view.toUpperCase()}</div><h1>{view === "Overview" ? "Risk intelligence overview" : view}</h1><p>Financial controls and procurement process monitoring</p></div><div className={styles.actions}><span className={styles.accountChip}><b>{account.username}</b><small>{account.role === "admin" ? "Administrator" : "Auditor"}</small></span><button onClick={()=>void signOut()} disabled={loggingOut}>{loggingOut?"Signing out…":"Sign out"}</button><button onClick={() => void refreshActive()} disabled={busy || running}><Icon name="refresh"/>{busy ? "Refreshing…" : "Refresh data"}</button><button className={styles.primary} onClick={() => void runAudit()} disabled={DEMO_MODE || busy || running} title={DEMO_MODE ? "Audit findings are initialized at startup; reruns are disabled in this demo." : undefined}><Icon name="check"/>{running ? "Running…" : "Run financial audit"}</button></div></header>
      {logoutError && <div role="alert" className={styles.error}>{logoutError}</div>}
      <article className={styles.sourceBand}><span className={styles.sourceIcon}><Icon name="database"/></span><div className={styles.sourceText}><span className={styles.eyebrow}>ACTIVE FINANCIAL DATASET</span><strong>{sourceLabel}</strong><small>{DEMO_MODE ? "Read-only synthetic records. Uploads and review changes are disabled." : "BPI process intelligence uses a separate real event log."}</small></div><div className={styles.actions}>{activeUpload && <button disabled={busy || running} onClick={() => {setEvidence(null);setVendorDetail(null);setInvestError("");setActiveUpload(null);setUploadMessage("");setPendingFile(null);void refresh();}}>Return to original demo</button>}<button onClick={()=>setView("Data imports")}><Icon name="upload"/>{DEMO_MODE ? "Demo data" : "Manage data"}</button></div></article>
      {view === "Data imports" && (DEMO_MODE ? <article className={styles.panel}><h2>Synthetic demo dataset</h2><p>This portfolio demonstration uses built-in synthetic financial records only. Uploads, saved datasets and dataset deletion are disabled.</p><button disabled>Financial imports unavailable in demo</button><p className={styles.muted}>Use the local application with authorized data to explore imports and saved datasets.</p></article> : <>
      <article className={styles.panel}><h2>Import financial records</h2><p className={styles.muted}>CSV or XLSX, one invoice and order line per row, up to two payments. Maximum 5,000 rows / 2 MB. Excel formulas must be replaced with values; dates must be ISO or Excel date cells. Financial and BPI data remain separate.</p>
      <p><button onClick={()=>void downloadTemplate()}>Download blank CSV template</button></p>
      <div className={styles.filters}><input aria-label="Financial file" type="file" accept=".csv,.xlsx" disabled={busy || running} onChange={e=>{setPendingFile(e.target.files?.[0] ?? null);setPreview(null);setUploadMessage("");}}/><button className={styles.primary} disabled={!pendingFile || busy || running} onClick={()=>void previewFile()}>Preview and map columns</button></div>
      {preview && <><h2>Review column mapping</h2><p>{number(preview.row_count)} data rows · {preview.headers.length} source columns. Suggested mappings are based on header names only; verify every field.</p>
      {preview.sheets.length>0 && <label>Worksheet <select value={preview.sheet ?? ""} disabled={busy || running} onChange={e=>void previewFile(e.target.value)}>{preview.sheets.map(s=><option key={s}>{s}</option>)}</select></label>}
      <div className={styles.tableWrap}><table><thead><tr>{preview.headers.map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>{preview.sample.map((r,i)=><tr key={i}>{r.map((v,j)=><td key={j}>{v}</td>)}</tr>)}</tbody></table></div>
      <div className={styles.tableWrap}><table><thead><tr><th>LedgerMatch field</th><th>Source column</th></tr></thead><tbody>{preview.targets.map(c=><tr key={c}><td>{label(c)} {preview.optional.includes(c)?"(optional)":"*"}</td><td><select aria-label={`Map ${c}`} disabled={busy || running} value={mapping[c] ?? ""} onChange={e=>setMapping(old=>({...old,[c]:e.target.value}))}><option value="">Not mapped</option>{preview.headers.map(h=><option key={h}>{h}</option>)}</select></td></tr>)}</tbody></table></div>
      <p><label>Unit of all monetary source columns: <select value={unit} disabled={busy || running} onChange={e=>setUnit(e.target.value)}><option value="">Choose unit</option><option value="paise">Integer paise</option><option value="rupees">INR rupees (up to two decimals)</option></select></label></p>
      <p><label><input type="checkbox" checked={saveDataset} disabled={busy || running} onChange={e=>setSaveDataset(e.target.checked)}/> Save normalized records to local import history (unencrypted; only use authorized data)</label></p>
      <button className={styles.primary} disabled={busy || running || !unit || preview.targets.some(c=>!preview.optional.includes(c)&&!mapping[c])} onClick={()=>void useUpload()}>{busy?"Analyzing…":"Analyze and use dataset"}</button></>}
      {uploadMessage && <p role="status">{uploadMessage}</p>}{activeUpload && <button disabled={busy || running} onClick={()=>setView("Overview")}>View imported results</button>}</article>
      <article className={styles.panel}><h2>Saved datasets</h2><p className={styles.muted}>Opt-in local storage. Reopen a saved dataset to rerun its audit. The active session returns to the original demo on page reload.</p><button disabled={busy || running} onClick={()=>void loadHistory()}>Refresh history</button>{historyError && <p role="alert">{historyError}</p>}
      <div className={styles.tableWrap}><table><thead><tr><th>Dataset</th><th>Invoices</th><th>Saved</th><th>Actions</th></tr></thead><tbody>{history.map(h=><tr key={h.id}><td>{h.name}</td><td>{number(h.invoice_count)}</td><td>{new Date(h.created_at).toLocaleString()}</td><td><button disabled={busy || running} onClick={()=>void useSaved(h)}>Open</button> {account.role === "admin" && <button disabled={busy || running} onClick={()=>void removeSaved(h)}>Delete</button>}</td></tr>)}</tbody></table></div>{!history.length && <p>No saved datasets.</p>}</article></>)}
      {errors.length > 0 && <div role="alert" className={styles.error}><b>Some data could not be loaded.</b> {CLOUD_MODE ? "Please retry or contact the demo operator if the service remains unavailable." : "Check that FastAPI is running and the API routes are available."}{errors.map((e, i) => <div key={i}>{e}</div>)}</div>}
      {procurementUnavailable && (view === "Overview" || view === "Process intelligence") && <article className={styles.panel} role="status"><h2>Procurement data unavailable</h2><p>The BPI 2019 event log has not been imported into this instance. Procurement metrics and charts are unavailable. Financial controls and machine learning use the separate synthetic dataset.</p></article>}
      {busy && <p role="status" className={styles.muted}>Loading financial analysis…</p>}
      {investError && <div role="alert" className={styles.error}>{investError}</div>}
      {evidence && ["Reconciliation","AI risk monitor","Vendor intelligence"].includes(view) && <article className={styles.panel}>
        <div className={styles.actions}><h2>Invoice investigation · {evidence.invoice.invoice_id}</h2><button onClick={()=>setEvidence(null)}>Close</button></div>
        <p>{evidence.invoice.vendor_name} ({evidence.invoice.vendor_id}) · Invoice {evidence.invoice.invoice_number} · {evidence.invoice.invoice_date}</p>
        <section className={styles.metrics}>{[["Invoice total",evidence.invoice_paise],["Paid",evidence.paid_paise],["Potential overpayment",evidence.potential_overpayment_paise],["Outstanding",evidence.outstanding_paise]].map(([n,v])=><article className={styles.panel} key={String(n)}><small>{n}</small><strong className={styles.metric}>{money(Number(v))}</strong></article>)}</section>
        <h2>Order and receipt reconciliation</h2><div className={styles.tableWrap}><table><thead><tr><th>Order / product</th><th>Order date</th><th>Approved</th><th>Ordered</th><th>Received by invoice date</th><th>Billed</th><th>PO unit price</th><th>Invoice unit price</th><th>Tax</th></tr></thead><tbody>{evidence.lines.map(l=><tr key={l.invoice_item_id}><td>{l.po_id}<br/>{l.product_name}</td><td>{l.order_date}</td><td>{l.approval_date??"—"}</td><td>{l.ordered_quantity}</td><td>{l.received_by_invoice_date}</td><td>{l.billed_quantity}</td><td>{money(l.po_unit_price_paise)}</td><td>{money(l.unit_price_paise)}</td><td>{money(l.tax_paise??0)}</td></tr>)}</tbody></table></div>
        <h2>Goods receipts</h2><div className={styles.tableWrap}><table><thead><tr><th>Receipt</th><th>Date</th><th>Quantity</th></tr></thead><tbody>{evidence.receipts.map(r=><tr key={r.receipt_id}><td>{r.receipt_id}</td><td>{r.receipt_date}</td><td>{r.received_quantity}</td></tr>)}</tbody></table></div>
        <h2>Payment history</h2><div className={styles.tableWrap}><table><thead><tr><th>Payment</th><th>Date</th><th>Reference</th><th>Amount</th></tr></thead><tbody>{evidence.payments.map(r=><tr key={r.payment_id}><td>{r.payment_id}</td><td>{r.payment_date}</td><td>{r.transaction_reference??"Not supplied"}</td><td>{money(r.amount_paise)}</td></tr>)}</tbody></table></div>{!evidence.payments.length&&<p>No payments recorded.</p>}
        <h2>Current related control findings</h2>{evidence.findings.map(f=><p key={`${f.control_name}:${f.record_id}`}><b>{label(f.control_name)} · {f.severity}</b> — {f.description}</p>)}{!evidence.findings.length&&<p>No current rule-based findings for this invoice.</p>}<p className={styles.muted}>Review source documents before confirming any loss. Uploaded PO and payment identifiers are generated by the importer.</p>
      </article>}
      {view === "Vendor intelligence" && <><article className={styles.panel}><h2>Vendor review priorities</h2><p className={styles.muted}>{sourceLabel}. Sorted by high findings, total findings, then potential overpayments. These are not fraud ratings.</p><div className={styles.filters}><input aria-label="Search vendors" placeholder="Search vendor ID or name" value={vendorQuery} onChange={e=>setVendorQuery(e.target.value)}/></div>{vendorLoading&&<p role="status">Loading vendor metrics…</p>}<div className={styles.tableWrap}><table><thead><tr><th>Vendor</th><th>Invoices</th><th>Flagged invoices</th><th>Flagged rate</th><th>Findings</th><th>High</th><th>Potential overpayment</th><th>Action</th></tr></thead><tbody>{vendorMetrics.filter(v=>`${v.vendor_id} ${v.vendor_name}`.toLowerCase().includes(vendorQuery.toLowerCase())).map(v=><tr key={v.vendor_id}><td>{v.vendor_id}<br/>{v.vendor_name}</td><td>{v.invoice_count}</td><td>{v.flagged_invoices}</td><td>{v.flagged_rate===null?"—":`${(v.flagged_rate*100).toFixed(1)}%`}</td><td>{v.findings}</td><td>{v.high_findings}</td><td>{money(v.potential_overpayment_paise)}</td><td><button disabled={busy||running||vendorLoading} onClick={()=>void inspectVendor(v.vendor_id)}>View invoices</button></td></tr>)}</tbody></table></div><small>Potential overpayments are summed once per invoice; other overlapping exposures are not added.</small></article>
      {vendorDetail&&<article className={styles.panel}><h2>{vendorDetail.vendor.vendor_name} · Invoice register</h2><button onClick={()=>setVendorDetail(null)}>Close register</button><div className={styles.tableWrap}><table><thead><tr><th>Invoice</th><th>Date</th><th>Amount</th><th>Paid</th><th>Findings</th><th>Action</th></tr></thead><tbody>{vendorDetail.invoices.map(i=><tr key={i.invoice_id}><td>{i.invoice_id}<br/>{i.invoice_number}</td><td>{i.invoice_date}</td><td>{money(i.invoice_paise)}</td><td>{money(i.paid_paise)}</td><td>{i.findings}</td><td><button disabled={busy||running} onClick={()=>void inspectRecord(i.invoice_id)}>Investigate</button></td></tr>)}</tbody></table></div></article>}</>}
      {view === "Overview" && <><section className={styles.metrics}>{metrics.map(([name,value,source],i) => <article className={`${styles.panel} ${styles.kpi}`} key={name}><div className={styles.kpiHead}><span>{name}</span><span className={`${styles.kpiIcon} ${i===1?styles.riskIcon:""}`}><Icon name={(["reconcile","alert","ai","process"] as IconName[])[i]}/></span></div><strong className={styles.metric}>{value}</strong><small>{source}</small></article>)}</section><section className={styles.two}><article className={styles.panel}><h2>Control exception distribution</h2><p className={styles.muted}>{sourceLabel}</p><p className={styles.chartHint}>Select a bar to inspect matching findings.</p>{bars(controls,true)}</article><article className={styles.panel}><h2>Most frequent procurement activities</h2><p className={styles.muted}>{procurementUnavailable ? "BPI event log unavailable" : "Real BPI 2019 imported subset"}</p>{bars((procurement?.activities ?? []).slice(0, 6).map(a => [a.activity,a.event_count]))}</article></section><article className={styles.panel}><h2>Priority ML investigations</h2><p className={styles.muted}>Scores indicate unusualness, not fraud probability.</p><div className={styles.tableWrap}><table><thead><tr><th>Invoice</th><th>Vendor</th><th>Invoice amount</th><th>Amount paid</th><th>Score</th></tr></thead><tbody>{(ml?.findings ?? []).slice(0,5).map(f => <tr key={f.invoice_id}><td>{f.invoice_id}</td><td>{f.vendor_id}</td><td>{money(f.invoice_amount_paise)}</td><td>{money(f.paid_amount_paise)}</td><td>{f.anomaly_score.toFixed(4)}</td></tr>)}</tbody></table></div><button onClick={() => setView("AI risk monitor")}>View all returned anomalies</button></article></>}
      {view === "Reconciliation" && <article className={styles.panel}><h2>Financial exceptions register</h2><p className={styles.muted}>{sourceLabel}. Exposure values can overlap across controls and are not confirmed losses.</p><div className={styles.filters}><input aria-label="Search findings" placeholder="Search records or controls" value={query} onChange={e => setQuery(e.target.value)}/><select aria-label="Severity" value={severity} onChange={e => setSeverity(e.target.value)}>{["All","High","Medium","Low"].map(s => <option key={s}>{s}</option>)}</select></div><p className={styles.muted}>{number(filtered.length)} matching findings {query && <button onClick={()=>setQuery("")}>Clear search</button>}</p><div className={styles.tableWrap}><table><thead><tr><th>Record</th><th>Control</th><th>Severity</th><th>Exposure</th><th>Status</th><th>Evidence</th><th>Action</th></tr></thead><tbody>{filtered.map(f => <tr key={f.exception_id}><td>{f.record_id}</td><td>{label(f.control_name)}</td><td><span className={f.severity === "High" ? styles.high : styles.tag}>{f.severity}</span></td><td>{money(f.exposure_paise)}</td><td>{reviewLoading?"Loading…":currentReview?.findings.find(r=>r.control_name===f.control_name&&r.record_id===f.record_id&&r.description===f.description&&r.exposure_paise===f.exposure_paise)?.status??f.status}</td><td>{f.description}</td><td><button disabled={busy||running} onClick={()=>void inspectRecord(f.record_id,f.control_name)}>Investigate</button></td></tr>)}</tbody></table></div></article>}
      {view === "Process intelligence" && <><section className={styles.metrics}>{[["Purchase documents",procurement?.counts.distinct_purchase_documents],["Events",procurement?.counts.total_events],["Vendors",procurement?.counts.distinct_vendors],["Cases with reversals",procurement?.cases_with_cancellation_or_reversal]].map(([n,v]) => <article key={String(n)} className={styles.panel}><span className={styles.muted}>{n}</span><strong className={styles.metric}>{number(v as number | undefined)}</strong><small>{procurementUnavailable ? "BPI event log unavailable" : "Real BPI 2019 subset"}</small></article>)}</section><section className={styles.two}><article className={styles.panel}><h2>Activity distribution</h2>{bars((procurement?.activities ?? []).slice(0,10).map(a => [a.activity,a.event_count]))}</article><article className={styles.panel}><h2>Purchase categories</h2>{bars((procurement?.purchase_categories ?? []).map(a => [a.category,a.case_count]))}<p>Average observed clearing interval: <b>{procurement?.invoice_clearing_duration.average_days ?? "—"} days</b></p><small>Case-level proxy, not confirmed payment duration. Reversals are review signals, not confirmed errors.</small></article></section></>}
      {view === "AI risk monitor" && <article className={styles.panel}><h2>Isolation Forest review queue</h2>{activeUpload && !ml && <p>At least 20 invoices are required for ML analysis.</p>}<p className={styles.muted}>{number(ml?.invoices_analyzed)} invoices analysed · {number(ml?.total_flagged)} flagged · pure-Python model · {sourceLabel}</p><div className={styles.tableWrap}><table><thead><tr><th>Invoice</th><th>Vendor</th><th>Invoice value</th><th>Paid</th><th>Score</th><th>Signals</th></tr></thead><tbody>{(ml?.findings ?? []).map(f => <tr key={f.invoice_id}><td>{f.invoice_id}</td><td>{f.vendor_id}</td><td>{money(f.invoice_amount_paise)}</td><td>{money(f.paid_amount_paise)}</td><td>{f.anomaly_score.toFixed(4)}</td><td><button onClick={() => setSelected(selected === f.invoice_id ? null : f.invoice_id)} aria-expanded={selected === f.invoice_id}>{selected === f.invoice_id ? "Hide" : "Inspect"}</button> <button disabled={busy||running} onClick={()=>void inspectRecord(f.invoice_id)}>Transaction</button>{selected === f.invoice_id && <div className={styles.signals}>{f.signals.map(s => <p key={s.feature}>{s.label}: <b>{s.observed}</b> (median {s.reference_median})</p>)}</div>}</td></tr>)}</tbody></table></div><p className={styles.muted}>Anomaly scores are not fraud probabilities; signals are descriptive comparisons, not causal explanations.</p></article>}
      {view === "Audit workflow" && <>
        <article className={styles.panel}><h2>Exception management</h2><p className={styles.muted}>{DEMO_MODE ? "Read-only review of synthetic findings. Status changes, assignee changes and review notes are disabled; synthetic reports remain available." : "Review decisions are saved locally, scoped to the active dataset and current finding evidence. Saving a decision does not correct the underlying financial records. Notes are retained separately from dataset history, even for unsaved imports. Do not enter confidential information."}</p>
        {reviewError && <p className={styles.error} role="alert">{reviewError}</p>}{reviewMessage&&<p role="status">{reviewMessage}</p>}{reviewLoading&&<p role="status">Loading review register…</p>}
        {currentReview && <><section className={styles.metrics}>{reviewStatuses.map(s=><article className={styles.panel} key={s}><small>{s}</small><strong className={styles.metric}>{number(currentReview.by_status[s])}</strong></article>)}</section>
        <div className={styles.filters}><select aria-label="Review status filter" value={reviewFilter} onChange={e=>setReviewFilter(e.target.value)}>{["All",...reviewStatuses].map(s=><option key={s}>{s}</option>)}</select></div>
        <div className={styles.tableWrap}><table><thead><tr><th>Record</th><th>Control</th><th>Severity</th><th>Exposure</th><th>Status</th><th>Assignee</th><th>Action</th></tr></thead><tbody>{currentReview.findings.filter(f=>reviewFilter==="All"||reviewFilter===f.status).map(f=><tr key={f.finding_key}><td>{f.record_id}</td><td>{label(f.control_name)}</td><td>{f.severity}</td><td>{money(f.exposure_paise)}</td><td>{f.status}</td><td>{f.assignee||"—"}</td><td><button disabled={busy||running} onClick={()=>selectReview(f)}>Review</button></td></tr>)}</tbody></table></div>{!currentReview.findings.length&&<p>No current control findings.</p>}</>}
        </article>
        {reviewSelected&&<article className={styles.panel}><h2>Review {reviewSelected.record_id} · {label(reviewSelected.control_name)}</h2><p>{reviewSelected.description}</p><div className={styles.filters}><label>Status <select value={reviewStatus} disabled={DEMO_MODE||busy||running} onChange={e=>setReviewStatus(e.target.value)}>{reviewStatuses.map(s=><option key={s}>{s}</option>)}</select></label><label>Assignee <input value={assignee} maxLength={120} disabled={DEMO_MODE||busy||running} onChange={e=>setAssignee(e.target.value)} placeholder="Reviewer name"/></label></div><p><label>Review note (required for resolution or dismissal)<br/><textarea style={{width:"100%",border:"1px solid #cbd9dd",borderRadius:7,padding:10}} rows={4} maxLength={1500} value={reviewNote} disabled={DEMO_MODE||busy||running} onChange={e=>setReviewNote(e.target.value)}/></label></p><button className={styles.primary} disabled={DEMO_MODE||busy||running||(["Resolved","Dismissed"].includes(reviewStatus)&&!reviewNote.trim())} onClick={()=>void saveReview()}>Save review decision</button> <button onClick={()=>setReviewKey("")}>Close</button><h2>Review history</h2>{reviewSelected.history.length?reviewSelected.history.map((e,i)=><p key={i}><b>{e.status}</b> · {e.assignee||"Unassigned"} · {e.updated_at?new Date(e.updated_at).toLocaleString():"—"}<br/>{e.note||"No note"}</p>):<p>No saved review decisions.</p>}</article>}
        <article className={styles.panel}><h2>Audit reports</h2><p className={styles.muted}>Exports current rule-based findings for {sourceLabel}, including review statuses. ML candidates and BPI process events are excluded. Exposure amounts may overlap and are not confirmed losses.</p><div className={styles.actions}><button disabled={busy||running||reviewLoading||!currentReview} onClick={()=>void downloadReport("xlsx")}>Download Excel report</button><button disabled={busy||running||reviewLoading||!currentReview} onClick={()=>void downloadReport("csv")}>Download CSV register</button><button disabled={busy||running||reviewLoading||!currentReview} onClick={()=>void downloadReport("html")}>Download printable report</button></div><p className={styles.muted}>For PDF, open the downloaded HTML report in your browser, press Ctrl+P and select Save as PDF.</p></article>
      </>}
      <footer className={styles.footer}>LedgerMatch AI · {DEMO_MODE ? "Synthetic portfolio demonstration" : "Local prototype"} · Independent review required</footer>
    </main>
  </div>;
}


export default function Home() {
  const [account,setAccount]=useState<Account|null>(null);
  const [checking,setChecking]=useState(true);
  const [username,setUsername]=useState("");
  const [password,setPassword]=useState("");
  const [message,setMessage]=useState("");
  const [pending,setPending]=useState(false);
  useEffect(()=>{
    let live=true;
    const expire=()=>{setAccount(null);setPassword("");setMessage("Session expired. Please sign in again.");};
    window.addEventListener("ledgermatch:expired",expire);
    fetch(`${API}/api/auth/me`,{credentials:"include",cache:"no-store"}).then(async res=>{
      if(!live)return;
      if(res.ok){const user=await res.json();if(live)setAccount(user as Account);}
      else if(res.status!==401)setMessage(`Could not verify session (HTTP ${res.status}).`);
    }).catch(()=>{if(live)setMessage(CLOUD_MODE ? "Cannot reach the demo service. Please retry shortly." : "Cannot reach FastAPI. Start the backend and use localhost:3000.");}).finally(()=>{if(live)setChecking(false);});
    return ()=>{live=false;window.removeEventListener("ledgermatch:expired",expire);};
  },[]);
  useEffect(()=>{if(!account)document.title="Sign in | LedgerMatch AI";},[account]);
  async function signIn(e:FormEvent<HTMLFormElement>){
    e.preventDefault();setPending(true);setMessage("");
    try{
      const res=await fetch(`${API}/api/auth/login`,{method:"POST",credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json"},body:JSON.stringify({username,password})});
      const result=await res.json().catch(()=>null);
      if(!res.ok)throw new Error(typeof result?.detail==="string"?result.detail:`Sign-in failed (HTTP ${res.status}).`);
      // Confirm the browser accepted the cookie before mounting any financial views.
      const session=await fetch(`${API}/api/auth/me`,{credentials:"include",cache:"no-store"});
      if(!session.ok)throw new Error(CLOUD_MODE ? "Session cookie unavailable. Use the HTTPS demo URL and allow first-party cookies." : "Session cookie unavailable. Open http://localhost:3000 and check the backend configuration.");
      setAccount(await session.json() as Account);setUsername("");
    }catch(e){setMessage(e instanceof Error?e.message:"Sign-in failed.");}finally{setPassword("");setPending(false);}
  }
  async function logout(){
    const res=await fetch(`${API}/api/auth/logout`,{method:"POST",credentials:"include",cache:"no-store"});
    if(!res.ok)throw new Error(`Sign-out failed (HTTP ${res.status}). Please retry.`);
    setAccount(null);setPassword("");setMessage("");
  }
  if(account)return <Dashboard key={account.username} account={account} onLogout={logout}/>;
  return <main className={`${styles.loginShell} ${DEMO_MODE ? styles.demoLoginShell : ""}`}>
    {DEMO_MODE && <div className={`${styles.demoNotice} ${styles.loginDemoNotice}`} role="note"><b>{DEMO_NOTICE}</b><span>Read-only financial assurance demonstration.</span></div>}
    <section className={styles.loginStory}><div className={styles.loginBrand}><BrandMark/> <span>LedgerMatch <b>AI</b></span></div><div className={styles.loginStoryBody}><span className={styles.loginEyebrow}>{DEMO_MODE ? "FINANCIAL ASSURANCE / PORTFOLIO DEMO" : "FINANCIAL ASSURANCE / LOCAL WORKSPACE"}</span><h1>Clarity in every transaction.</h1><p>Financial reconciliation, procurement intelligence and risk review in one workspace.</p><div className={styles.loginFeatures}><span><Icon name="check"/> Explainable financial controls</span><span><Icon name="process"/> {DEMO_MODE ? "Procurement analytics when imported" : "Real procurement event analytics"}</span><span><Icon name="ai"/> Machine learning review signals</span></div></div><small>Portfolio prototype · Independent review required</small></section>
    <section className={styles.loginFormArea}><div className={styles.loginCard}><span className={styles.loginEyebrow}>AUTHORIZED ACCESS</span><h2>Welcome back</h2><p>Sign in to your financial assurance workspace.</p>{checking?<p role="status">Checking session…</p>:<form onSubmit={signIn}><label htmlFor="lm-user">Username</label><input id="lm-user" value={username} onChange={e=>setUsername(e.target.value)} autoComplete="username" required maxLength={64} disabled={pending}/><label htmlFor="lm-password">Password</label><input id="lm-password" type="password" value={password} onChange={e=>setPassword(e.target.value)} autoComplete="current-password" required maxLength={128} disabled={pending}/>{message&&<div className={styles.loginError} role="alert">{message}</div>}<button type="submit" disabled={pending}>{pending?"Signing in…":"Sign in"} <Icon name="arrow"/></button></form>}<small>{DEMO_MODE ? "Ask the demo operator for the restricted auditor credentials. Only built-in synthetic financial data is available." : "Local accounts are provisioned by the machine operator. Do not enter real company financial data in a public demo."}</small></div></section>
  </main>;
}
