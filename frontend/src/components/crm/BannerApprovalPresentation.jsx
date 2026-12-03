import { ClipboardList, Image as ImageIcon, Plus, RefreshCw, ShieldCheck } from 'lucide-react';
import { PageHeader, SectionCard } from './CrmUI';
import { CREATE, EDIT, label } from '../../services/promotionApproval';
import { bannerSubmissionBlocker, bannerNeedsPager, bannerPreviewColors } from '../../services/bannerWorkspacePresentation';
import '../../styles/banner-workspace.css';

const labels = {
  name: 'Banner name', eyebrow: 'Eyebrow / short label', title: 'Headline', subtitle: 'Subtitle',
  button_text: 'Button text', target_url: 'Storefront destination', image_url: 'HTTPS image URL',
  background_color: 'Background color', text_color: 'Text color', start_date: 'Start date', end_date: 'End date',
};
const fields = [['name',100],['eyebrow',70],['title',100],['subtitle',220],['button_text',35],['target_url',500],['image_url',1000],['background_color',7],['text_color',7],['start_date',10],['end_date',10]];
const requiredFields = ['name','title','target_url','background_color','text_color','start_date','end_date'];
const actionLabel = value => ({ CREATE_BANNER:'Create banner draft', EDIT_BANNER:'Edit banner', ACTIVATE_BANNER:'Activate banner', PAUSE_BANNER:'Pause banner', DELETE_BANNER:'Delete banner' })[value] || label(value);

function Badge({ value }) {
  const tone = ['APPLIED','ACTIVE'].includes(String(value).toUpperCase()) ? 'positive' : ['REJECTED','EXPIRED'].includes(String(value).toUpperCase()) ? 'negative' : ['PENDING_REVIEW','PENDING_APPROVAL'].includes(value) ? 'pending' : 'neutral';
  return <span className={`banner-status banner-status-${tone}`}>{label(value) || 'Unknown'}</span>;
}
function Pager({ data, page, setPage, busy, name }) {
  if (!bannerNeedsPager(data, page)) return null;
  return <nav aria-label={`${name} pagination`} className="banner-pager"><button type="button" className="crm-button crm-button-secondary" disabled={busy || page===1} onClick={()=>setPage(page-1)}>Previous</button><span>Page {page}</span><button type="button" className="crm-button crm-button-secondary" disabled={busy || !data?.next} onClick={()=>setPage(page+1)}>Next</button></nav>;
}
function Empty({ icon: Icon, title, children }) {
  return <div className="banner-empty"><Icon size={26} aria-hidden="true"/><strong>{title}</strong><p>{children}</p></div>;
}
function BannerSummary({ details, title, preview = false }) {
  return <div className="banner-summary"><div className="banner-summary-heading"><strong>{title}</strong>{details.status&&<Badge value={details.status}/>}</div>
    {preview&&<div className="banner-copy-preview" style={bannerPreviewColors(details)}><small>{details.eyebrow || 'Banner preview'}</small><strong>{details.title || 'Your headline'}</strong>{details.subtitle&&<p>{details.subtitle}</p>}{details.button_text&&<span className="banner-copy-button">{details.button_text}</span>}</div>}
    <dl className="banner-facts">{Object.entries({...labels, placement:'Placement'}).map(([key,name])=><div key={key}><dt>{name}</dt><dd>{details[key] || '—'}</dd></div>)}</dl>
    {preview&&<p className="banner-muted">Text and color preview only. Remote images are not loaded here.</p>}
  </div>;
}
export default function BannerApprovalPresentation({ stage, records, queue, recordsError, queueError, page, qpage, target, row, action, form, note, otp, decision, error, notice, busy, proposed, allowed, refresh, create, select, selectRow, setPage, setQpage, setAction, field, setNote, setOtp, setDecision, submit }) {
  const editing = proposed && [CREATE, EDIT].includes(action);
  const evidence = row?.payload?.evidence || target;
  const details = row?.payload?.details;
  const canSubmit = proposed || allowed.length > 0;
  const blocker = canSubmit ? bannerSubmissionBlocker({ proposed, action, target, form, allowed, decision, note, otp, busy }) : '';
  return <div className="crm-page crm-banner-approval-page">
    <PageHeader title="Banner Management" description="Manage storefront banners and publication approvals." action={<button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={refresh}><RefreshCw size={15}/> Refresh</button>}/>
    <div className="banner-toolbar"><div><Badge value={stage || 'Read-only'}/><span>Independent publication approval</span></div>{stage==='MAKER'&&<button type="button" className="crm-button crm-button-primary" disabled={busy} onClick={create}><Plus size={16}/> New banner draft</button>}</div>
    {error&&<div className="crm-error-banner" role="alert">{error}</div>}
    {notice&&<div className="crm-success-banner" role="status">Last submission: {notice}</div>}
    <div className="banner-columns">
      <div className="banner-column">
        <SectionCard title="Banner records" subtitle="Select a banner to view its current settings." className="banner-panel" action={records&&<span className="banner-count">{records.count}</span>}>
          <div className="banner-panel-body">
            {records?.results.map(t=><button type="button" key={t.banner_id} className="banner-queue-item" disabled={busy} aria-pressed={target?.banner_id===t.banner_id&&!row} onClick={()=>select(t)}><div><strong>{t.name}</strong><Badge value={t.status}/></div><span>{t.placement} · {t.title}</span><small>{t.start_date} — {t.end_date}</small></button>)}
            {!records?.results.length&&<Empty icon={ImageIcon} title={recordsError?'Records unavailable':records?'No banners yet':'Loading banners…'}>{recordsError?'Refresh to try again.':records?(stage==='MAKER'?'Use New banner draft to prepare your first banner.':'Approved banner drafts will appear here.'):'Retrieving current records.'}</Empty>}
            <Pager data={records} page={page} setPage={setPage} busy={busy} name="Banner records"/>
          </div>
        </SectionCard>
        {stage&&<SectionCard title={stage==='MAKER'?'My proposals':'Approval queue'} subtitle="Select a proposal to inspect its evidence." className="banner-panel" action={queue&&<span className="banner-count">{queue.count}</span>}>
          <div className="banner-panel-body">
            {queue?.results.map(r=><button type="button" key={r.id} className="banner-queue-item" disabled={busy} aria-pressed={row?.id===r.id} onClick={()=>selectRow(r)}><div><strong>#{r.id} · {actionLabel(r.action)}</strong><Badge value={r.status}/></div><span>{r.payload?.details?.name || r.payload?.evidence?.name || 'Banner proposal'}</span></button>)}
            {!queue?.results.length&&<Empty icon={ClipboardList} title={queueError?'Queue unavailable':queue?'No proposals':'Loading proposals…'}>{queueError?'Refresh to try again.':queue?'Submitted proposals for your role will appear here.':'Retrieving approval records.'}</Empty>}
            <Pager data={queue} page={qpage} setPage={setQpage} busy={busy} name="Approval queue"/>
          </div>
        </SectionCard>}
      </div>
      <div className="banner-column">
        <SectionCard title="Publication evidence" className="banner-panel">
          <div className="banner-panel-body">
            {!evidence&&!row&&!editing&&<Empty icon={ShieldCheck} title="No banner or proposal selected">Choose a record or start a new draft if you have Maker authority.</Empty>}
            {editing&&action===CREATE&&<p className="banner-policy">A newly approved banner is saved as Draft. Activation requires a separate approved proposal.</p>}
            {evidence&&<BannerSummary title="Current settings" details={evidence} preview={!editing}/>}
            {details&&<BannerSummary title="Proposed settings" details={details} preview/>}
            {row&&<div className="banner-summary"><div className="banner-summary-heading"><strong>Approval #{row.id} · {actionLabel(row.action)}</strong><Badge value={row.status}/></div><dl className="banner-facts"><div><dt>Maker reason</dt><dd>{row.maker_reason || '—'}</dd></div><div><dt>Review note</dt><dd>{row.review_note || '—'}</dd></div></dl>{!allowed.length&&<p className="banner-muted">No decision available for your current role or proposal state.</p>}</div>}
            {(evidence||row)&&<details className="banner-raw"><summary>Full approval evidence</summary><pre>{JSON.stringify(row?.payload || evidence,null,2)}</pre></details>}
            <p className="banner-policy"><ShieldCheck size={16} aria-hidden="true"/> Create drafts first. Pause active banners before editing or deletion. Use relative storefront paths and HTTPS images.</p>
          </div>
        </SectionCard>
        {canSubmit&&<SectionCard title={proposed?'Prepare banner proposal':'Approval decision'} className="banner-panel">
          <form className="banner-panel-body" onSubmit={e=>{if(blocker){e.preventDefault();return;}submit(e);}}>
            {proposed&&target&&<label className="crm-form-field">Operation<select disabled={busy} value={action} onChange={e=>setAction(e.target.value)}>{target.allowed_actions.map(a=><option key={a} value={a}>{actionLabel(a)}</option>)}</select></label>}
            {editing&&<><div className="banner-form-grid">{fields.map(([k,max])=><label key={k} className={`crm-form-field${['subtitle','target_url','image_url'].includes(k)?' banner-wide':''}`}>{labels[k]}{requiredFields.includes(k)?' *':''}<input disabled={busy} type={k.endsWith('_date')?'date':'text'} maxLength={max} required={requiredFields.includes(k)} value={form[k]??''} onChange={e=>field(k,e.target.value)}/>{k==='target_url'&&<small>Example: /products</small>}{k==='image_url'&&<small>Optional HTTPS image address.</small>}</label>)}<label className="crm-form-field">Placement<select disabled={busy} value={form.placement} onChange={e=>field('placement',e.target.value)}><option value="HERO">Homepage hero</option><option value="PROMO">Promotional tile</option></select></label></div><div className="banner-copy-preview" style={bannerPreviewColors(form)}><small>{form.eyebrow || 'Banner preview'}</small><strong>{form.title || 'Your headline'}</strong>{form.subtitle&&<p>{form.subtitle}</p>}{form.button_text&&<span className="banner-copy-button">{form.button_text}</span>}</div><p className="banner-muted">Text and color preview only; image URL is not loaded.</p></>}
            {allowed.length>0&&<label className="crm-form-field">Decision<select disabled={busy} required value={decision} onChange={e=>setDecision(e.target.value)}><option value="">Choose decision</option>{allowed.map(d=><option key={d} value={d}>{label(d)}</option>)}</select></label>}
            <label className="crm-form-field">Reason / decision note *<textarea disabled={busy} required minLength={10} maxLength={500} value={note} onChange={e=>setNote(e.target.value)}/><small>{note.length}/500 · At least 10 characters</small></label>
            <label className="crm-form-field banner-otp">Fresh authenticator code *<input disabled={busy} type="password" required inputMode="numeric" autoComplete="off" maxLength={6} pattern="[0-9]{6}" value={otp} onChange={e=>setOtp(e.target.value.replace(/\D/g,''))}/></label>
            <div className="banner-submit"><button type="submit" className="crm-button crm-button-primary" disabled={Boolean(blocker)}>{busy?'Submitting…':proposed?'Submit proposal':'Confirm decision'}</button>{blocker&&<p className="banner-muted" role="status">{blocker}</p>}</div>
          </form>
        </SectionCard>}
      </div>
    </div>
  </div>;
}
