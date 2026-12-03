
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  RefreshCw,
  Search,
  ShieldCheck,
  UserPlus,
   
} from "lucide-react";

import { useAuth } from "../../context/AuthContext";
import StaffSessionsDialog from "./StaffSessionsDialog";

import {
  listApiStaffUsers,
  inviteApiStaffUser,
  updateApiStaffUser,
  changeApiStaffDepartment,
} from "../../services/crmOperationsApiService";

import { APPROVAL_MODULE_ROLES, APPROVAL_STAGES, eligibleApprovalModule, isCrossDepartment, newCrossDepartmentAssignments, ORDINARY_ROLES } from "../../auth/approvalAuthorities.js";
import { CRM_ROLES, ROLE_LABELS } from "../../auth/roles";
import { approvalCoverage, eligibleLiveApprovalModules, recommendedPages, replaceSuggestedPages, singleModuleDraft } from "../../auth/permissionRecommendations.js";
import "../../styles/permission-recommendations.css";
import { PAGE_PERMISSION_LABELS } from "../../services/staffUserService";

import {
  EmptyState,
  MetricCard,
  Modal,
  PageHeader,
  SectionCard,
  StatusBadge,
} from "../../components/crm/CrmUI";

const RESTRICTED_PERMISSION_KEYS = new Set([
  "userManagement",
  "auditLogs",
]);

const PERMISSION_OPTIONS = Object.entries(
  PAGE_PERMISSION_LABELS
).filter(([key]) => !RESTRICTED_PERMISSION_KEYS.has(key));

const blankForm = () => ({
  name: "",
  email: "",
  role: "SALES",
  permissions: [],
  approvalAuthorities: {},
  actionQuotaLimit: "",
});

function UserManagement() {
  const { user: currentUser, authenticatedRequest } = useAuth();

  const isSuperAdmin = currentUser?.isSuperAdmin === true;

  const isOrganizationAdmin =
    !isSuperAdmin && currentUser?.role === "ADMIN";

  const [users, setUsers] = useState([]);

  const [query, setQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState("All");
  const [statusFilter, setStatusFilter] = useState("All");

  const [sessionStaff, setSessionStaff] = useState(null);
  const [showEditor, setShowEditor] = useState(false);
  const [editing, setEditing] = useState(null);

  const [form, setForm] = useState(blankForm);
  const [actionOtp, setActionOtp] = useState("");
  const [transferMode, setTransferMode] = useState(false);
  const [newDepartment, setNewDepartment] = useState("");
  const [transferReason, setTransferReason] = useState("");
  const [crossConfirmation, setCrossConfirmation] = useState("");
  const crossAssignments = newCrossDepartmentAssignments(form.role, form.approvalAuthorities, editing?.approvalAuthorities);
  const crossKey = JSON.stringify(crossAssignments);
  const crossConfirmed = crossAssignments.length > 0 && crossConfirmation === crossKey;
  const [presetModule, setPresetModule] = useState("");
  const [presetStage, setPresetStage] = useState("");
  const recommended = recommendedPages(form.role);
  const liveModules = eligibleLiveApprovalModules(form.role).filter(key => editing || key !== "storefrontSettings");

  const [loading, setLoading] = useState(true);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const refresh = useCallback(async () => {
    setLoading(true);
    setError("");

    try {
      const records = await listApiStaffUsers(
        authenticatedRequest
      );

      setUsers(Array.isArray(records) ? records : []);
    } catch (err) {
      setUsers([]);

      setError(
        err.message || "Could not load staff accounts."
      );
    } finally {
      setLoading(false);
    }
  }, [authenticatedRequest]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const visibleUsers = useMemo(() => {
    const search = query.trim().toLowerCase();

    return users.filter((record) => {
      const matchesSearch =
        !search ||
        [record.name, record.email, record.id].some(
          (value) =>
            String(value || "")
              .toLowerCase()
              .includes(search)
        );

      const matchesRole =
        roleFilter === "All" ||
        record.role === roleFilter;

      const matchesStatus =
        statusFilter === "All" ||
        (statusFilter === "Active"
          ? record.active
          : !record.active);

      return (
        matchesSearch &&
        matchesRole &&
        matchesStatus
      );
    });
  }, [users, query, roleFilter, statusFilter]);

  const activeCount = users.filter(
    (record) => record.active
  ).length;

  const adminCount = users.filter(
    (record) =>
      record.active && record.role === "ADMIN"
  ).length;

  function openCreate() {
    if (!isOrganizationAdmin) return;

    setEditing(null);
    setTransferMode(false);setNewDepartment("");setTransferReason("");setCrossConfirmation("");
    setActionOtp("");
    setPresetModule("");
    setPresetStage("");
    setForm(blankForm());
    setError("");
    setNotice("");
    setShowEditor(true);
  }

  function openPermissionEditor(record) {
    if (!isOrganizationAdmin || record.role === "ADMIN") return;

    if (
      String(record.id) === String(currentUser?.id)
    ) {
      setError("You cannot change your own permissions.");
      return;
    }

    setEditing(record);
    setTransferMode(false);setNewDepartment("");setTransferReason("");setCrossConfirmation("");
    setActionOtp("");
    setPresetModule("");
    setPresetStage("");

    setForm({
      ...blankForm(),
      role: record.role,
      approvalAuthorities: record.approvalAuthorities || {},
      actionQuotaLimit: record.actionQuotaLimit == null ? "" : String(record.actionQuotaLimit),
      permissions: Array.isArray(record.permissions)
        ? record.permissions.filter(
            (key) =>
              !RESTRICTED_PERMISSION_KEYS.has(key)
          )
        : [],
    });

    setError("");
    setNotice("");
    setShowEditor(true);
  }

  function updateField(name, value) {
    if (name === "role") {
      setPresetModule("");
      setPresetStage("");
      // A department change must not silently carry forward the old role's draft grants.
      setForm(current => ({ ...current, role: value, permissions: [], approvalAuthorities: {} }));
      return;
    }
    setForm((current) => ({
      ...current,
      [name]: value,
    }));
  }

  function togglePermission(key, checked) {
    setForm((current) => ({
      ...current,

      approvalAuthorities: checked ? current.approvalAuthorities : Object.fromEntries(
        Object.entries(current.approvalAuthorities).filter(([module]) => module !== key)
      ),
      permissions: checked
        ? [...new Set([...current.permissions, key])]
        : current.permissions.filter(
            (item) => item !== key
          ),
    }));
  }

  function setAuthority(module, stage) {
    setForm((current) => {
      const grants = { ...current.approvalAuthorities };
      if (stage) grants[module] = stage;
      else delete grants[module];
      return { ...current, approvalAuthorities: grants };
    });
  }

  async function save(event) {
    event.preventDefault();

    setBusy(true);
    setError("");
    setNotice("");

    try {
      if (editing) {
        // Transfer is a separate write; never carry permission drafts with it.
        if (!isOrganizationAdmin) {
          throw new Error(
            "You are not allowed to update this account."
          );
        }

        if (transferMode) {
          await changeApiStaffDepartment(editing.id, {expectedRole:editing.backendRole || editing.role, role:newDepartment, reason:transferReason, actionOtp}, authenticatedRequest);
          setNotice(`Department changed for ${editing.name}. Sessions revoked; assign new permissions separately.`);
        } else {
        if (crossAssignments.length && !crossConfirmed) throw new Error("Confirm the cross-department assignments.");
        await updateApiStaffUser(
          editing.id,
          {
            actionOtp,
            permissions: form.permissions,
            approvalAuthorities: form.approvalAuthorities,
            crossDepartmentConfirmed: crossConfirmed,
            actionQuotaLimit: form.actionQuotaLimit === "" ? null : Number(form.actionQuotaLimit),
          },
          authenticatedRequest
        );

        setNotice(
          `Permissions updated for ${editing.name}.`
        );
        }
      } else {
        if (!isOrganizationAdmin) {
          throw new Error("Only organization administrators can invite staff.");
        }

        if (!form.name.trim()) {
          throw new Error("Enter the staff member's name.");
        }

        if (!/^\S+@\S+\.\S+$/.test(form.email.trim())) {
          throw new Error("Enter a valid work email.");
        }

        if (form.role === "ADMIN" || !CRM_ROLES.includes(form.role)) {
          throw new Error("Select a valid staff role.");
        }

        await inviteApiStaffUser(
          {
            ...form,
            actionOtp,
            name: form.name.trim(),
            email: form.email.trim().toLowerCase(),
          },
          authenticatedRequest
        );

        setNotice("Invitation sent. Staff will appear after activating their account.");
      }

      setShowEditor(false);
      setEditing(null);

      await refresh();
    } catch (err) {
      setError(
        err.message || "Could not save staff changes."
      );
    } finally {
      setActionOtp("");
      setBusy(false);
    }
  }

  const editorTitle = editing
    ? `${transferMode ? "Change department" : "Assign permissions"}: ${editing.name}`
    : "Invite staff member";

  return (
    <div className="crm-page">
      <PageHeader
        title="Users & Permissions"
        description={
          isSuperAdmin
            ? "View staff accounts across organizations."
            : "Invite staff and manage their page permissions within your organization."
        }
        action={
          isOrganizationAdmin ? (
            <button
              type="button"
              className="crm-button crm-button-primary"
              onClick={openCreate}
            >
              <UserPlus size={16} />
              Invite staff
            </button>
          ) : null
        }
      />

      {notice && (
        <div className="crm-success-banner" role="status">
          {notice}
        </div>
      )}

      {error && !showEditor && (
        <div className="crm-error-banner" role="alert">
          {error}
        </div>
      )}

      <div className="crm-metrics-grid crm-metrics-three">
        <MetricCard
          label="Staff accounts"
          value={users.length}
          note="Accounts returned by Django"
          tone="blue"
        />

        <MetricCard
          label="Active accounts"
          value={activeCount}
          note="Currently active staff"
          tone="green"
        />

        <MetricCard
          label="Organization Admins"
          value={adminCount}
          note="Active Admin accounts"
          tone="purple"
        />
      </div>

      <SectionCard
        title="Staff directory"
        subtitle="Staff records are loaded from the authenticated Django API."
        action={
          <button
            type="button"
            className="crm-button crm-button-secondary crm-button-small"
            onClick={refresh}
            disabled={loading}
          >
            <RefreshCw size={13} />
            {loading ? "Loading..." : "Refresh"}
          </button>
        }
      >
        <div className="crm-toolbar">
          <label className="crm-search-field">
            <Search size={15} />

            <input
              value={query}
              onChange={(event) =>
                setQuery(event.target.value)
              }
              placeholder="Search name, email or ID..."
              aria-label="Search staff"
            />
          </label>

          <label className="crm-filter-field">
            Role

            <select
              value={roleFilter}
              onChange={(event) =>
                setRoleFilter(event.target.value)
              }
            >
              <option value="All">All roles</option>

              {CRM_ROLES.filter((role) => role !== "ADMIN").map((role) => (
                <option key={role} value={role}>
                  {ROLE_LABELS[role] || role}
                </option>
              ))}
            </select>
          </label>

          <label className="crm-filter-field">
            Status

            <select
              value={statusFilter}
              onChange={(event) =>
                setStatusFilter(event.target.value)
              }
            >
              <option value="All">All statuses</option>
              <option value="Active">Active</option>
              <option value="Inactive">Inactive</option>
            </select>
          </label>

          <span className="crm-result-count">
            {visibleUsers.length} account(s)
          </span>
        </div>

        {loading ? (
          <p role="status">Loading staff accounts...</p>
        ) : visibleUsers.length === 0 ? (
          <EmptyState
            title="No staff accounts found"
            message={
              error
                ? "Check the API error and refresh."
                : "No staff accounts match the selected filters."
            }
          />
        ) : (
          <div className="crm-table-wrap">
            <table className="crm-table crm-staff-table">
              <thead>
                <tr>
                  <th>Staff member</th>
                  <th>Role</th>
                  <th>Organization ID</th>
                  <th>Page permissions</th>
                  <th>Approval authorities</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>

              <tbody>
                {visibleUsers.map((record) => {
                  const isSelf =
                    String(record.id) ===
                    String(currentUser?.id);

                  return (
                    <tr key={record.id}>
                      <td>
                        <div className="crm-table-person">
                          <span className="crm-customer-avatar">
                            {String(record.name || "S")
                              .split(/\s+/)
                              .map((part) => part[0])
                              .slice(0, 2)
                              .join("")
                              .toUpperCase()}
                          </span>

                          <span>
                            <strong>
                              {record.name}
                              {isSelf ? " (you)" : ""}
                            </strong>
                            <small>{record.email}</small>
                          </span>
                        </div>
                      </td>

                      <td>
                        {ROLE_LABELS[record.role] ||
                          record.role}
                      </td>

                      <td>
                        {record.organizationId || "—"}
                      </td>

                      <td>
                        {record.permissions?.length || 0} assigned
                      </td>

                      <td>
                        {Object.keys(record.approvalAuthorities || {}).length} assigned
                      </td>
                      <td>
                        <StatusBadge
                          status={
                            record.active
                              ? "Active"
                              : "Inactive"
                          }
                        />
                      </td>

                      <td>
                        {isOrganizationAdmin && !isSelf && record.role !== "ADMIN" ? (
                          <div className="crm-staff-account-actions">
                          <button
                            type="button"
                            className="crm-button crm-button-secondary crm-button-small"
                            onClick={() =>
                              openPermissionEditor(record)
                            }
                          >
                            <ShieldCheck size={13} />
                            Assign access
                          </button>
                          {ORDINARY_ROLES.includes(record.role) && <button type="button" className="crm-button crm-button-secondary crm-button-small" onClick={()=>setSessionStaff(record)}>Sessions</button>}
                          </div>
                        ) : isSelf ? (
                          <span>Own account</span>
                        ) : (
                          <span>Managed at creation</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>

      {sessionStaff && isOrganizationAdmin && <StaffSessionsDialog key={sessionStaff.id} staff={sessionStaff} request={authenticatedRequest} onClose={()=>setSessionStaff(null)}/>}
      {showEditor && (
        <Modal
          title={editorTitle}
          description={editing ? ROLE_LABELS[form.role] || form.role : undefined}
          onClose={() => {
            if (!busy) {
              setShowEditor(false);
              setEditing(null);
              setActionOtp("");
              setError("");
            }
          }}
          width="900px"
        >
          <form
            className="crm-form crm-user-editor"
            onSubmit={save}
          >
            {error && (
              <div className="crm-error-banner" role="alert">
                {error}
              </div>
            )}

            {editing && editing.departmentChangeAllowed && <div className="crm-department-header">
              <div><small>Current department</small><strong>{ROLE_LABELS[editing.role] || editing.role}</strong></div>
              <button type="button" disabled={busy} className="crm-button crm-button-secondary" onClick={()=>{setTransferMode(v=>!v);setNewDepartment("");setTransferReason("");setActionOtp("");setError("");setCrossConfirmation("");}}>{transferMode?"Back to permissions":"Change department"}</button>
            </div>}
            {transferMode ? <SectionCard title="Department transfer" className="crm-permission-section">
              <div className="crm-permission-body crm-department-form">
                <label className="crm-form-field">New department *<select required disabled={busy} value={newDepartment} onChange={e=>{setNewDepartment(e.target.value);setActionOtp("");}}><option value="">Choose department</option>{ORDINARY_ROLES.filter(role=>role!==editing.role).map(role=><option key={role} value={role}>{ROLE_LABELS[role] || role}</option>)}</select></label>
                <label className="crm-form-field">Reason *<textarea rows={3} required maxLength={500} disabled={busy} value={transferReason} onChange={e=>setTransferReason(e.target.value)}/></label>
                <div className="crm-permission-warning">Existing page access and approval authorities will be cleared. Sessions revoked; pending approvals involving this employee as Maker or Reviewer will be invalidated. Hourly quota is unchanged.</div>
              </div>
            </SectionCard> : <>
            {!editing && (
              <>
                <div className="crm-form-grid crm-permission-identity">
                  <label className="crm-form-field">
                    Full name *

                    <input
                      value={form.name}
                      onChange={(event) =>
                        updateField("name", event.target.value)
                      }
                      maxLength={150}
                      required
                    />
                  </label>

                  <label className="crm-form-field">
                    Work email *

                    <input
                      type="email"
                      value={form.email}
                      onChange={(event) =>
                        updateField("email", event.target.value)
                      }
                      required
                    />
                  </label>

                  <label className="crm-form-field">
                    Role *

                    <select
                      value={form.role}
                      onChange={(event) =>
                        updateField("role", event.target.value)
                      }
                    >
                      {CRM_ROLES.filter((role) => role !== "ADMIN").map((role) => (
                        <option key={role} value={role}>
                          {ROLE_LABELS[role] || role}
                        </option>
                      ))}
                    </select>
                  </label>

                </div>

              </>
            )}

            <SectionCard
              title="Page permissions"
              subtitle={`${form.permissions.length} selected`}
              className="crm-permission-section"
              action={recommended.length > 0 && (
                <button type="button" disabled={busy} className="crm-button crm-button-secondary" onClick={() => { setForm(replaceSuggestedPages); setActionOtp(""); }}>Replace with recommended</button>
              )}
            >
              <div className="crm-permission-body">
                {recommended.length > 0 && <div className="crm-permission-legend"><span aria-hidden="true" /> Recommended for {ROLE_LABELS[form.role] || form.role}</div>}
                <div className="crm-permission-grid">
                  {PERMISSION_OPTIONS.filter(([key]) => editing || key !== "storefrontSettings").map(([key, label]) => (
                    <label key={key} className={`crm-user-active-toggle crm-permission-option${recommended.includes(key) ? " crm-permission-recommended" : ""}${form.permissions.includes(key) ? " is-selected" : ""}`}>
                      <input type="checkbox" checked={form.permissions.includes(key)} disabled={busy} onChange={event => togglePermission(key, event.target.checked)} />
                      <strong>{label}</strong>
                    </label>
                  ))}
                </div>
              </div>
            </SectionCard>

            {liveModules.length > 0 && (
              <SectionCard title="Single-module access" className="crm-permission-section">
                <div className="crm-permission-body">
                  <div className="crm-permission-preset-grid">
                    <label className="crm-form-field">Module<select value={presetModule} disabled={busy} onChange={e => setPresetModule(e.target.value)}><option value="">Choose module</option>{liveModules.map(key => <option key={key} value={key}>{PAGE_PERMISSION_LABELS[key]}</option>)}</select></label>
                    {editing && <label className="crm-form-field">Stage<select value={presetStage} disabled={busy} onChange={e => setPresetStage(e.target.value)}><option value="">Choose stage</option>{APPROVAL_STAGES.map(stage => <option key={stage} value={stage}>{stage}</option>)}</select></label>}
                    <button type="button" disabled={busy || !presetModule || (editing && !presetStage)} className="crm-button crm-button-secondary" onClick={() => { setForm(current => singleModuleDraft(current, presetModule, presetStage, Boolean(editing))); setActionOtp(""); }}>Replace draft</button>
                  </div>
                  {!editing && <small className="crm-permission-note">Assign approval stage after activation.</small>}
                </div>
              </SectionCard>
            )}

            {editing && (
              <SectionCard title="Approval authorities" className="crm-permission-section">
                <div className="crm-permission-body crm-authority-grid">
                  {Object.entries(APPROVAL_MODULE_ROLES).filter(([module]) => eligibleApprovalModule(form.role,module) && form.permissions.includes(module)).map(([module]) => (
                    <label key={module} className="crm-form-field crm-authority-field">
                      <span>{PAGE_PERMISSION_LABELS[module] || module}</span>
                      <select disabled={busy || (!approvalCoverage(module) && !form.approvalAuthorities[module])} value={form.approvalAuthorities[module] || ""} onChange={(event) => setAuthority(module, event.target.value)}>
                        <option value="">No authority</option>
                        {APPROVAL_STAGES.filter(stage => approvalCoverage(module) || stage === form.approvalAuthorities[module]).map((stage) => <option key={stage} value={stage}>{stage}</option>)}
                      </select>
                      <small>{isCrossDepartment(form.role,module) ? "Cross-department · " : ""}{module === "products" ? "Creation, bulk, details, status and pricing" : approvalCoverage(module) || "Workflow pending"}</small>
                    </label>
                  ))}
                  {!Object.entries(APPROVAL_MODULE_ROLES).some(([module]) => eligibleApprovalModule(form.role,module) && form.permissions.includes(module)) && <small className="crm-permission-note">No eligible modules selected.</small>}
                </div>
              </SectionCard>
            )}
            {editing && (
              <SectionCard title="Hourly action limit" className="crm-permission-section">
                <div className="crm-permission-body crm-permission-quota">
                  <label className="crm-form-field">
                    Actions per hour (max {editing.actionQuotaCeiling})
                    <input type="number" min="1" max={editing.actionQuotaCeiling} step="1" value={form.actionQuotaLimit} placeholder={String(editing.actionQuotaCeiling)} onChange={(event) => updateField("actionQuotaLimit", event.target.value)} />
                  </label>
                  <small className="crm-permission-note">Blank uses platform limit; used actions do not reset.</small>
                </div>
              </SectionCard>
            )}
            {editing && crossAssignments.length > 0 && <label className="crm-cross-department-confirm"><input type="checkbox" required disabled={busy} checked={crossConfirmed} onChange={e=>{setCrossConfirmation(e.target.checked?crossKey:"");setActionOtp("");}}/><span><strong>Confirm cross-department access</strong><small>{crossAssignments.map(([module,stage])=>`${PAGE_PERMISSION_LABELS[module] || module}: ${stage}`).join(" · ")}</small></span></label>}
            <div className="crm-permission-warning">Category, product, inventory, coupon, order fulfillment and shipment approvals are enforced when enabled. Other modules remain pending.</div>
            </>}

            <div className="crm-permission-confirm">
            <label className="crm-form-field crm-permission-otp">
              Fresh authenticator code *
              <input type="password" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required disabled={busy} value={actionOtp} onChange={(event) => setActionOtp(event.target.value.replace(/[^0-9]/g, "").slice(0, 6))} />
              <small>Use a new 6-digit code.</small>
            </label>
            <div className="crm-form-actions">
              <button
                type="button"
                className="crm-button crm-button-secondary"
                disabled={busy}
                onClick={() => {
                  setShowEditor(false);
                  setEditing(null);
                  setActionOtp("");
                  setError("");
                }}
              >
                Cancel
              </button>

              <button
                type="submit"
                className="crm-button crm-button-primary"
                disabled={busy || (transferMode ? !newDepartment || !transferReason.trim() : crossAssignments.length > 0 && !crossConfirmed)}
              >
                {busy
                  ? "Saving..."
                  : editing
                    ? transferMode ? "Confirm department change" : "Save permissions"
                    : "Invite staff member"}
              </button>
            </div>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}

export default UserManagement;
