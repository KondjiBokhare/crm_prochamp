import { useCallback, useEffect, useState } from "react";
import { RefreshCw, Search, ShieldAlert } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { getCrmProductReviews } from "../../services/storefrontCommerceApiService";
import { EmptyState, PageHeader, SectionCard, StatusBadge } from "../../components/crm/CrmUI";

import ReviewApprovalWorkspace from '../../components/crm/ReviewApprovalWorkspace';
import {reviewPolicy} from '../../services/reviewApproval';

const dateLabel = (value) => value ? new Date(value).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—";

function ProductReviews() {
  const { authenticatedRequest } = useAuth();
  const [reviews, setReviews] = useState([]);
  const [status, setStatus] = useState("PENDING");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [policy,setPolicy]=useState(null),[policyError,setPolicyError]=useState(""),[tab,setTab]=useState("records");
  useEffect(()=>{let active=true;setPolicy(null);setPolicyError("");reviewPolicy(authenticatedRequest).then(p=>{if(active)setPolicy(p)}).catch(e=>{if(active)setPolicyError(e.message)});return()=>{active=false}},[authenticatedRequest]);
  const [reloadToken, setReloadToken] = useState(0);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const result = await getCrmProductReviews(authenticatedRequest, { status, search });
      setReviews(result);
    } catch (requestError) {
      setError(requestError?.message || "Could not load product reviews.");
    } finally {
      setLoading(false);
    }
  }, [authenticatedRequest, status, search, reloadToken]);

  useEffect(() => {
    const timeoutId = window.setTimeout(refresh, search ? 250 : 0);
    return () => window.clearTimeout(timeoutId);
  }, [refresh, search]);

  return (
    <div className="crm-page">
      <PageHeader title="Product Reviews" description="Review customer-submitted ratings before publishing them to the storefront." action={<button type="button" className="crm-button crm-button-secondary crm-button-small" onClick={() => setReloadToken((value) => value + 1)}><RefreshCw size={13} /> Refresh</button>} />
      {policyError&&<div className="crm-notice crm-notice-error">{policyError}</div>}
      <div className="return-tabs"><button aria-pressed={tab==='records'} onClick={()=>setTab('records')}>Review records</button>{policy?.enabled&&policy.stage&&<button aria-pressed={tab==='approvals'} onClick={()=>setTab('approvals')}>Moderation approvals</button>}</div>
      {tab==='approvals'&&policy?.enabled&&policy.stage&&<ReviewApprovalWorkspace stage={policy.stage} request={authenticatedRequest} onApplied={()=>setReloadToken(v=>v+1)}/>}
      {error && <div className="crm-notice crm-notice-error"><ShieldAlert size={15} /> {error}</div>}
      {tab==='records'&&<SectionCard title="Review queue" subtitle="Only approved reviews are visible. Use moderation approvals for publication or policy-based removal.">
        <div className="crm-toolbar">
          <label className="crm-search-field"><Search size={15} /><input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search product, reviewer or text…" /></label>
          <label className="crm-filter-field"><span>Status</span><select value={status} onChange={(event) => setStatus(event.target.value)}><option value="PENDING">Pending</option><option value="APPROVED">Approved</option><option value="REJECTED">Rejected</option><option value="ALL">All reviews</option></select></label>
          <span className="crm-result-count">{reviews.length} review{reviews.length === 1 ? "" : "s"}</span>
        </div>
        {loading ? <div className="crm-loading">Loading reviews…</div> : reviews.length === 0 ? <EmptyState title="No reviews in this queue" message="Try a different status or check again after a customer submits a review." /> : (
          <div className="crm-table-wrap">
            <table className="crm-table">
              <thead><tr><th>Product</th><th>Reviewer</th><th>Rating</th><th>Review</th><th>Status</th><th>Submitted</th></tr></thead>
              <tbody>{reviews.map((review) => (
                <tr key={review.id}>
                  <td><strong>{review.product_name}</strong><small>Product ID: {review.product_id}</small></td>
                  <td>{review.reviewerName}</td>
                  <td>{review.rating}/5</td>
                  <td><strong>{review.title}</strong><small className="crm-review-comment">{review.comment}</small>{review.verifiedPurchase && <small>Verified purchase</small>}</td>
                  <td><StatusBadge status={review.status} /></td>
                  <td>{dateLabel(review.createdAt)}</td>

                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </SectionCard>}
    </div>
  );
}

export default ProductReviews;
