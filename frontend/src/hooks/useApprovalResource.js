import { useEffect, useState } from "react";
import { startApprovalResource, visibleApprovalResource } from "../services/approvalResource.js";

// The caller memoizes the key from the request function, filters, role and refresh
// generation. A changed key hides the previous result before the effect runs.
export function useApprovalResource(loader, key, onError, fallback) {
  const [snapshot, setSnapshot] = useState(null);
  useEffect(() => startApprovalResource(loader, key, result => {
    setSnapshot(result);
    if (result.error) onError?.(result.error);
  }, fallback), [loader, key, onError, fallback]);
  return visibleApprovalResource(snapshot, key);
}
