/**
 * Paperclip document vault.
 *
 * Stores accounting documents in R2, keeps searchable metadata in D1, and
 * issues short-lived HMAC-signed download URLs. Upload/list/delete endpoints
 * require a bearer token. The Worker never exposes the bucket directly.
 *
 * Required secrets:
 *   API_TOKEN       Bearer token for the management API
 *   SIGNING_SECRET  HMAC secret for download URLs
 *
 * Optional vars:
 *   ASSET_TTL_SECONDS  Signed URL lifetime (default 3600, max 86400)
 *   MAX_UPLOAD_BYTES   Upload limit (default 26214400, max 104857600)
 */

export interface Env {
  ASSETS: R2Bucket;
  DB: D1Database;
  API_TOKEN: string;
  SIGNING_SECRET: string;
  ASSET_TTL_SECONDS?: string;
  MAX_UPLOAD_BYTES?: string;
}

const DEFAULT_TTL_SECONDS = 3600;
const MAX_TTL_SECONDS = 86400;
const DEFAULT_MAX_UPLOAD_BYTES = 25 * 1024 * 1024;
const HARD_MAX_UPLOAD_BYTES = 100 * 1024 * 1024;
const ALLOWED_TYPES = new Set(["application/pdf", "image/png", "image/jpeg"]);

class HttpError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "HttpError";
  }
}

function json(data: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(data), {
    ...init,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "X-Content-Type-Options": "nosniff",
      ...(init.headers ?? {}),
    },
  });
}

function errorResponse(error: unknown): Response {
  if (error instanceof HttpError) {
    return json({ error: error.message }, { status: error.status });
  }
  console.error("Unhandled Paperclip error", error);
  return json({ error: "Internal server error" }, { status: 500 });
}

function envInt(value: string | undefined, fallback: number, max: number): number {
  const parsed = Number.parseInt(value ?? "", 10);
  if (!Number.isFinite(parsed) || parsed <= 0) return fallback;
  return Math.min(parsed, max);
}

function bearerToken(request: Request): string | null {
  const value = request.headers.get("Authorization") ?? "";
  const match = /^Bearer\s+(.+)$/i.exec(value);
  return match ? match[1].trim() : null;
}

function constantTimeEqual(a: string, b: string): boolean {
  const encoder = new TextEncoder();
  const left = encoder.encode(a);
  const right = encoder.encode(b);
  let diff = left.length ^ right.length;
  const length = Math.max(left.length, right.length);
  for (let index = 0; index < length; index += 1) {
    diff |= (left[index] ?? 0) ^ (right[index] ?? 0);
  }
  return diff === 0;
}

function requireAuth(request: Request, env: Env): void {
  if (!env.API_TOKEN) {
    throw new HttpError(500, "API_TOKEN secret is not configured");
  }
  const token = bearerToken(request);
  if (!token || !constantTimeEqual(token, env.API_TOKEN)) {
    throw new HttpError(401, "Unauthorized");
  }
}

function base64Url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function signValue(value: string, secret: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const signature = await crypto.subtle.sign(
    "HMAC",
    key,
    new TextEncoder().encode(value),
  );
  return base64Url(new Uint8Array(signature));
}

async function verifySignature(value: string, signature: string, secret: string): Promise<boolean> {
  const expected = await signValue(value, secret);
  return constantTimeEqual(signature, expected);
}

function decodeKey(raw: string): string {
  let key: string;
  try {
    key = decodeURIComponent(raw);
  } catch {
    throw new HttpError(400, "Invalid asset key");
  }
  if (
    !key ||
    key.length > 300 ||
    key.startsWith("/") ||
    key.split("/").some((part) => !part || part === "." || part === "..")
  ) {
    throw new HttpError(400, "Invalid asset key");
  }
  return key;
}

function sanitizeSegment(value: string, fallback: string, maxLength: number): string {
  const cleaned = value
    .replace(/\\/g, "/")
    .split("/")
    .pop()
    ?.replace(/[^\w.\- ]+/g, "_")
    .replace(/^\.+/, "")
    .trim();
  return (cleaned || fallback).slice(0, maxLength);
}

function signedUrl(
  origin: string,
  key: string,
  expiresAt: number,
  signature: string,
): string {
  const query = new URLSearchParams({ exp: String(expiresAt), sig: signature });
  return `${origin}/download/${encodeURIComponent(key)}?${query.toString()}`;
}

async function handleUpload(request: Request, env: Env, origin: string): Promise<Response> {
  const maxBytes = envInt(env.MAX_UPLOAD_BYTES, DEFAULT_MAX_UPLOAD_BYTES, HARD_MAX_UPLOAD_BYTES);
  const form = await request.formData();
  const file = form.get("file");
  if (!(file instanceof File)) {
    throw new HttpError(400, "Multipart field 'file' is required");
  }
  if (file.size === 0) {
    throw new HttpError(400, "File is empty");
  }
  if (file.size > maxBytes) {
    throw new HttpError(413, "File exceeds the upload limit");
  }

  const contentType = file.type || "application/octet-stream";
  if (!ALLOWED_TYPES.has(contentType)) {
    throw new HttpError(415, "Only PDF, PNG, and JPEG files are accepted");
  }

  const bidRaw = form.get("bid_id");
  const bidId = sanitizeSegment(typeof bidRaw === "string" ? bidRaw : "", "unassigned", 64);
  const safeName = sanitizeSegment(file.name, "document.pdf", 120);
  const key = `${bidId}/${crypto.randomUUID().slice(0, 8)}_${safeName}`;

  await env.ASSETS.put(key, file.stream(), {
    httpMetadata: { contentType },
    customMetadata: { bid_id: bidId, original_name: file.name },
  });

  try {
    await env.DB.prepare(
      "INSERT INTO assets (key, bid_id, original_name, content_type, size, uploaded_at) VALUES (?, ?, ?, ?, ?, ?)",
    )
      .bind(key, bidId, file.name, contentType, file.size, new Date().toISOString())
      .run();
  } catch (error) {
    await env.ASSETS.delete(key);
    throw error;
  }

  return json(
    {
      key,
      bid_id: bidId,
      original_name: file.name,
      content_type: contentType,
      size: file.size,
    },
    { status: 201 },
  );
}

async function listAssets(requestUrl: URL, env: Env): Promise<Response> {
  const bidId = requestUrl.searchParams.get("bid_id");
  const limit = Math.min(
    Math.max(Number.parseInt(requestUrl.searchParams.get("limit") ?? "100", 10) || 100, 1),
    500,
  );

  const query = bidId
    ? env.DB.prepare(
        "SELECT key, bid_id, original_name, content_type, size, uploaded_at FROM assets WHERE bid_id = ? ORDER BY uploaded_at DESC LIMIT ?",
      ).bind(bidId, limit)
    : env.DB.prepare(
        "SELECT key, bid_id, original_name, content_type, size, uploaded_at FROM assets ORDER BY uploaded_at DESC LIMIT ?",
      ).bind(limit);

  const result = await query.all();
  return json({ assets: result.results ?? [] });
}

async function createDownloadLink(
  env: Env,
  key: string,
  origin: string,
): Promise<Response> {
  const asset = await env.DB.prepare("SELECT key FROM assets WHERE key = ?").bind(key).first();
  if (!asset) {
    throw new HttpError(404, "Asset not found");
  }
  if (!env.SIGNING_SECRET) {
    throw new HttpError(500, "SIGNING_SECRET secret is not configured");
  }

  const ttl = envInt(env.ASSET_TTL_SECONDS, DEFAULT_TTL_SECONDS, MAX_TTL_SECONDS);
  const expiresAt = Math.floor(Date.now() / 1000) + ttl;
  const signature = await signValue(`${key}:${expiresAt}`, env.SIGNING_SECRET);
  return json({
    key,
    url: signedUrl(origin, key, expiresAt, signature),
    expiresAt: new Date(expiresAt * 1000).toISOString(),
    expiresIn: ttl,
  });
}

async function deleteAsset(env: Env, key: string): Promise<Response> {
  const existing = await env.DB.prepare("SELECT key FROM assets WHERE key = ?").bind(key).first();
  if (!existing) {
    throw new HttpError(404, "Asset not found");
  }
  await env.ASSETS.delete(key);
  await env.DB.prepare("DELETE FROM assets WHERE key = ?").bind(key).run();
  return json({ deleted: true, key });
}

async function downloadAsset(
  requestUrl: URL,
  env: Env,
  key: string,
): Promise<Response> {
  if (!env.SIGNING_SECRET) {
    throw new HttpError(500, "SIGNING_SECRET secret is not configured");
  }

  const expiresAt = Number.parseInt(requestUrl.searchParams.get("exp") ?? "", 10);
  const signature = requestUrl.searchParams.get("sig") ?? "";
  const now = Math.floor(Date.now() / 1000);
  const maxTtl = envInt(env.ASSET_TTL_SECONDS, DEFAULT_TTL_SECONDS, MAX_TTL_SECONDS);

  if (
    !Number.isFinite(expiresAt) ||
    !signature ||
    expiresAt <= now ||
    expiresAt > now + maxTtl + 60
  ) {
    throw new HttpError(403, "Download link is invalid or expired");
  }
  if (!(await verifySignature(`${key}:${expiresAt}`, signature, env.SIGNING_SECRET))) {
    throw new HttpError(403, "Download link is invalid or expired");
  }

  const object = await env.ASSETS.get(key);
  if (!object) {
    throw new HttpError(404, "Asset not found");
  }

  const contentType = object.httpMetadata?.contentType ?? "application/octet-stream";
  const originalName =
    object.customMetadata?.original_name ?? key.split("/").pop() ?? "document";
  const headers = new Headers({
    "Content-Type": contentType,
    "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(originalName)}`,
    "Cache-Control": "private, max-age=0, no-store",
    "X-Content-Type-Options": "nosniff",
  });
  return new Response(object.body, { headers });
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    try {
      const url = new URL(request.url);
      const { pathname } = url;
      const origin = url.origin;
      const method = request.method.toUpperCase();

      if (method === "GET" && pathname === "/health") {
        return json({ ok: true });
      }

      if (method === "GET" && pathname.startsWith("/download/")) {
        const key = decodeKey(pathname.slice("/download/".length));
        return await downloadAsset(url, env, key);
      }

      if (pathname === "/assets" || pathname === "/assets/") {
        requireAuth(request, env);
        if (method === "GET") return await listAssets(url, env);
        if (method === "POST") return await handleUpload(request, env, origin);
        throw new HttpError(405, "Method not allowed");
      }

      if (pathname.startsWith("/assets/")) {
        requireAuth(request, env);
        const key = decodeKey(pathname.slice("/assets/".length));
        if (method === "GET") {
          return await createDownloadLink(env, key, origin);
        }
        if (method === "DELETE") {
          return await deleteAsset(env, key);
        }
        throw new HttpError(405, "Method not allowed");
      }

      throw new HttpError(404, "Not found");
    } catch (error) {
      return errorResponse(error);
    }
  },
};
