// Fill via an Edge secret or inject just the public SHA-256 fingerprint at deployment.
// An unconfigured deployment rejects all callers, including valid Supabase user sessions.
export const transferHash = Deno.env.get("BUNKEN_TRANSFER_SHA256") ?? "";
