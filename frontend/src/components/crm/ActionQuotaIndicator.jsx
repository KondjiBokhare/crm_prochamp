import { useEffect, useState } from "react";
import { useAuth } from "../../context/AuthContext";

export default function ActionQuotaIndicator() {
  const { user, isAuthenticated, authenticatedRequest } = useAuth();
  const actor = isAuthenticated && user?.id && user.role !== "CUSTOMER" ? String(user.id) : null;
  const [snapshot, setSnapshot] = useState(null);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    if (!actor) return undefined;
    let active = true;
    let pending = false;
    async function load() {
      if (pending) return;
      pending = true;
      try {
        const data = await authenticatedRequest("/api/auth/action-quota/");
        if (active) setSnapshot({ actor, data });
      } catch {
        if (active) setSnapshot({ actor, error: true });
      } finally {
        pending = false;
      }
    }
    load();
    const timer = window.setInterval(load, 15000);
    window.addEventListener("focus", load);
    return () => {
      active = false;
      window.clearInterval(timer);
      window.removeEventListener("focus", load);
    };
  }, [actor, authenticatedRequest, refreshKey]);

  if (!actor) return null;
  const current = snapshot?.actor === actor ? snapshot : null;
  const data = current?.data;
  const showEmergency = Boolean(user?.recoveryAuthority || user?.temporaryAdminExpiresAt);
  return (
    <div className="crm-action-quota" role="status" aria-live="polite">
      <span>{data ? `Hourly action units: ${data.used}/${data.limit} · ${data.remaining} remaining` : current?.error ? "Action quota unavailable" : "Checking action quota…"}</span>
      {data?.remaining === 0 && <strong>Normal limit reached</strong>}
      {Object.values(user?.approvalAuthorities || {}).includes("APPROVER") && data?.critical && <span>Critical final approvals: {data.critical.used}/{data.critical.limit} · {data.critical.remaining} remaining{data.critical.remaining === 0 ? " · Limit reached" : ""}</span>}
      {showEmergency && data?.emergency && <span>Emergency security actions: {data.emergency.used}/{data.emergency.limit} · {data.emergency.remaining} remaining{data.emergency.remaining === 0 ? " · Limit reached" : ""}</span>}
      <button type="button" className="crm-button crm-button-secondary" onClick={() => setRefreshKey((key) => key + 1)}>Refresh quota</button>
    </div>
  );
}
