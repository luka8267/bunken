import postgres from "postgres";
import { transferHash } from "./config.ts";
import { archive, permitted, sha } from "./archive.ts";
import type { Item } from "./archive.ts";
import { KEY_SQL, OBJECT_SQL, SNAPSHOT_SQL } from "./snapshot.ts";

const noStore = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" };
const reject = (status: number) => new Response(null, { status, headers: noStore });

function load(path: string, headers: Record<string, string>) {
  const url = Deno.env.get("SUPABASE_URL");
  if (!url || !/^https:\/\/[a-z0-9-]+\.supabase\.co$/.test(url)) throw new Error("project");
  const key = JSON.parse(Deno.env.get("SUPABASE_SECRET_KEYS") || "{}").default ||
    Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!key) throw new Error("storage");
  headers.apikey = key;
  if (!key.startsWith("sb_secret_")) headers.Authorization = "Bearer " + key;
  return fetch(url + "/storage/v1/object/authenticated/" + path, {
    headers,
    redirect: "error",
    signal: AbortSignal.timeout(60000),
  });
}

async function exportData(operation: string) {
  const dsn = Deno.env.get("SUPABASE_DB_URL");
  if (!dsn) throw new Error("database");
  const sql = postgres(dsn, {
    prepare: false,
    max: 1,
    connect_timeout: 10,
    idle_timeout: 2,
    onnotice: () => {},
  });
  try {
    const [row] = await sql.unsafe(KEY_SQL);
    const pack = await archive(row.recovery);
    if (operation === "snapshot") {
      const [data] = await sql.unsafe(SNAPSHOT_SQL);
      return { tag: pack.tag, body: await pack.snapshot(data.snapshot) };
    }
    // Only the database can supply a storage path. The caller sends an opaque ID and part number.
    const [id, index] = operation.split("-");
    const [item] = await sql.unsafe<Item[]>(OBJECT_SQL, [id]);
    if (!item) throw new Error("stale object");
    return { tag: pack.tag, body: await pack.object(item, Number(index), load) };
  } finally {
    await sql.end({ timeout: 1 });
  }
}

Deno.serve(async (req) => {
  if (req.method !== "POST") return reject(405);
  if (!permitted(req.headers.get("Authorization"), transferHash)) return reject(401);
  const url = new URL(req.url);
  const operation = url.pathname.split("/").pop() || "";
  if (url.search || !/^(snapshot|[a-f0-9]{64}-(0|[1-9][0-9]{0,3}))$/.test(operation)) return reject(400);
  try {
    const { tag, body } = await exportData(operation);
    return new Response(body, {
      headers: {
        ...noStore,
        "Content-Type": "application/octet-stream",
        "X-Bunken-Key": tag,
        "X-Bunken-SHA256": sha(body),
      },
    });
  } catch {
    // Vendor messages can include storage names, database credentials, query parameters or private rows.
    return reject(503);
  }
});
