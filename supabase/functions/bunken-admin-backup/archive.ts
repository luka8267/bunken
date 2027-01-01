import { Buffer } from "node:buffer";
import { createHash, timingSafeEqual } from "node:crypto";
import { TABLES } from "./snapshot.ts";

export const PART = 8 * 1024 * 1024;
const enc = new TextEncoder();
const HEX = /^[0-9a-f]{64}$/;
export const sha = (bytes: Uint8Array | string) => createHash("sha256").update(bytes).digest("hex");

export function permitted(header: string | null, expected: string): boolean {
  if (!HEX.test(expected) || !header || !/^Bearer [0-9a-f]{64}$/.test(header)) return false;
  return timingSafeEqual(enc.encode(sha(header.slice(7))), enc.encode(expected));
}

export type Item = {
  id: string;
  name: string;
  bucket: string;
  etag: string;
  version: string;
  bytes: number | string;
};

function validate(item: Item) {
  if (
    !HEX.test(item.id) || !item.version || !item.etag || item.bucket !== "paper-pdfs" ||
    item.name.split("/").some((s) =>
      !s || s === "." || s === ".." || s.includes("\\") ||
      Array.from(s).some((c) => c.charCodeAt(0) < 32)
    ) ||
    item.bytes == null || !Number.isSafeInteger(Number(item.bytes)) || Number(item.bytes) < 0
  ) {
    throw new Error("inventory");
  }
}

export function parts(item: Item) {
  validate(item);
  const n = Number(item.bytes);
  return Array.from({ length: Math.max(1, Math.ceil(n / PART)) }, (_, i) => ({
    id: item.id + "-" + i,
    bytes: Math.min(n - i * PART, PART) + 28,
  }));
}

// Plaintext exists only inside the trusted exporter and offline restore process.
// Bind every GCM tag to its purpose and identity. Random IVs allow retrying an interrupted transfer.
export async function archive(secret: string) {
  if (!HEX.test(secret)) throw new Error("recovery configuration");
  const keyBytes = Buffer.from(secret, "hex");
  const tag = sha(keyBytes).slice(0, 16);
  const key = await crypto.subtle.importKey("raw", new Uint8Array(keyBytes), "AES-GCM", false, [
    "encrypt",
    "decrypt",
  ]);
  async function seal(id: string, data: Uint8Array<ArrayBuffer>) {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const params = {
      name: "AES-GCM",
      iv,
      additionalData: enc.encode("bunken-admin/1/" + tag + "/" + id),
    };
    const encrypted = await crypto.subtle.encrypt(params, key, data);
    const check = await crypto.subtle.decrypt(params, key, encrypted);
    if (!timingSafeEqual(data, new Uint8Array(check))) throw new Error("readback");
    const result = new Uint8Array(12 + encrypted.byteLength);
    result.set(iv);
    result.set(new Uint8Array(encrypted), 12);
    return result;
  }
  return {
    tag,
    async snapshot(raw: string) {
      const db = JSON.parse(raw);
      if (
        db.format !== 1 || !Array.isArray(db.accounts) || db.accounts.length === 0 ||
        db.buckets.length !== 1 || db.buckets[0].id !== "paper-pdfs" ||
        db.schema.tables.slice().sort().join() !== TABLES.slice().sort().join() ||
        Object.keys(db.tables).length !== TABLES.length ||
        !TABLES.every((t) => Array.isArray(db.tables[t])) ||
        !Array.isArray(db.missing) || !Array.isArray(db.objects)
      ) throw new Error("snapshot");
      const files: Item[] = db.objects;
      const chunks = files.flatMap(parts);
      if (new Set(chunks.map((c) => c.id)).size !== chunks.length) throw new Error("duplicate");
      const at = new Date(db.capturedAt).toISOString();
      const sealed = await seal("snapshot/" + at, enc.encode(raw));
      // Only aggregate health, opaque IDs, sizes and ciphertext leave the project.
      return enc.encode(JSON.stringify({
        format: 1,
        tag,
        at,
        accounts: db.accounts.length,
        tables: TABLES.length,
        rows: TABLES.reduce((n, name) => n + db.tables[name].length, 0),
        files: files.length,
        bytes: files.reduce((n, o) => n + Number(o.bytes), 0),
        missing: db.missing.length,
        chunks,
        payload: Buffer.from(sealed).toString("base64"),
      }));
    },
    async object(
      item: Item,
      index: number,
      load: (path: string, headers: Record<string, string>) => Promise<Response>,
    ) {
      const piece = parts(item)[index];
      if (!piece) throw new Error("range");
      const start = index * PART, length = piece.bytes - 28, end = start + length - 1;
      const headers: Record<string, string> = { "If-Match": item.etag, "Accept-Encoding": "identity" };
      const partial = Number(item.bytes) > PART;
      if (partial) headers.Range = "bytes=" + start + "-" + end;
      const path = item.bucket + "/" + item.name.split("/").map(encodeURIComponent).join("/");
      const response = await load(path, headers);
      if (
        response.status !== (partial ? 206 : 200) || response.headers.get("ETag") !== item.etag ||
        (partial &&
          response.headers.get("Content-Range") !== "bytes " + start + "-" + end + "/" + item.bytes) ||
        (response.headers.has("Content-Length") &&
          Number(response.headers.get("Content-Length")) !== length)
      ) {
        await response.body?.cancel();
        throw new Error("storage response");
      }
      const data = new Uint8Array(await response.arrayBuffer());
      if (data.length !== length) throw new Error("short read");
      return seal("object/" + piece.id, data);
    },
  };
}
