
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  RefreshCw,
  Search,
  ShieldCheck,
  UserPlus,
   
} from "lucide-react";

import { useAuth } from "../../context/AuthContext";

import {
  listApiStaffUsers,
  inviteApiStaffUser,
  updateApiStaffUser,
} from "../../services/crmOperationsApiService";

import { APPROVAL_MODULE_ROLES, APPROVAL_STAGES } from "../../auth/approvalAuthorities.js";
import { CRM_ROLES, ROLE_LABELS } from "../../auth/roles";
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
  "storefrontSettings",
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

  const [showEditor, setShowEditor] = useState(false);
  const [editing, setEditing] = useState(null);

  const [form, setForm] = useState(blankForm);
  const [actionOtp, setActionOtp] = useState("");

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
    setActionOtp("");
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
    setActionOtp("");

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
        // Organization Admin updates permissions only.
        if (!isOrganizationAdmin) {
          throw new Error(
            "You are not allowed to update this account."
          );
        }

        await updateApiStaffUser(
          editing.id,
          {
            actionOtp,
            permissions: form.permissions,
            approvalAuthorities: form.approvalAuthorities,
            actionQuotaLimit: form.actionQuotaLimit === "" ? null : Number(form.actionQuotaLimit),
          },
          authenticatedRequest
        );

        setNotice(
          `Permissions updated for ${editing.name}.`
        );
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
    ? `Assign permissions: ${editing.name}`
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

      {showEditor && (
        <Modal
          title={editorTitle}
          description={
            editing
              ? "Select only the CRM pages this staff member is allowed to access."
              : "Invite a staff member and explicitly choose their page permissions."
          }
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

            {!editing && (
              <>
                <div className="crm-form-grid">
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

                <div className="crm-demo-notice">
                  Staff will receive an activation code and choose their own password. Their organization is assigned automatically.
                </div>
              </>
            )}

            <SectionCard
              title="Page access permissions"
              subtitle={`${form.permissions.length} page(s) selected. Roles do not grant access; unselected pages will be denied.`}
            >
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns:
                    "repeat(auto-fit, minmax(220px, 1fr))",
                  gap: "12px",
                }}
              >
                {PERMISSION_OPTIONS.map(([key, label]) => (
                  <label
                    key={key}
                    className="crm-user-active-toggle"
                  >
                    <input
                      type="checkbox"
                      checked={form.permissions.includes(key)}
                      onChange={(event) =>
                        togglePermission(
                          key,
                          event.target.checked
                        )
                      }
                    />

                    <span>
                      <strong>{label}</strong>
                    </span>
                  </label>
                ))}
              </div>
            </SectionCard>

            {editing && (
              <SectionCard title="Hourly action limit" subtitle="One combined rolling 60-minute budget across controlled staff writes. Blank uses the platform limit.">
                <label className="crm-form-field">
                  Maximum actions per hour (platform maximum: {editing.actionQuotaCeiling})
                  <input type="number" min="1" max={editing.actionQuotaCeiling} step="1" value={form.actionQuotaLimit} placeholder={String(editing.actionQuotaCeiling)} onChange={(event) => updateField("actionQuotaLimit", event.target.value)} />
                </label>
                <p>Changing the limit does not reset actions already used. Individual action caps still apply.</p>
              </SectionCard>
            )}
            {editing && (
              <SectionCard title="Approval authorities" subtitle="Assign one independent stage per module. Page access and department eligibility are required. Workflow enforcement will be added separately.">
                {Object.entries(APPROVAL_MODULE_ROLES).filter(([module, roles]) => roles.includes(form.role) && form.permissions.includes(module)).map(([module]) => (
                  <label key={module} className="crm-form-field">
                    {PAGE_PERMISSION_LABELS[module] || module}
                    <select value={form.approvalAuthorities[module] || ""} onChange={(event) => setAuthority(module, event.target.value)}>
                      <option value="">No authority</option>
                      {APPROVAL_STAGES.map((stage) => <option key={stage} value={stage}>{stage}</option>)}
                    </select>
                  </label>
                ))}
                {!Object.entries(APPROVAL_MODULE_ROLES).some(([module, roles]) => roles.includes(form.role) && form.permissions.includes(module)) && <p>No eligible approval modules selected.</p>}
              </SectionCard>
            )}
            <div className="crm-demo-notice">
              Access is assigned per page. Django must independently
              enforce these permissions for API requests.
            </div>

            <label className="crm-form-field">
              Fresh authenticator code *
              <input type="password" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required disabled={busy} value={actionOtp} onChange={(event) => setActionOtp(event.target.value.replace(/[^0-9]/g, "").slice(0, 6))} />
              <small>Use a new six-digit code, not the code used to sign in or a recovery code. Each code works only once.</small>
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
                disabled={busy}
              >
                {busy
                  ? "Saving..."
                  : editing
                    ? "Save permissions"
                    : "Invite staff member"}
              </button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}

export default UserManagement;
