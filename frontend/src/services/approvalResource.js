// Snapshots belong to one exact request identity, not just an endpoint or page.
const emptySnapshot = Object.freeze({ data: null, error: "" });

export function visibleApprovalResource(snapshot, key) {
  return key.enabled && snapshot?.key === key ? snapshot : emptySnapshot;
}

// Ignore completions from a superseded or unmounted effect. This cancels publication,
// not the underlying HTTP request, which may already have reached the server.
export function startApprovalResource(loader, key, publish, fallback = "Request unavailable.") {
  let active = true;
  if (key.enabled) {
    Promise.resolve().then(() => active ? loader(...key.args) : undefined).then(
      data => { if (active) publish({ key, data, error: "" }); },
      error => { if (active) publish({ key, data: null, error: error?.message || fallback }); }
    );
  }
  return () => { active = false; };
}
