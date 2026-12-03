import { useEffect, useMemo, useRef, useState } from "react";
import { useApprovalResource } from "../../hooks/useApprovalResource.js";
import { Download, RefreshCw, ShieldCheck } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { crmAuditLogsMode, getAuditLogs } from "../../services/crmService";
import { requestAuditIntegrity } from "../../services/auditIntegrity.js";
import { getStaffSecurityAlerts } from "../../services/staffSecurityAlerts.js";
import "./AuditSecurityAlerts.css";
import "./AuditLogs.css";
import { auditCsv, AUDIT_EXPORT_LIMIT, requestAuditExport } from "../../services/auditExport.js";
import { EmptyState, PageHeader, SectionCard, StatusBadge } from "../../components/crm/CrmUI";

function exportCsv(rows) {
  const csv = auditCsv(rows);
  const blob = new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url; link.download = "crm-audit-logs.csv"; document.body.appendChild(link); link.click(); link.remove(); URL.revokeObjectURL(url);
}

function AuditLogs() {
  const { user, authenticatedRequest } = useAuth();
  // Unmount pending exports when the authenticated actor changes.
  return <AuditLogsWorkspace key={`${user?.id ?? user?.email ?? ''}:${user?.role ?? ''}:${user?.organizationId ?? ''}`} user={user} authenticatedRequest={authenticatedRequest}/>;
}

function AuditLogsWorkspace({ user, authenticatedRequest }) {
  const isApiMode = crmAuditLogsMode === "api";
  const [search, setSearch] = useState("");
  const [action, setAction] = useState("All");
  const [entityType, setEntityType] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const [applied, setApplied] = useState({ action: "All", entityType: "", startDate: "", endDate: "", search: "" });
  const [exportOpen, setExportOpen] = useState(false);
  const [otp, setOtp] = useState("");
  const [exportBusy, setExportBusy] = useState(false);
  const [exportError, setExportError] = useState("");
  const [exportNotice, setExportNotice] = useState("");
  const [integrity, setIntegrity] = useState(null);
  const [integrityError, setIntegrityError] = useState("");
  const [integrityBusy, setIntegrityBusy] = useState(false);
  const integrityInFlight = useRef(false);
  const mounted = useRef(false);
  const inFlight = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const invalidRange = Boolean(startDate && endDate && startDate > endDate);

  const requestKey = useMemo(() => ({
    enabled: isApiMode,
    args: [applied, authenticatedRequest],
    scope: [user, reloadKey],
  }), [isApiMode, applied, authenticatedRequest, user, reloadKey]);
  const { data, error: requestError } = useApprovalResource(getAuditLogs, requestKey, undefined, "Could not load audit logs.");
  const loading = requestKey.enabled && data === null && !requestError;
  const error = isApiMode && invalidRange ? "Start date must be on or before end date." : requestError;

  const [alertRefresh, setAlertRefresh] = useState(0);
  const alertKey = useMemo(() => ({enabled:isApiMode, args:[authenticatedRequest], scope:[user, reloadKey, alertRefresh]}), [isApiMode, authenticatedRequest, user, reloadKey, alertRefresh]);
  const {data: alerts, error: alertsError} = useApprovalResource(getStaffSecurityAlerts, alertKey, undefined, "Could not load security alerts.");

  const actionOptions = ["CREATE", "UPDATE", "DELETE", "LOGIN", "LOGOUT", "READ", "EXPORT"];
  const visibleRows = data ?? [];
  const filterPending = action !== applied.action || entityType !== applied.entityType || startDate !== applied.startDate || endDate !== applied.endDate || search !== applied.search;
  const exportAllowed = isApiMode && !loading && !requestError && !filterPending && !invalidRange && visibleRows.length > 0 && visibleRows.length <= AUDIT_EXPORT_LIMIT;

  async function handleIntegrityCheck() {
    if (!isApiMode || integrityInFlight.current) return;
    integrityInFlight.current = true;
    setIntegrityBusy(true);
    setIntegrity(null);
    setIntegrityError("");
    try {
      const result = await requestAuditIntegrity(authenticatedRequest);
      if (mounted.current) {
        setIntegrity(result);
        if (result.status === "FAILED") setAlertRefresh(value => value + 1);
      }
    } catch (failure) {
      if (mounted.current) setIntegrityError(failure.message || "Could not verify audit integrity.");
    } finally {
      integrityInFlight.current = false;
      if (mounted.current) setIntegrityBusy(false);
    }
  }

  async function handleExport(event) {
    event.preventDefault();
    if (!exportAllowed || inFlight.current || !/^[0-9]{6}$/.test(otp)) return;
    inFlight.current = true;
    setExportBusy(true);
    setExportError("");
    setExportNotice("");
    const code = otp;
    setOtp("");
    try {
      const rows = await requestAuditExport(authenticatedRequest, visibleRows, code);
      if (!mounted.current) return;
      exportCsv(rows);
      setExportOpen(false);
      setExportNotice(`Export authorized for ${rows.length} record(s).`);
    } catch (failure) {
      if (mounted.current) setExportError(failure.message || "Could not export audit logs.");
    } finally {
      inFlight.current = false;
      if (mounted.current) setExportBusy(false);
    }
  }

  return (
    <div className="crm-page audit-workspace">
      <PageHeader title="Audit Logs" description="Organization administrator only · Read-only history of your organization." action={<button type="button" className="crm-button crm-button-secondary" onClick={() => setReloadKey((key) => key + 1)} disabled={!isApiMode || loading}><RefreshCw size={15}/> Refresh</button>} />
      {!isApiMode ? <div className="crm-error-banner" role="status">Audit Logs API mode is not enabled. Set VITE_CRM_AUDIT_LOGS_MODE=api in frontend/.env.local and restart Vite.</div> : <div className="crm-demo-notice"><ShieldCheck size={15} /> Live read-only Django audit records. Only users authorized by the backend can access this endpoint.</div>}
      {error && <div className="crm-error-banner" role="alert">{error}</div>}
      <div className={`audit-overview${alerts?.results.length ? " audit-overview-expanded" : ""}`}>
      {isApiMode && <SectionCard className="audit-overview-card" title="Security alerts" subtitle="Detected signals · last 24 hours" action={<button type="button" className="crm-button crm-button-secondary crm-button-small" onClick={() => setAlertRefresh(value => value + 1)} disabled={!alerts && !alertsError}><RefreshCw size={15}/> Refresh alerts</button>}>
        {alertsError ? <p role="alert" className="crm-error-banner">{alertsError}</p> : !alerts ? <p role="status" className="crm-footnote">Loading security alerts…</p> : alerts.results.length === 0 ? <p role="status" className="crm-footnote">No qualifying alerts recorded in the last 24 hours. This is not a guarantee of security.</p> : <div className="crm-table-wrap"><table className="crm-table audit-security-alerts"><thead><tr><th>Severity</th><th>Signal</th><th>Actor</th><th>Attempts</th><th>Last detected</th></tr></thead><tbody>{alerts.results.map(row => <tr key={row.id}><td><span className={`audit-alert-severity audit-alert-${row.severity.toLowerCase()}`}>{row.severity}</span></td><td>{row.label}</td><td>{row.actor}</td><td>{row.count}</td><td>{new Date(row.lastSeen).toLocaleString("en-IN")}</td></tr>)}</tbody></table></div>}
        {alerts?.truncated && <p className="crm-footnote">Showing the latest 100 qualifying alert windows.</p>}
        <p className="crm-footnote">Signals require investigation; they do not prove malicious intent. Existing MFA and quota enforcement remains active.</p>
      </SectionCard>}
      {isApiMode && <SectionCard className="audit-overview-card" title="Audit integrity" subtitle="Verify the complete tenant chain as of the check time." action={<button type="button" className="crm-button crm-button-secondary crm-button-small" onClick={handleIntegrityCheck} disabled={integrityBusy}><ShieldCheck size={15}/>{integrityBusy ? "Verifying…" : "Verify integrity"}</button>}>
        {integrityError && <p className="crm-error-banner" role="alert">{integrityError}</p>}
        {!integrity && !integrityBusy && !integrityError && <p className="crm-footnote">Not checked in this session.</p>}
        {integrityBusy && <p role="status" className="crm-footnote">Checking audit records…</p>}
        {integrity && <div role={integrity.status === "FAILED" ? "alert" : "status"}>
          <strong>{({VERIFIED:"Integrity verified", EMPTY:"No audit records at check time", LIMIT:"Full server check required", FAILED:"Integrity verification failed"})[integrity.status]}</strong>
          <p className="crm-footnote">{integrity.checked} of {integrity.count} records verified · {new Date(integrity.checkedAt).toLocaleString("en-IN")}</p>
          {integrity.status === "FAILED" && <p className="crm-error-banner">{integrity.reason.replaceAll("_", " ")} — preserve the evidence and contact platform security. Do not rebuild the chain.</p>}
          {integrity.status === "LIMIT" && <p className="crm-footnote">More than 10,000 records. Request a full command-line verification from the platform operator.</p>}
          {integrity.status === "VERIFIED" && <p className="crm-footnote">Point-in-time verification only. Does not prove authenticity before the initial seal or rule out a complete database rollback.</p>}
        </div>}
      </SectionCard>}
      </div>
      <SectionCard className="audit-records-card" title="Recorded activity" subtitle={`${visibleRows.length} matching audit record(s)`} action={<button className="crm-button crm-button-secondary crm-button-small" type="button" onClick={() => { setExportOpen(true); setOtp(""); setExportError(""); setExportNotice(""); }} disabled={!exportAllowed || exportBusy || exportOpen}><Download size={14}/> Export CSV</button>}>
        <div className="crm-toolbar audit-filter-grid">
          <label className="crm-search-field audit-search"><span>Search audit log</span><input value={search} onChange={(event) => setSearch(event.target.value)} maxLength={160} placeholder="Search user, entity, action or description…" /></label>
          <label className="crm-filter-field"><span>Action</span><select value={action} onChange={(event) => setAction(event.target.value)}><option value="All">All actions</option>{actionOptions.map((value) => <option key={value}>{value}</option>)}</select></label>
          <label className="crm-filter-field"><span>Entity type</span><input value={entityType} onChange={(event) => setEntityType(event.target.value)} maxLength={100} placeholder="Customer, Campaign…" /></label>
          <label className="crm-filter-field"><span>From</span><input type="date" value={startDate} max={endDate || undefined} onChange={(event) => setStartDate(event.target.value)} /></label>
          <label className="crm-filter-field"><span>To</span><input type="date" value={endDate} min={startDate || undefined} onChange={(event) => setEndDate(event.target.value)} /></label>
          <button type="button" className="crm-button crm-button-secondary" disabled={!isApiMode || invalidRange || exportBusy} onClick={() => { setApplied({ action, entityType, startDate, endDate, search }); setExportOpen(false); setOtp(""); setExportError(""); setExportNotice(""); }}>Apply filters</button>
        </div>
        {visibleRows.length > AUDIT_EXPORT_LIMIT && <p className="crm-footnote">Narrow the filters to 500 records or fewer before exporting.</p>}
        {exportNotice && <p className="crm-footnote" role="status">{exportNotice}</p>}
        {exportOpen && <form className="crm-card audit-export-form" onSubmit={handleExport}>
          <h3>Authorize CSV export</h3>
          <p className="crm-footnote">Export {visibleRows.length} displayed records. Fresh MFA and an audit record are required.</p>
          <label className="crm-filter-field"><span>Authenticator code</span><input type="password" inputMode="numeric" autoComplete="off" maxLength={6} value={otp} onChange={event => setOtp(event.target.value.replace(/[^0-9]/g, '').slice(0, 6))} required /></label>
          {exportError && <p className="crm-error-banner" role="alert">{exportError}</p>}
          <div className="crm-toolbar"><button type="button" className="crm-button crm-button-secondary" disabled={exportBusy} onClick={() => { setExportOpen(false); setOtp(""); setExportError(""); }}>Cancel</button><button type="submit" className="crm-button crm-button-primary" disabled={!exportAllowed || exportBusy || !/^[0-9]{6}$/.test(otp)}>{exportBusy ? "Authorizing…" : "Authorize & export"}</button></div>
        </form>}
        {loading ? <div className="crm-loading">Loading audit logs…</div> : !isApiMode ? <EmptyState title="Audit API not enabled" message="Enable API mode to read audit events from Django." /> : visibleRows.length === 0 ? <EmptyState title="No audit records found" message="Change the filters or perform a supported CRM action that creates an audit log." /> : <div className="crm-table-wrap"><table className="crm-table audit-records-table"><thead><tr><th>Time</th><th>User</th><th>Action</th><th>Entity</th><th>Entity ID</th><th>Description</th><th>IP address</th></tr></thead><tbody>{visibleRows.map((item) => <tr key={item.id}><td>{item.createdAt ? new Date(item.createdAt).toLocaleString("en-IN") : "—"}</td><td>{item.userEmail}</td><td><StatusBadge status={item.action}/></td><td>{item.entityType}</td><td>{item.entityId}</td><td>{item.description}</td><td>{item.ipAddress}</td></tr>)}</tbody></table></div>}
      </SectionCard>
      <p className="crm-footnote">Audit logs are read-only in this interface. Read and export access is recorded automatically by Django. Existing records cannot be edited or deleted here.</p>
    </div>
  );
}

export default AuditLogs;
