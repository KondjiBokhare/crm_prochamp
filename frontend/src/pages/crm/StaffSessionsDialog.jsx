import { useEffect, useState } from 'react';
import { Modal } from '../../components/crm/CrmUI';
import { listStaffSessions, revokeStaffSession } from '../../services/staffSessions.js';
import './StaffSessionsDialog.css';

export default function StaffSessionsDialog({staff, request, onClose}) {
  const [data,setData] = useState(null);
  const [loading,setLoading] = useState(true);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const [revision,setRevision] = useState(0);
  const [selected,setSelected] = useState('');
  const [reason,setReason] = useState('');
  const [otp,setOtp] = useState('');
  useEffect(() => {
    let cancelled = false;
    listStaffSessions(request,staff.id).then(result=>{if(!cancelled){setData(result);setLoading(false);}})
      .catch(err=>{if(!cancelled){setData(null);setError(err.message);setLoading(false);}});
    return ()=>{cancelled=true;};
  },[staff.id,request,revision]);
  async function revoke(event) {
    event.preventDefault();
    if (!selected || busy || loading || !data || (selected !== 'all' && !data.results.some(row=>row.id===selected))) return;
    setBusy(true);setError('');setNotice('');
    try {
      const result = await revokeStaffSession(request,staff.id,selected==='all'?null:selected,reason,otp);
      setNotice(`${result.revoked} session(s) revoked. Fresh sign-in is required.`);
    } catch(err) {setError(err.message);}
    finally {setBusy(false);setOtp('');setSelected('');setData(null);setLoading(true);setRevision(value=>value+1);}
  }
  return <Modal title="Staff sessions" description={staff.email} width="720px" onClose={()=>{if(!busy)onClose();}}>
    <form className="crm-form crm-staff-sessions" onSubmit={revoke}>
      {error && <div className="crm-error-banner" role="alert">{error}</div>}
      {notice && <p role="status">{notice}</p>}
      <div className="crm-staff-sessions-heading"><strong>Active sessions</strong><button type="button" className="crm-button crm-button-secondary crm-button-small" disabled={busy||loading} onClick={()=>{setData(null);setLoading(true);setError('');setSelected('');setOtp('');setRevision(value=>value+1);}}>Refresh</button></div>
      {loading ? <p role="status">Loading sessions…</p> : data && <>
        {data.results.length===0 && <p>No active sessions.</p>}
        {data.truncated && <p>Showing the latest 100 sessions.</p>}
        <div className="crm-staff-session-list">{data.results.map(row=><label className="crm-staff-session-row" key={row.id}>
          <input type="radio" name="staff-session" value={row.id} checked={selected===row.id} disabled={busy} onChange={()=>{setSelected(row.id);setOtp('');}}/>
          <span><strong>Session {row.id.slice(0,8)}</strong><small>Created: {new Date(row.created_at).toLocaleString()}</small><small>Expires: {new Date(row.expires_at).toLocaleString()}</small></span>
          <span>{row.mfa_verified?'MFA verified':'MFA not recorded'}</span>
        </label>)}</div>
        <label className="crm-staff-session-row"><input type="radio" name="staff-session" checked={selected==='all'} disabled={busy} onChange={()=>{setSelected('all');setOtp('');}}/><strong>Revoke all sessions and pending login challenges</strong></label>
        <label className="crm-form-field">Revocation reason *<textarea rows={3} minLength={10} maxLength={300} required disabled={busy} value={reason} onChange={event=>setReason(event.target.value)}/></label>
        <label className="crm-form-field">Fresh authenticator code *<input type="password" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required disabled={busy} value={otp} onChange={event=>setOtp(event.target.value.replace(/[^0-9]/g,'').slice(0,6))}/></label>
        <button type="submit" className="crm-button crm-button-danger" disabled={busy||!selected||reason.trim().length<10||!/^\d{6}$/.test(otp)}>{busy?'Revoking…':selected==='all'?'Revoke all sessions':'Revoke selected session'}</button>
      </>}
    </form>
  </Modal>;
}
