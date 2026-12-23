// Manual retention purge Edge Function (R02):
// Executes purge_expired_retention_data() in Postgres (dry_run = true by default),
// and only when dry_run is explicitly false removes returned Storage files,
// orphaned >24h abandoned staging uploads, and expired auth.users records.

import { createClient } from "https://esm.sh/@supabase/supabase-js@2.49.4";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-purge-secret",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...corsHeaders, "Content-Type": "application/json" },
  });
}

function timingSafeEqual(a: string, b: string): boolean {
  if (!a || !b || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

Deno.serve(async (req: Request): Promise<Response> => {
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: corsHeaders });
  }
  if (req.method !== "POST") {
    return json({ error: "Method not allowed" }, 405);
  }

  const supabaseUrl = Deno.env.get("SUPABASE_URL") ?? "";
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
  const purgeSecret = Deno.env.get("RETENTION_PURGE_SECRET") ?? "";
  if (!supabaseUrl || !serviceKey) {
    return json({ error: "Missing Supabase environment configuration" }, 500);
  }

  const authHeader = (req.headers.get("authorization") ?? "").replace(/^Bearer\s+/i, "").trim();
  const headerSecret = (req.headers.get("x-purge-secret") ?? "").trim();
  const authorized =
    (purgeSecret && (timingSafeEqual(headerSecret, purgeSecret) || timingSafeEqual(authHeader, purgeSecret))) ||
    timingSafeEqual(authHeader, serviceKey);

  if (!authorized) {
    return json({ error: "Unauthorized retention purge trigger" }, 401);
  }

  let body: { dry_run?: boolean } = {};
  try {
    const txt = await req.text();
    if (txt.trim()) {
      body = JSON.parse(txt) as { dry_run?: boolean };
    }
  } catch {
    return json({ error: "Invalid JSON request body" }, 400);
  }
  // Safe default: dry-run unless caller explicitly passes {"dry_run": false}
  const dryRun = body.dry_run !== false;

  const adminClient = createClient(supabaseUrl, serviceKey, {
    auth: { persistSession: false, autoRefreshToken: false },
  });

  const { data: purgeRes, error: rpcErr } = await adminClient.rpc("purge_expired_retention_data", {
    p_now: new Date().toISOString(),
    p_dry_run: dryRun,
  });
  if (rpcErr) {
    return json({ error: rpcErr.message }, 500);
  }

  const result = (purgeRes ?? {}) as {
    dry_run?: boolean;
    purged_vacated_count?: number;
    purged_deleted_count?: number;
    purged_lockouts_count?: number;
    purged_handoffs_count?: number;
    purged_ip_limits_count?: number;
    purged_abandoned_uploads_count?: number;
    purged_doc_paths?: string[];
    abandoned_upload_paths?: string[];
    purged_auth_user_ids?: string[];
  };

  const docPaths = Array.isArray(result.purged_doc_paths)
    ? result.purged_doc_paths.filter((p) => typeof p === "string" && p.length > 0)
    : [];
  const authIds = Array.isArray(result.purged_auth_user_ids)
    ? result.purged_auth_user_ids.filter((u) => typeof u === "string" && u.length > 0)
    : [];

  // The database returns every file and login still waiting to be deleted,
  // including failures from earlier runs, then checks what is really gone.
  let pending = { files_pending: 0, logins_pending: 0 };
  const errors: string[] = [];
  if (!dryRun) {
    for (let i = 0; i < docPaths.length; i += 100) {
      const { error } = await adminClient.storage.from("tenant-docs").remove(docPaths.slice(i, i + 100));
      if (error) errors.push(error.message);
    }
    for (const uid of authIds) {
      const { error } = await adminClient.auth.admin.deleteUser(uid);
      if (error) errors.push(error.message);
    }
    const { data, error } = await adminClient.rpc("confirm_retention_deletions", {
      p_error: errors.length ? errors.join("; ").slice(0, 500) : null,
    });
    if (error) return json({ error: error.message }, 500);
    pending = data as typeof pending;
  }
  const complete = pending.files_pending === 0 && pending.logins_pending === 0;

  // A non-200 status makes the manual workflow fail visibly when deletions remain.
  return json({ ok: complete, dry_run: dryRun, ...result, ...pending }, complete ? 200 : 502);
});
