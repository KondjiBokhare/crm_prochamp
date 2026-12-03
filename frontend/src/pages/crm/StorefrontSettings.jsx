import { useMemo, useRef, useState } from "react";
import { Image as ImageIcon, Save, Settings2, Trash2 } from "lucide-react";
import { DEFAULT_FOOTER_LINKS, mergePublishedSettings, siteSettingsApiMode, useCategories } from "../../services/siteSettingsService";
import { useAuth } from "../../context/AuthContext";
import { compressProductImage, formatImageBytes } from "../../utils/productImageUtils";
import { PageHeader, SectionCard } from "../../components/crm/CrmUI";
import { useApprovalResource } from "../../hooks/useApprovalResource";
import { createWriteRequestIdentity } from "../../services/writeRequestIdentity";
import { settingsSnapshot, settingsPayload, settingsChanges, submitSettings, safeRasterLogo } from "../../services/storefrontSettingsApproval";
import StorefrontSettingsApprovals, { SettingsComparison } from "../../components/crm/StorefrontSettingsApprovals";
import "../../styles/storefront-settings-approval.css";

const textFields = [
  ["brand.name", "Store / company name", "TechGear"],
  ["brand.tagline", "Logo tagline", "YOUR HARDWARE STORE"],
  ["brand.logoMark", "Fallback logo text", "TG"],
  ["topBar.message", "Announcement bar message", "Store announcement"],
  ["topBar.helpLabel", "Help link label", "Help Center"],
  ["topBar.trackLabel", "Order-tracking link label", "Track Order"],
  ["contact.email", "Support email", "support@example.com"],
  ["contact.phone", "Support phone", "+91..."],
  ["contact.address", "Business address", "City, state"],
  ["contact.hours", "Support hours", "Monday–Saturday"],
  ["footer.description", "Footer company description", "Short store description"],
];

const sectionTitles = [
  ["bestSelling", "Best-selling products"], ["deals", "Deals section"], ["buildPc", "Build PC banner"],
  ["purposes", "Shop by purpose"], ["brands", "Featured brands"], ["benefits", "Why choose us"],
];

function readPath(object, path) {
  return path.split(".").reduce((value, key) => value?.[key], object);
}

function setPath(object, path, value) {
  const next = structuredClone(object);
  const keys = path.split(".");
  let current = next;
  keys.slice(0, -1).forEach((key) => { current[key] = { ...current[key] }; current = current[key]; });
  current[keys[keys.length - 1]] = value;
  return next;
}

function updateRow(rows, index, key, value) {
  return rows.map((row, rowIndex) => rowIndex === index ? { ...row, [key]: value } : row);
}

function SettingsEditor({ snapshot, initial, request, canPropose, onSubmitted }) {
  const [draft, setDraft] = useState(initial);
  const categories = useCategories();
  const [logoBusy, setLogoBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [reason, setReason] = useState("");
  const [otp, setOtp] = useState("");
  const [busy, setBusy] = useState(false);
  const identity = useRef(null), inFlight = useRef(false);
  if (identity.current === null) identity.current = createWriteRequestIdentity();
  const changed = useMemo(() => settingsChanges(initial, draft).length > 0, [initial, draft]);
  const ready = canPropose && changed && !logoBusy && !busy && reason.trim().length >= 10 && /^\d{6}$/.test(otp);

  const change = (path, value) => setDraft((current) => setPath(current, path, value));

  async function handleLogo(event) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file || !canPropose || busy) return;
    setLogoBusy(true); setError(""); setNotice("");
    try {
      const logoImage = await compressProductImage(file);
      setDraft((current) => setPath(current, "brand.logoImage", logoImage));
      setNotice(`Logo prepared (${formatImageBytes(logoImage)} compressed). Submit a proposal to request publication.`);
    } catch (err) {
      setError(err.message || "Could not process logo image.");
    } finally { setLogoBusy(false); }
  }

  async function save(event) {
    event.preventDefault();
    if (!ready || inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(""); setNotice("");
    try {
      if (!String(draft.brand.name || "").trim()) throw new Error("Store name is required.");
      if (draft.contact.email && !/^\S+@\S+\.\S+$/.test(draft.contact.email)) throw new Error("Enter a valid support email address.");
      const payload = settingsPayload(snapshot, draft);
      const key = identity.current.keyFor("publish", [payload, reason.trim()]);
      const row = await submitSettings(request, payload, reason, otp, key);
      identity.current.clear();
      onSubmitted(row);
    } catch (err) { setError(err.message || "Could not submit settings proposal."); }
    finally { setOtp(""); setBusy(false); inFlight.current = false; }
  }

  function updatePurpose(index, key, value) {
    setDraft((current) => setPath(current, "homepage.purposes", updateRow(current.homepage.purposes, index, key, value)));
  }
  function updateBenefit(index, key, value) {
    setDraft((current) => setPath(current, "homepage.benefits", updateRow(current.homepage.benefits, index, key, value)));
  }

  return (
    <div className="sf-settings-editor">
      {notice && <div className="crm-success-banner" role="status">{notice}</div>}
      {error && <div className="crm-error-banner" role="alert">{error}</div>}
      <form className="crm-form crm-storefront-settings-form" onSubmit={save}>
        <fieldset className="sf-editor-fieldset" disabled={!canPropose || busy}>
        <SectionCard title="Store identity" subtitle="The logo and text here are reused by the storefront header, checkout and footer.">
          <div className="crm-store-identity-preview">
            {safeRasterLogo(draft.brand.logoImage) ? <img src={draft.brand.logoImage} alt="Current store logo"/> : <span>{draft.brand.logoMark || "TG"}</span>}
            <div><strong>{draft.brand.name || "Your store"}</strong><small>{draft.brand.tagline}</small></div>
          </div>
          <div className="crm-store-logo-upload">
            <label className="crm-image-upload-button"><ImageIcon size={16}/><span>{logoBusy ? "Optimizing logo…" : "Upload logo image"}<input type="file" accept="image/jpeg,image/png,image/webp" disabled={logoBusy} onChange={handleLogo}/></span></label>
            {draft.brand.logoImage && <button className="crm-button crm-button-secondary crm-button-small" type="button" onClick={() => change("brand.logoImage", "")}><Trash2 size={13}/> Remove logo</button>}
            <small>JPG, PNG or WebP. Compressed in your browser; the new image is not published until final approval.</small>
          </div>
          <div className="crm-form-grid">
            {textFields.slice(0, 6).map(([path, label, placeholder]) => <label className="crm-form-field" key={path}><span>{label}</span><input value={readPath(draft, path) || ""} maxLength={path === "brand.name" ? 70 : 160} onChange={(event) => change(path, event.target.value)} placeholder={placeholder}/></label>)}
          </div>
        </SectionCard>

        <SectionCard title="Homepage sections" subtitle="Switch sections on/off and change copy. Hero and promotion banner content is managed separately in Banner Management.">
          <div className="crm-home-section-settings">
            {["hero", "promos", ...sectionTitles.map(([key]) => key)].map((key) => {
              const label = key === "hero" ? "Hero banner carousel" : key === "promos" ? "Promotional banners" : sectionTitles.find(([itemKey]) => itemKey === key)?.[1] || key;
              const section = draft.homepage.sections[key] || { enabled: true };
              return <div className="crm-home-section-setting" key={key}>
                <label className="crm-home-section-toggle"><input type="checkbox" checked={section.enabled !== false} onChange={(event) => change(`homepage.sections.${key}.enabled`, event.target.checked)}/><strong>{label}</strong></label>
                {! ["hero", "promos"].includes(key) && <div className="crm-form-grid">
                  {key !== "buildPc" && <label className="crm-form-field"><span>Section heading</span><input value={section.title || ""} onChange={(event) => change(`homepage.sections.${key}.title`, event.target.value)} /></label>}
                  {key !== "buildPc" && <label className="crm-form-field"><span>Subtitle</span><input value={section.subtitle || ""} onChange={(event) => change(`homepage.sections.${key}.subtitle`, event.target.value)} /></label>}
                  {key === "buildPc" && <>
                    <label className="crm-form-field"><span>First title line</span><input value={section.titleFirst || ""} onChange={(event) => change("homepage.sections.buildPc.titleFirst", event.target.value)}/></label>
                    <label className="crm-form-field"><span>Highlighted title</span><input value={section.titleHighlight || ""} onChange={(event) => change("homepage.sections.buildPc.titleHighlight", event.target.value)}/></label>
                    <label className="crm-form-field"><span>Eyebrow</span><input value={section.eyebrow || ""} onChange={(event) => change("homepage.sections.buildPc.eyebrow", event.target.value)}/></label>
                    <label className="crm-form-field"><span>Description</span><textarea rows={2} value={section.description || ""} onChange={(event) => change("homepage.sections.buildPc.description", event.target.value)}/></label>
                    <label className="crm-form-field"><span>Button text</span><input value={section.buttonText || ""} onChange={(event) => change("homepage.sections.buildPc.buttonText", event.target.value)}/></label>
                    <label className="crm-form-field"><span>Button destination</span><input value={section.buttonUrl || ""} onChange={(event) => change("homepage.sections.buildPc.buttonUrl", event.target.value)} placeholder="/products?category=CPUs"/></label>
                  </>}
                </div>}
              </div>;
            })}
          </div>
        </SectionCard>

        <SectionCard title="Hero benefit strip" subtitle="One customer-facing benefit per line. These labels are shown under the homepage hero banner.">
          <label className="crm-form-field"><span>Benefit labels</span><textarea rows={4} value={(draft.homepage.heroBenefits || []).join("\n")} onChange={(event) => change("homepage.heroBenefits", event.target.value.split("\n").map((item) => item.trim()).filter(Boolean).slice(0, 8))} placeholder={"Top Brands\nBest Prices\nFast Delivery"}/></label>
        </SectionCard>

        <SectionCard title="Shop by purpose cards" subtitle="Edit the homepage cards. Each category should match an active catalogue category for best results.">
          <div className="crm-settings-repeat-list">
            {draft.homepage.purposes.map((item, index) => <div className="crm-settings-repeat-item" key={item.id || index}>
              <label className="crm-form-field"><span>Card title</span><input value={item.title} onChange={(event) => updatePurpose(index, "title", event.target.value)}/></label>
              <label className="crm-form-field"><span>Description</span><input value={item.description} onChange={(event) => updatePurpose(index, "description", event.target.value)}/></label>
              <label className="crm-form-field"><span>Category target</span><select value={item.category || ""} onChange={(event) => updatePurpose(index, "category", event.target.value)}><option value="">Choose category</option>{[...categories, ...(item.category && !categories.some((category) => category.name === item.category) ? [{ id: `legacy-${item.category}`, name: item.category, active: false }] : [])].map((category) => <option key={category.id} value={category.name} disabled={!category.active}>{category.name}{category.active === false ? " (inactive)" : ""}</option>)}</select><small>Categories are managed in CRM → Categories.</small></label>
              <label className="crm-form-field"><span>Icon key</span><select value={item.icon || "package"} onChange={(event) => updatePurpose(index, "icon", event.target.value)}>{["gamepad", "briefcase", "video", "education", "tv", "package"].map((icon) => <option key={icon}>{icon}</option>)}</select></label>
              <button className="crm-button crm-button-secondary crm-button-small" type="button" onClick={() => change("homepage.purposes", draft.homepage.purposes.filter((_, rowIndex) => rowIndex !== index))}><Trash2 size={13}/> Remove card</button>
            </div>)}
            <button className="crm-button crm-button-secondary" type="button" onClick={() => change("homepage.purposes", [...draft.homepage.purposes, { id: `purpose-${globalThis.crypto.randomUUID()}`, title: "New purpose", description: "Describe who this is for", category: "Laptops", icon: "package" }])}>Add purpose card</button>
          </div>
        </SectionCard>

        <SectionCard title="Store benefits" subtitle="Edit the trust/benefit cards displayed near the bottom of the homepage.">
          <div className="crm-settings-repeat-list">
            {draft.homepage.benefits.map((item, index) => <div className="crm-settings-repeat-item" key={item.id || index}>
              <label className="crm-form-field"><span>Title</span><input value={item.title} onChange={(event) => updateBenefit(index, "title", event.target.value)}/></label>
              <label className="crm-form-field"><span>Description</span><input value={item.description} onChange={(event) => updateBenefit(index, "description", event.target.value)}/></label>
              <label className="crm-form-field"><span>Icon key</span><select value={item.icon || "package"} onChange={(event) => updateBenefit(index, "icon", event.target.value)}>{["shield", "truck", "credit-card", "return", "support", "package"].map((icon) => <option key={icon}>{icon}</option>)}</select></label>
              <button className="crm-button crm-button-secondary crm-button-small" type="button" onClick={() => change("homepage.benefits", draft.homepage.benefits.filter((_, rowIndex) => rowIndex !== index))}><Trash2 size={13}/> Remove benefit</button>
            </div>)}
            <button className="crm-button crm-button-secondary" type="button" onClick={() => change("homepage.benefits", [...draft.homepage.benefits, { id: `benefit-${globalThis.crypto.randomUUID()}`, title: "New benefit", description: "Describe the store benefit", icon: "package" }])}>Add benefit</button>
          </div>
        </SectionCard>

        <SectionCard title="Contact and footer details" subtitle="These details feed the storefront footer, Contact Us page and reusable brand elements.">
          <div className="crm-form-grid">
            {textFields.slice(6).map(([path, label, placeholder]) => <label className="crm-form-field" key={path}><span>{label}</span>{path === "footer.description" || path === "contact.address" ? <textarea rows={3} value={readPath(draft, path) || ""} onChange={(event) => change(path, event.target.value)} placeholder={placeholder}/> : <input value={readPath(draft, path) || ""} onChange={(event) => change(path, event.target.value)} placeholder={placeholder}/>}</label>)}
          </div>
          <p className="crm-settings-footnote">Essential footer pages (About, Contact, FAQs, Shipping, Returns, Privacy and Terms) are included. Review the policy wording before any production launch.</p>
        </SectionCard>

        <SectionCard title="Footer page links" subtitle="Choose which essential information pages appear in the customer website footer. Page routes remain standard and reusable.">
          <div className="crm-footer-link-settings">
            {DEFAULT_FOOTER_LINKS.map((defaultLink) => {
              const links = Array.isArray(draft.footer?.links) ? draft.footer.links : DEFAULT_FOOTER_LINKS;
              const current = links.find((link) => link.path === defaultLink.path);
              const enabled = Boolean(current);
              return <div className="crm-footer-link-setting" key={defaultLink.path}>
                <label className="crm-home-section-toggle"><input type="checkbox" checked={enabled} onChange={(event) => {
                  const nextLinks = event.target.checked
                    ? [...links.filter((link) => link.path !== defaultLink.path), { ...defaultLink }]
                    : links.filter((link) => link.path !== defaultLink.path);
                  change("footer.links", nextLinks);
                }}/><strong>{defaultLink.label}</strong></label>
                <label className="crm-form-field"><span>Displayed label</span><input disabled={!enabled} value={current?.label || defaultLink.label} maxLength={60} onChange={(event) => change("footer.links", links.map((link) => link.path === defaultLink.path ? { ...link, label: event.target.value } : link))}/></label>
                <code>{defaultLink.path}</code>
              </div>;
            })}
          </div>
        </SectionCard>

        </fieldset>
        {canPropose && <SectionCard title="Review draft and request publication" subtitle="Changes become visible only after independent review and final approval.">
          <div className="sf-approval-body">
            <SettingsComparison before={snapshot.settings} after={draft}/>
            <label className="crm-form-field">Reason / evidence<textarea required minLength={10} maxLength={500} rows={3} disabled={busy} value={reason} onChange={e=>setReason(e.target.value)}/></label>
            <label className="crm-form-field">Fresh authenticator code<input required type="password" inputMode="numeric" autoComplete="one-time-code" maxLength={6} disabled={busy} value={otp} onChange={e=>setOtp(e.target.value.replace(/\D/g,''))}/></label>
            {!changed?<small>Change at least one published setting.</small>:reason.trim().length<10?<small>Enter a reason of at least 10 characters.</small>:otp.length!==6?<small>Enter the six-digit authenticator code.</small>:logoBusy?<small>Wait for logo compression to finish.</small>:null}
            <div className="crm-form-actions"><button className="crm-button crm-button-primary" type="submit" disabled={!ready}><Save size={15}/>{busy?"Submitting…":"Submit for review"}</button></div>
          </div>
        </SectionCard>}
      </form>
    </div>
  );
}

function SettingsWorkspace({request}) {
  const [tab,setTab]=useState('published'), [reload,setReload]=useState(0), [notice,setNotice]=useState('');
  const key=useMemo(()=>({enabled:true,args:[request],scope:[request,reload]}),[request,reload]);
  const {data:snapshot,error}=useApprovalResource(settingsSnapshot,key);
  const editor=useMemo(()=>{if(!snapshot)return null;try{return {initial:mergePublishedSettings(snapshot.settings)}}catch(err){return {error:err.message||'Existing settings need migration.'}}},[snapshot]);
  const canPropose=snapshot?.enabled===true&&snapshot.stage==='MAKER'&&siteSettingsApiMode;
  const canDecide=snapshot?.enabled===true&&!!snapshot.stage&&siteSettingsApiMode;
  return <div className="crm-page sf-settings-page">
    <PageHeader title="Storefront Settings" description="Brand identity, homepage sections, contact information and footer links. Only approved settings are published." action={<button className="crm-button crm-button-secondary" onClick={()=>{setTab('published');setNotice('');setReload(v=>v+1);}}><Settings2 size={16}/> Refresh published</button>}/>
    {error&&<div className="crm-error-banner" role="alert">{error}</div>}
    {notice&&<div className="crm-success-banner" role="status">{notice}</div>}
    {!snapshot&&!error&&<p>Loading settings and authority…</p>}
    {snapshot&&<>
      <div className="sf-approval-tabs">
        <button className="crm-button crm-button-secondary" aria-pressed={tab==='published'} onClick={()=>setTab('published')}>Published settings</button>
        {canPropose&&<button className="crm-button crm-button-secondary" aria-pressed={tab==='draft'} onClick={()=>setTab('draft')}>Prepare proposal</button>}
        {canDecide&&<button className="crm-button crm-button-secondary" aria-pressed={tab==='approvals'} onClick={()=>setTab('approvals')}>Approvals · {snapshot.stage}</button>}
        <button className="crm-button crm-button-secondary" aria-pressed={tab==='history'} onClick={()=>setTab('history')}>Publication history</button>
      </div>
      {!siteSettingsApiMode&&<div className="crm-error-banner">Storefront settings require Django API mode. Set VITE_CRM_STOREFRONT_SETTINGS_MODE=api and restart Vite.</div>}
      {!snapshot.enabled&&<div className="crm-error-banner">Publication policy is unavailable. Settings are read-only.</div>}
      {tab==='approvals'&&canDecide?<StorefrontSettingsApprovals stage={snapshot.stage} request={request} onPublished={()=>{setNotice('Settings published. Refresh the customer storefront to verify the changes.');setTab('published');setReload(v=>v+1);}}/>:tab==='history'?<StorefrontSettingsApprovals key="history" request={request} history/>:editor?.error?<div className="crm-error-banner" role="alert">{editor.error}</div>:<SettingsEditor initial={editor.initial} key={`${reload}:${tab}:${snapshot.fingerprint}`} snapshot={snapshot} request={request} canPropose={tab==='draft'&&canPropose} onSubmitted={row=>{setNotice(`Proposal #${row.id} submitted for independent review. No settings published.`);setTab('approvals');}}/>}
    </>}
  </div>;
}
export default function StorefrontSettings() {
  const {user,authenticatedRequest}=useAuth();
  return <SettingsWorkspace key={`${user?.id}:${user?.organizationId}:${user?.email}`} request={authenticatedRequest}/>;
}
