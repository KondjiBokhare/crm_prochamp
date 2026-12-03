// Keep one request ID for the same unsent/uncertain operation; never include OTPs.
export function createWriteRequestIdentity(makeKey = () => globalThis.crypto.randomUUID()) {
  let current = null;
  return {
    keyFor(operation, payload) {
      const fingerprint = JSON.stringify([operation, payload]);
      if (!current || current.fingerprint !== fingerprint) {
        current = {fingerprint, key: makeKey()};
      }
      return current.key;
    },
    clear() { current = null; },
  };
}
