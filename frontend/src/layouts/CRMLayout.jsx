import { Outlet } from "react-router-dom";
import Sidebar from "../components/Sidebar";
import CRMNotificationCenter from "../components/crm/CRMNotificationCenter";
import ActionQuotaIndicator from "../components/crm/ActionQuotaIndicator";
import "../styles/crm.css";
import "../styles/crm-workspaces.css";

function CRMLayout() {
  return (
    <div className="crm-layout">
      <Sidebar />
      <main className="crm-content">
        <div className="crm-workspace-toolbar">
          <ActionQuotaIndicator />
          <CRMNotificationCenter />
        </div>
        <Outlet />
      </main>
    </div>
  );
}

export default CRMLayout;
