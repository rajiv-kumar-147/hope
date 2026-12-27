const DEFAULT_TIMEOUT = 15000;

export class ApiError extends Error {
  constructor(message, { code = "request_failed", status = 0, retryable = true } = {}) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.retryable = retryable;
  }
}

export function createApiClient({ getBase, onConnection = () => {} } = {}) {
  async function request(path, options = {}) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), options.timeout || DEFAULT_TIMEOUT);
    const base = String(getBase?.() || location.origin).replace(/\/+$/, "");
    const headers = new Headers(options.headers || {});
    if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    try {
      const response = await fetch(`${base}${path}`, { ...options, headers, signal: controller.signal });
      let envelope;
      try { envelope = await response.json(); }
      catch { throw new ApiError("The server returned an unreadable response.", { status: response.status }); }
      if (!response.ok || envelope?.success === false) {
        const error = envelope?.error || {};
        throw new ApiError(error.message || `Request failed (${response.status}).`, {
          code: error.code || "request_failed", status: response.status,
          retryable: response.status === 0 || response.status >= 500,
        });
      }
      onConnection("online");
      return Object.hasOwn(envelope || {}, "data") ? envelope.data : envelope;
    } catch (error) {
      onConnection("offline");
      if (error.name === "AbortError") throw new ApiError("The request timed out. Try again.", { code: "timeout" });
      if (error instanceof ApiError) throw error;
      throw new ApiError("Hope cannot reach the API. Check the connection and try again.", { code: "offline" });
    } finally { clearTimeout(timeout); }
  }
  return {
    request,
    get: (path, options) => request(path, options),
    post: (path, body = {}, options = {}) => request(path, { ...options, method: "POST", body: JSON.stringify(body) }),
    put: (path, body = {}, options = {}) => request(path, { ...options, method: "PUT", body: JSON.stringify(body) }),
    delete: (path, options = {}) => request(path, { ...options, method: "DELETE" }),
  };
}
