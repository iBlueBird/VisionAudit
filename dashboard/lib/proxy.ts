/** Server-only helpers: this module is imported only by the route handler and tests. */
const REQUEST_LIMIT = 64 * 1024;
const RESPONSE_LIMIT = 2 * 1024 * 1024;
const BODY_TIMEOUT_MS = 30_000;
class BodyTimeout extends Error {}
const ID = /^[a-f0-9]{32}$/;
const QUERY_KEYS = new Set(["table", "offset", "limit", "q", "filter_column", "filter_value"]);

export function proxyTarget(segments: string[], method: string, query: URLSearchParams): string | null {
  let path: string | null = null;
  if (method === "GET" && segments.length === 1 && segments[0] === "capabilities") path = "capabilities";
  if (method === "POST" && segments.length === 1 && segments[0] === "audits") path = "audits";
  if (method === "GET" && segments[0] === "audits" && ID.test(segments[1] || "")) {
    if (segments.length === 2) path = segments.join("/");
    if (segments.length === 3 && ["results", "findings"].includes(segments[2])) path = segments.join("/");
  }
  if (!path) return null;
  if (query.size && !path.endsWith("/findings")) return null;
  for (const key of query.keys()) if (!QUERY_KEYS.has(key) || query.getAll(key).length !== 1) return null;
  if (query.toString().length > 2048) return null;
  return "/api/v1/" + path + (query.size ? "?" + query.toString() : "");
}
export function backendConfig(env: Record<string, string | undefined>) {
  const backend = new URL(env.VISIONAUDIT_BACKEND_URL || "http://127.0.0.1:8000");
  const token = env.VISIONAUDIT_TOKEN || "";
  const port = Number(env.VISIONAUDIT_DASHBOARD_PORT || "3000");
  if (backend.protocol !== "http:" || backend.hostname !== "127.0.0.1" ||
      backend.username || backend.password || backend.pathname !== "/" || backend.search || backend.hash ||
      !backend.port || !/^[!-~]{24,256}$/.test(token) || !Number.isInteger(port) || port < 1024 || port > 65535) {
    throw new Error("Invalid local server configuration");
  }
  return {backend: backend.origin, token, port};
}
export function localRequest(request: Request, port: number): boolean {
  const host = request.headers.get("host");
  const hosts = ["127.0.0.1:" + port, "localhost:" + port];
  if (!host || !hosts.includes(host.toLowerCase())) return false;
  const origin = request.headers.get("origin");
  if (origin && origin !== "http://" + host.toLowerCase()) return false;
  if (request.method === "POST" && !origin) return false;
  const site = request.headers.get("sec-fetch-site");
  return !site || ["same-origin", "none"].includes(site);
}
export async function limitedBody(stream: ReadableStream<Uint8Array> | null, limit: number, timeoutMs = BODY_TIMEOUT_MS) {
  if (!stream) return new Uint8Array(0);
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new BodyTimeout("body read timeout")), timeoutMs);
  });
  try {
    for (;;) {
      const {done, value} = await Promise.race([reader.read(), deadline]);
      if (done) break;
      size += value.byteLength;
      if (size > limit) throw new RangeError("body limit");
      chunks.push(value);
    }
  } catch (error) {
    void reader.cancel().catch(() => {});
    throw error;
  } finally {
    if (timer) clearTimeout(timer);
    reader.releaseLock();
  }
  const body = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) { body.set(chunk, offset); offset += chunk.byteLength; }
  return body;
}
function failure(status: number) {
  return Response.json({detail: "Local API request failed."}, {status, headers: {"Cache-Control": "no-store"}});
}
export async function proxy(request: Request, segments: string[], env: Record<string, string | undefined> = process.env, fetcher = fetch): Promise<Response> {
  let settings;
  try { settings = backendConfig(env); } catch { return failure(503); }
  if (!localRequest(request, settings.port)) return failure(403);
  const target = proxyTarget(segments, request.method, new URL(request.url).searchParams);
  if (!target) return failure(404);
  let body: Uint8Array<ArrayBuffer> | undefined;
  if (request.method === "POST") {
    if (request.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/json") return failure(422);
    const length = request.headers.get("content-length");
    if (length !== null) {
      if (!/^\d+$/.test(length)) return failure(400);
      if (Number(length) > REQUEST_LIMIT) return failure(413);
    }
    try { body = await limitedBody(request.body, REQUEST_LIMIT); }
    catch (error) { return failure(error instanceof BodyTimeout ? 408 : 413); }
  }
  try {
    const result = await fetcher(settings.backend + target, {
      method: request.method, headers: {Authorization: "Bearer " + settings.token,
        ...(body ? {"Content-Type": "application/json"} : {})}, body, cache: "no-store",
      redirect: "error", signal: AbortSignal.any([request.signal, AbortSignal.timeout(15000)]),
    });
    if (!result.ok) {
      void result.body?.cancel().catch(() => {});
      return failure([400,401,403,404,408,409,413,422,429,503].includes(result.status) ? result.status : 502);
    }
    if (result.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/json") {
      void result.body?.cancel().catch(() => {});
      return failure(502);
    }
    const response = await limitedBody(result.body, RESPONSE_LIMIT);
    return new Response(response, {status: result.status, headers: {"Content-Type": "application/json",
      "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}});
  } catch { return failure(502); }
}
