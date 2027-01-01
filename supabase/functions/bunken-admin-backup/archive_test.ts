import assert from "node:assert/strict";
import { Buffer } from "node:buffer";
import { archive, PART, parts, permitted, sha } from "./archive.ts";
import { TABLES } from "./snapshot.ts";

const secret = "42".repeat(32);
const sample = {
  id: "b".repeat(64),
  bucket: "paper-pdfs",
  name: "user/研究 資料.pdf",
  version: "v1",
  bytes: 6,
  etag: '"demo"',
};

function library() {
  return {
    format: 1,
    capturedAt: "2027-01-01T20:00:00+09:00",
    accounts: [{ id: "user", email: "private@example.org" }, { id: "other" }],
    schema: { tables: TABLES.slice() },
    buckets: [{ id: "paper-pdfs" }],
    tables: Object.fromEntries(TABLES.map((name) => [name, [{ id: name, note: "sensitive" }]])),
    missing: ["user/unavailable.pdf"],
    objects: [sample],
  };
}

Deno.test("only a configured export credential grants access", () => {
  const token = "3a".repeat(32), hash = sha(token);
  for (
    const input of [
      null,
      token,
      "Bearer ",
      "Bearer " + secret,
      "Bearer " + token + "x",
      "Bearer anon.jwt.example",
      "Bearer " + hash,
    ]
  ) assert.equal(permitted(input, hash), false);
  assert.equal(permitted("Bearer " + token, ""), false);
  assert.equal(permitted("Bearer " + token, hash), true);
});

Deno.test("snapshots expose only encrypted account and table contents, authenticate purpose and preserve numeric text", async () => {
  const pack = await archive(secret);
  const raw = JSON.stringify(library()).replace('"sensitive"', "9007199254740993");
  const encoded = new TextDecoder().decode(await pack.snapshot(raw));
  for (
    const confidential of [
      "sensitive",
      "private@example.org",
      "研究",
      "unavailable",
      secret,
      "9007199254740993",
    ]
  ) {
    assert.equal(encoded.includes(confidential), false);
  }
  const out = JSON.parse(encoded);
  assert.equal(out.accounts, 2);
  assert.equal(out.rows, 16);
  assert.equal(out.missing, 1);
  assert.equal(out.files, 1);
  assert.deepEqual(out.chunks, parts(sample));
  assert.notEqual(encoded, new TextDecoder().decode(await pack.snapshot(raw)));
  const data = Uint8Array.from(Buffer.from(out.payload, "base64"));
  const key = await crypto.subtle.importKey(
    "raw",
    Uint8Array.from(Buffer.from(secret, "hex")),
    "AES-GCM",
    false,
    ["decrypt"],
  );
  const decrypt = (purpose: string) =>
    crypto.subtle.decrypt(
      {
        name: "AES-GCM",
        iv: data.slice(0, 12),
        additionalData: new TextEncoder().encode("bunken-admin/1/" + pack.tag + "/" + purpose),
      },
      key,
      data.slice(12),
    );
  assert.equal(new TextDecoder().decode(await decrypt("snapshot/" + out.at)), raw);
  await assert.rejects(decrypt("object/" + sample.id + "-0"));
  data[12] ^= 1;
  await assert.rejects(decrypt("snapshot/" + out.at));
});

Deno.test("reject missing tables, new unprotected tables, duplicates and empty database exports", async () => {
  const pack = await archive(secret);
  const bad = library();
  delete bad.tables.items;
  const added = library();
  added.schema.tables.push("future");
  for (
    const obj of [bad, added, { ...library(), accounts: [] }, {
      ...library(),
      objects: [sample, sample],
    }]
  ) {
    await assert.rejects(pack.snapshot(JSON.stringify(obj)));
  }
});

Deno.test("validate file boundaries, names, sizes and version before sending any bytes", async () => {
  const pack = await archive(secret);
  const result = await pack.object(sample, 0, (path, headers) => {
    assert.equal(path, "paper-pdfs/user/" + encodeURIComponent("研究 資料.pdf"));
    assert.equal(headers["If-Match"], sample.etag);
    return Promise.resolve(new Response("sample", { headers: { etag: sample.etag } }));
  });
  assert.equal(result.length, 34);
  for (
    const change of [{ etag: '"stale"' }, { bytes: 7 }, { version: "" }, { name: "user/../hidden" }, {
      bucket: "other",
    }]
  ) {
    await assert.rejects(
      pack.object(
        { ...sample, ...change },
        0,
        () => Promise.resolve(new Response("sample", { headers: { etag: sample.etag } })),
      ),
    );
  }
  const large = { ...sample, bytes: PART + 1 };
  assert.equal(parts(large).length, 2);
  assert.equal(parts(large)[1].bytes, 29);
  await assert.rejects(
    pack.object(large, 1, () => Promise.resolve(new Response("x", { headers: { etag: sample.etag } }))),
  );
  const last = await pack.object(large, 1, (_path, h) => {
    assert.equal(h.Range, "bytes=" + PART + "-" + PART);
    return Promise.resolve(
      new Response("x", {
        status: 206,
        headers: {
          etag: sample.etag,
          "Content-Range": "bytes " + PART + "-" + PART + "/" + large.bytes,
        },
      }),
    );
  });
  assert.equal(last.length, 29);
});
