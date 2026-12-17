import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import { createClient } from "jsr:@supabase/supabase-js@2";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...corsHeaders, "Content-Type": "application/json" },
  });
}

function normalizePhone(raw: unknown): string {
  const digits = String(raw ?? "").replace(/\D/g, "");
  if (digits.length === 12 && digits.startsWith("91")) {
    return digits.slice(2);
  }
  if (digits.length === 11 && digits.startsWith("0")) {
    return digits.slice(1);
  }
  return digits;
}

function isValidPhone(phone: string): boolean {
  return /^[0-9]{10}$/.test(phone);
}

function isValidPin(pin: string): boolean {
  return /^[0-9]{4}$/.test(pin);
}

function phoneToEmail(phone: string): string {
  return `${phone}@kirayasetu.in`;
}

function pinToPassword(pin: string): string {
  return `KS#${pin}#PinAuth!2026`;
}

// deno-lint-ignore no-explicit-any
async function cleanupStaleAuthUser(admin: any, email: string): Promise<void> {
  const { data: staleId } = await admin.rpc("find_stale_auth_user_by_email", { p_email: email });
  if (staleId) {
    await admin.auth.admin.deleteUser(String(staleId));
  }
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: corsHeaders });
  }
  if (req.method !== "POST") {
    return json({ error: "Method not allowed" }, 405);
  }

  const supabaseUrl = Deno.env.get("SUPABASE_URL") ?? "";
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
  const anonKey = Deno.env.get("SUPABASE_ANON_KEY") ?? "";

  if (!supabaseUrl || !serviceKey || !anonKey) {
    return json({ error: "Server configuration error" }, 500);
  }

  const admin = createClient(supabaseUrl, serviceKey, {
    auth: { autoRefreshToken: false, persistSession: false },
  });
  const pub = createClient(supabaseUrl, anonKey, {
    auth: { autoRefreshToken: false, persistSession: false },
  });

  let body: Record<string, unknown>;
  try {
    body = await req.json();
  } catch {
    return json({ error: "Invalid JSON payload" }, 400);
  }

  const action = String(body.action ?? "");

  try {
    if (action === "check_bootstrap") {
      const { data: owners, error } = await admin
        .from("owners")
        .select("id, owner_code, full_name, property_name")
        .eq("approval_status", "approved")
        .eq("is_active", true)
        .order("created_at", { ascending: true });
      if (error) return json({ error: error.message }, 500);
      return json({
        owner_exists: (owners?.length ?? 0) > 0,
        owners: owners ?? [],
      });
    }

    if (action === "check_admin_bootstrap") {
      const { count, error } = await admin
        .from("admins")
        .select("id", { count: "exact", head: true });
      if (error) return json({ error: error.message }, 500);
      return json({ admin_exists: (count ?? 0) > 0 });
    }

    if (action === "register_admin") {
      const phone = normalizePhone(body.phone);
      const pin = String(body.pin ?? "").trim();
      const fullName = String(body.full_name ?? "").trim();
      const lang = body.preferred_language === "hi" ? "hi" : "en";

      if (!fullName) return json({ error: "Full name is required" }, 400);
      if (!isValidPhone(phone)) return json({ error: "Enter a valid 10-digit mobile number" }, 400);
      if (!isValidPin(pin)) return json({ error: "PIN must be exactly 4 digits" }, 400);

      const { count, error: countErr } = await admin
        .from("admins")
        .select("id", { count: "exact", head: true });
      if (countErr) return json({ error: countErr.message }, 500);
      if ((count ?? 0) > 0) {
        return json({ error: "Admin account already exists. Please login." }, 403);
      }

      const email = phoneToEmail(phone);
      const password = pinToPassword(pin);

      const { data: created, error: createErr } = await admin.auth.admin.createUser({
        email,
        password,
        email_confirm: true,
        app_metadata: { role: "admin" },
        user_metadata: { full_name: fullName, phone },
      });
      if (createErr || !created.user) {
        return json({ error: createErr?.message ?? "Could not create admin user" }, 400);
      }

      const { data: adminRow, error: adminErr } = await admin
        .from("admins")
        .insert({
          id: created.user.id,
          full_name: fullName,
          phone,
          preferred_language: lang,
        })
        .select("*")
        .single();

      if (adminErr) {
        await admin.auth.admin.deleteUser(created.user.id);
        return json({ error: adminErr.message }, 400);
      }

      const { data: signedIn, error: signInErr } = await pub.auth.signInWithPassword({ email, password });
      if (signInErr || !signedIn.session) {
        return json({ error: signInErr?.message ?? "Admin created; please sign in." }, 400);
      }

      return json({ session: signedIn.session, role: "admin", admin: adminRow });
    }

    if (action === "register_owner") {
      const phone = normalizePhone(body.phone);
      const pin = String(body.pin ?? "").trim();
      const fullName = String(body.full_name ?? "").trim();
      const propertyName = String(body.property_name ?? "Rental Property").trim() || "Rental Property";
      const propertyAddress = String(body.property_address ?? "").trim();
      const lang = body.preferred_language === "hi" ? "hi" : "en";

      if (!fullName) return json({ error: "Full name is required" }, 400);
      if (!isValidPhone(phone)) return json({ error: "Enter a valid 10-digit mobile number" }, 400);
      if (!isValidPin(pin)) return json({ error: "PIN must be exactly 4 digits" }, 400);

      const [{ data: existingOwner }, { data: existingTenant }, { data: existingAdmin }] = await Promise.all([
        admin.from("owners").select("id").eq("phone", phone).maybeSingle(),
        admin.from("tenants").select("id").eq("phone", phone).eq("lifecycle_status", "active").maybeSingle(),
        admin.from("admins").select("id").eq("phone", phone).maybeSingle(),
      ]);

      if (existingOwner || existingTenant || existingAdmin) {
        return json(
          {
            error: "This mobile number is already registered. Please login.",
            error_hi: "यह मोबाइल नंबर पहले से पंजीकृत है। कृपया लॉग इन करें।",
          },
          409
        );
      }

      const email = phoneToEmail(phone);
      const password = pinToPassword(pin);

      await cleanupStaleAuthUser(admin, email);

      const { data: created, error: createErr } = await admin.auth.admin.createUser({
        email,
        password,
        email_confirm: true,
        app_metadata: { role: "owner" },
        user_metadata: { full_name: fullName, phone },
      });
      if (createErr || !created.user) {
        return json({ error: createErr?.message ?? "Could not create owner user" }, 400);
      }

      const { data: ownerRow, error: ownerErr } = await admin
        .from("owners")
        .insert({
          id: created.user.id,
          full_name: fullName,
          phone,
          property_name: propertyName,
          property_address: propertyAddress,
          preferred_language: lang,
          approval_status: "pending",
        })
        .select("*")
        .single();

      if (ownerErr) {
        await admin.auth.admin.deleteUser(created.user.id);
        return json({ error: ownerErr.message }, 400);
      }

      const { data: signedIn, error: signInErr } = await pub.auth.signInWithPassword({ email, password });
      if (signInErr || !signedIn.session) {
        return json({ error: signInErr?.message ?? "Account created; please sign in." }, 400);
      }

      return json({ session: signedIn.session, role: "owner", owner: ownerRow });
    }

    if (action === "register_tenant") {
      const phone = normalizePhone(body.phone);
      const pin = String(body.pin ?? "").trim();
      const fullName = String(body.full_name ?? "").trim();
      const ownerCode = String(body.owner_code ?? "").trim().toUpperCase();

      if (!fullName) return json({ error: "Full name is required" }, 400);
      if (!isValidPhone(phone)) return json({ error: "Enter a valid 10-digit mobile number" }, 400);
      if (!isValidPin(pin)) return json({ error: "PIN must be exactly 4 digits" }, 400);

      let targetOwner: { id: string; owner_code: string } | null = null;
      if (ownerCode) {
        const { data } = await admin
          .from("owners")
          .select("id, owner_code")
          .eq("owner_code", ownerCode)
          .eq("approval_status", "approved")
          .eq("is_active", true)
          .maybeSingle();
        targetOwner = data;
      } else {
        const { data } = await admin
          .from("owners")
          .select("id, owner_code")
          .eq("approval_status", "approved")
          .eq("is_active", true)
          .order("created_at", { ascending: true })
          .limit(2);
        if (data && data.length === 1) {
          targetOwner = data[0];
        } else if (data && data.length > 1) {
          return json({ error: "Please select your Owner ID (e.g. OWN-1001)" }, 400);
        }
      }

      if (!targetOwner) {
        return json(
          {
            error: "Approved owner not found. Please ask the property owner to complete registration & admin approval.",
            error_hi: "मंज़ूर मकान मालिक नहीं मिला। कृपया मकान मालिक से आईडी की पुष्टि करें।",
          },
          404
        );
      }

      const [{ data: existingOwner }, { data: existingAdmin }] = await Promise.all([
        admin.from("owners").select("id").eq("phone", phone).maybeSingle(),
        admin.from("admins").select("id").eq("phone", phone).maybeSingle(),
      ]);
      if (existingOwner || existingAdmin) {
        return json({ error: "This mobile number is already registered." }, 409);
      }

      const { data: existingTenant } = await admin
        .from("tenants")
        .select("id, auth_user_id")
        .eq("phone", phone)
        .eq("lifecycle_status", "active")
        .maybeSingle();
      if (existingTenant) {
        return json(
          {
            error: existingTenant.auth_user_id
              ? "Mobile number already registered. Please login."
              : "Owner has already added your number. Ask Owner for your 4-digit PIN to login.",
            error_hi: existingTenant.auth_user_id
              ? "यह मोबाइल नंबर पहले से पंजीकृत है। कृपया लॉग इन करें।"
              : "मकान मालिक ने आपका नंबर पहले ही जोड़ दिया है। लॉग इन के लिए उनसे 4-अंकीय पिन पूछें।",
          },
          409
        );
      }

      const email = phoneToEmail(phone);
      const password = pinToPassword(pin);

      await cleanupStaleAuthUser(admin, email);

      const { data: created, error: createErr } = await admin.auth.admin.createUser({
        email,
        password,
        email_confirm: true,
        app_metadata: { role: "tenant" },
        user_metadata: { full_name: fullName, phone, owner_id: targetOwner.id },
      });
      if (createErr || !created.user) {
        return json({ error: createErr?.message ?? "Could not register tenant" }, 400);
      }

      const { data: signedIn, error: signInErr } = await pub.auth.signInWithPassword({ email, password });
      if (signInErr || !signedIn.session) {
        return json({ error: signInErr?.message ?? "Registered; please sign in." }, 400);
      }

      return json({
        session: signedIn.session,
        role: "tenant",
        owner_id: targetOwner.id,
        owner_code: targetOwner.owner_code,
      });
    }

    if (action === "login") {
      const phone = normalizePhone(body.phone);
      const pin = String(body.pin ?? "").trim();

      if (!isValidPhone(phone)) {
        return json(
          {
            error: "Enter a valid 10-digit mobile number",
            error_hi: "कृपया सही 10 अंकों का मोबाइल नंबर दर्ज करें",
          },
          400
        );
      }
      if (!isValidPin(pin)) {
        return json(
          {
            error: "PIN must be 4 digits",
            error_hi: "पिन 4 अंकों का होना चाहिए",
          },
          400
        );
      }

      const email = phoneToEmail(phone);
      const password = pinToPassword(pin);

      const { data, error } = await pub.auth.signInWithPassword({ email, password });
      if (error || !data.session || !data.user) {
        return json(
          {
            error: "Wrong mobile number or 4-digit PIN",
            error_hi: "गलत मोबाइल नंबर या 4-अंकीय पिन",
          },
          401
        );
      }

      const role = String(data.user.app_metadata?.role ?? "tenant");
      if (role === "owner") {
        const { data: ow } = await admin.from("owners").select("is_active").eq("id", data.user.id).maybeSingle();
        if (ow && ow.is_active === false) {
          return json(
            {
              error: "Account is currently inactive. Contact Admin.",
              error_hi: "आपका खाता निष्क्रिय कर दिया गया है। एडमिन से संपर्क करें।",
            },
            403
          );
        }
      } else if (role === "tenant") {
        const { data: tn } = await admin.from("tenants").select("lifecycle_status").eq("auth_user_id", data.user.id).maybeSingle();
        if (tn && tn.lifecycle_status !== "active") {
          return json(
            {
              error: "Account is no longer active. Contact Owner or Admin.",
              error_hi: "आपका खाता अब सक्रिय नहीं है। मकान मालिक या एडमिन से संपर्क करें।",
            },
            403
          );
        }
      }
      return json({ session: data.session, role });
    }

    if (action === "owner_provision_tenant_login") {
      const authHeader = req.headers.get("Authorization") ?? "";
      const token = authHeader.replace(/^Bearer\s+/i, "").trim();
      if (!token) return json({ error: "Missing authorization token" }, 401);

      const { data: userRes, error: userErr } = await admin.auth.getUser(token);
      if (userErr || !userRes.user) return json({ error: "Invalid session" }, 401);
      if (userRes.user.app_metadata?.role !== "owner") {
        return json({ error: "Only owner can perform this action" }, 403);
      }

      const tenantId = String(body.tenant_id ?? "").trim();
      const phone = normalizePhone(body.phone);
      const pin = String(body.pin ?? "").trim();

      if (!tenantId) return json({ error: "tenant_id is required" }, 400);
      if (!isValidPhone(phone)) return json({ error: "Valid 10-digit mobile number is required" }, 400);
      if (!isValidPin(pin)) return json({ error: "PIN must be 4 digits" }, 400);

      const { data: tenant, error: tErr } = await admin
        .from("tenants")
        .select("id, owner_id, auth_user_id, full_name")
        .eq("id", tenantId)
        .eq("owner_id", userRes.user.id)
        .maybeSingle();
      if (tErr || !tenant) return json({ error: "Tenant not found" }, 404);

      const email = phoneToEmail(phone);
      const password = pinToPassword(pin);

      if (tenant.auth_user_id) {
        const { error: updErr } = await admin.auth.admin.updateUserById(tenant.auth_user_id, {
          email,
          password,
          email_confirm: true,
        });
        if (updErr) return json({ error: updErr.message }, 400);

        await admin.from("tenants").update({ phone }).eq("id", tenant.id);
        return json({ ok: true, updated: true });
      } else {
        await cleanupStaleAuthUser(admin, email);
        const { data: created, error: createErr } = await admin.auth.admin.createUser({
          email,
          password,
          email_confirm: true,
          app_metadata: { role: "tenant" },
          user_metadata: { full_name: tenant.full_name, phone },
        });
        if (createErr || !created.user) {
          return json({ error: createErr?.message ?? "Could not create login" }, 400);
        }

        const { error: linkErr } = await admin
          .from("tenants")
          .update({ auth_user_id: created.user.id, phone })
          .eq("id", tenant.id);
        if (linkErr) {
          await admin.auth.admin.deleteUser(created.user.id);
          return json({ error: linkErr.message }, 400);
        }
        return json({ ok: true, created: true });
      }
    }

    if (action === "change_pin") {
      const authHeader = req.headers.get("Authorization") ?? "";
      const token = authHeader.replace(/^Bearer\s+/i, "").trim();
      if (!token) return json({ error: "Missing authorization token" }, 401);

      const { data: userRes, error: userErr } = await admin.auth.getUser(token);
      if (userErr || !userRes.user || !userRes.user.email) {
        return json({ error: "Invalid session" }, 401);
      }

      const oldPin = String(body.old_pin ?? "").trim();
      const newPin = String(body.new_pin ?? "").trim();
      if (!isValidPin(oldPin) || !isValidPin(newPin)) {
        return json({ error: "PIN must be 4 digits" }, 400);
      }

      const { error: checkErr } = await pub.auth.signInWithPassword({
        email: userRes.user.email,
        password: pinToPassword(oldPin),
      });
      if (checkErr) {
        return json({ error: "Current PIN is incorrect", error_hi: "मौजूदा पिन गलत है" }, 401);
      }

      const { error: updErr } = await admin.auth.admin.updateUserById(userRes.user.id, {
        password: pinToPassword(newPin),
      });
      if (updErr) return json({ error: updErr.message }, 400);
      return json({ ok: true });
    }

    if (action === "owner_confirm_vacate") {
      const authHeader = req.headers.get("Authorization") ?? "";
      const token = authHeader.replace(/^Bearer\s+/i, "").trim();
      if (!token) return json({ error: "Missing authorization token" }, 401);

      const { data: userRes, error: userErr } = await admin.auth.getUser(token);
      if (userErr || !userRes.user) return json({ error: "Invalid session" }, 401);
      if (userRes.user.app_metadata?.role !== "owner") {
        return json({ error: "Only owner can confirm vacation" }, 403);
      }

      const tenantId = String(body.tenant_id ?? "").trim();
      if (!tenantId) return json({ error: "tenant_id is required" }, 400);

      const { data: tenant, error: tErr } = await admin
        .from("tenants")
        .select("id, owner_id, auth_user_id, phone, lifecycle_status")
        .eq("id", tenantId)
        .eq("owner_id", userRes.user.id)
        .maybeSingle();
      if (tErr || !tenant) return json({ error: "Tenant not found" }, 404);
      if (tenant.lifecycle_status !== "active") {
        return json({ error: "Tenant is not currently active" }, 400);
      }

      if (tenant.auth_user_id) {
        await admin.auth.admin.deleteUser(tenant.auth_user_id);
      } else if (tenant.phone) {
        await cleanupStaleAuthUser(admin, phoneToEmail(tenant.phone));
      }

      const nowIso = new Date().toISOString();
      const retention = new Date(Date.now() + 183 * 24 * 60 * 60 * 1000).toISOString();
      const { error: updErr } = await admin
        .from("tenants")
        .update({
          lifecycle_status: "vacated",
          is_active: false,
          auth_user_id: null,
          vacated_at: nowIso,
          retention_until: retention,
        })
        .eq("id", tenant.id);
      if (updErr) return json({ error: updErr.message }, 400);

      return json({ ok: true, retention_until: retention });
    }

    if (action === "owner_delete_tenant") {
      const authHeader = req.headers.get("Authorization") ?? "";
      const token = authHeader.replace(/^Bearer\s+/i, "").trim();
      if (!token) return json({ error: "Missing authorization token" }, 401);

      const { data: userRes, error: userErr } = await admin.auth.getUser(token);
      if (userErr || !userRes.user) return json({ error: "Invalid session" }, 401);
      if (userRes.user.app_metadata?.role !== "owner") {
        return json({ error: "Only owner can delete tenant" }, 403);
      }

      const tenantId = String(body.tenant_id ?? "").trim();
      if (!tenantId) return json({ error: "tenant_id is required" }, 400);

      const { data: tenant, error: tErr } = await admin
        .from("tenants")
        .select("id, owner_id, auth_user_id, phone, lifecycle_status")
        .eq("id", tenantId)
        .eq("owner_id", userRes.user.id)
        .maybeSingle();
      if (tErr || !tenant) return json({ error: "Tenant not found" }, 404);
      if (tenant.lifecycle_status === "deleted") {
        return json({ error: "Tenant is already deleted" }, 400);
      }

      if (tenant.auth_user_id) {
        await admin.auth.admin.deleteUser(tenant.auth_user_id);
      } else if (tenant.phone) {
        await cleanupStaleAuthUser(admin, phoneToEmail(tenant.phone));
      }

      const nowIso = new Date().toISOString();
      const restoreUntil = new Date(Date.now() + 14 * 24 * 60 * 60 * 1000).toISOString();
      const { error: updErr } = await admin
        .from("tenants")
        .update({
          pre_delete_status: tenant.lifecycle_status,
          lifecycle_status: "deleted",
          is_active: false,
          auth_user_id: null,
          deleted_at: nowIso,
          deleted_by: userRes.user.id,
          restore_until: restoreUntil,
        })
        .eq("id", tenant.id);
      if (updErr) return json({ error: updErr.message }, 400);

      return json({ ok: true, restore_until: restoreUntil });
    }

    async function listBucketFiles(
      // deno-lint-ignore no-explicit-any
      client: any,
      bucket: string,
      prefix = "",
    ): Promise<string[]> {
      const paths: string[] = [];
      let offset = 0;
      while (true) {
        const { data, error } = await client.storage.from(bucket).list(prefix, {
          limit: 100,
          offset,
        });
        if (error || !data || data.length === 0) break;
        for (const item of data) {
          const fullPath = prefix ? `${prefix}/${item.name}` : item.name;
          if (item.id === null) {
            const nested = await listBucketFiles(client, bucket, fullPath);
            paths.push(...nested);
          } else {
            paths.push(fullPath);
          }
        }
        if (data.length < 100) break;
        offset += 100;
      }
      return paths;
    }

    if (action === "admin_delete_tenant") {
      const authHeader = req.headers.get("Authorization") ?? "";
      const token = authHeader.replace(/^Bearer\s+/i, "").trim();
      if (!token) return json({ error: "Missing authorization token" }, 401);

      const { data: userRes, error: userErr } = await admin.auth.getUser(token);
      if (userErr || !userRes.user) return json({ error: "Invalid session" }, 401);
      if (userRes.user.app_metadata?.role !== "admin") {
        return json({ error: "Only admin can permanently delete tenant" }, 403);
      }

      const tenantId = String(body.tenant_id ?? "").trim();
      if (!tenantId) return json({ error: "tenant_id is required" }, 400);

      const { data: tenant, error: tErr } = await admin
        .from("tenants")
        .select("id, auth_user_id, phone, aadhaar_doc_path, secondary_id_doc_path")
        .eq("id", tenantId)
        .maybeSingle();
      if (tErr || !tenant) return json({ error: "Tenant not found" }, 404);

      const { data: memRows } = await admin
        .from("household_members")
        .select("id_doc_path")
        .eq("tenant_id", tenantId);
      const { data: payRows } = await admin
        .from("payments")
        .select("screenshot_path")
        .eq("tenant_id", tenantId);

      const pathSet = new Set<string>();
      if (tenant.aadhaar_doc_path) pathSet.add(tenant.aadhaar_doc_path);
      if (tenant.secondary_id_doc_path) pathSet.add(tenant.secondary_id_doc_path);
      for (const m of memRows ?? []) {
        if (m.id_doc_path) pathSet.add(m.id_doc_path);
      }
      for (const p of payRows ?? []) {
        if (p.screenshot_path) pathSet.add(p.screenshot_path);
      }
      for (const listed of await listBucketFiles(admin, "tenant-docs", tenantId)) {
        pathSet.add(listed);
      }

      const allPaths = Array.from(pathSet);
      if (allPaths.length > 0) {
        await admin.storage.from("tenant-docs").remove(allPaths);
      }

      const { error: delErr } = await admin.from("tenants").delete().eq("id", tenantId);
      if (delErr) return json({ error: delErr.message }, 400);

      if (tenant.auth_user_id) {
        await admin.auth.admin.deleteUser(tenant.auth_user_id);
      } else if (tenant.phone) {
        await cleanupStaleAuthUser(admin, phoneToEmail(tenant.phone));
      }

      return json({ ok: true, deleted_files: allPaths.length });
    }

    if (action === "admin_clear_uploaded_files") {
      const authHeader = req.headers.get("Authorization") ?? "";
      const token = authHeader.replace(/^Bearer\s+/i, "").trim();
      if (!token) return json({ error: "Missing authorization token" }, 401);

      const { data: userRes, error: userErr } = await admin.auth.getUser(token);
      if (userErr || !userRes.user) return json({ error: "Invalid session" }, 401);
      if (userRes.user.app_metadata?.role !== "admin") {
        return json({ error: "Only admin can clear uploaded files" }, 403);
      }

      const allPaths = await listBucketFiles(admin, "tenant-docs", "");
      for (let i = 0; i < allPaths.length; i += 100) {
        await admin.storage.from("tenant-docs").remove(allPaths.slice(i, i + 100));
      }

      await admin
        .from("tenants")
        .update({ aadhaar_doc_path: null, secondary_id_doc_path: null })
        .not("id", "is", null);
      await admin
        .from("household_members")
        .update({ id_doc_path: null })
        .not("id", "is", null);
      await admin
        .from("payments")
        .update({ screenshot_path: null })
        .not("id", "is", null);

      return json({ ok: true, removed_files: allPaths.length });
    }

    if (action === "admin_deactivate_owner") {
      const authHeader = req.headers.get("Authorization") ?? "";
      const token = authHeader.replace(/^Bearer\s+/i, "").trim();
      if (!token) return json({ error: "Missing authorization token" }, 401);

      const { data: userRes, error: userErr } = await admin.auth.getUser(token);
      if (userErr || !userRes.user) return json({ error: "Invalid session" }, 401);
      if (userRes.user.app_metadata?.role !== "admin") {
        return json({ error: "Only admin can deactivate owner" }, 403);
      }

      const ownerId = String(body.owner_id ?? "").trim();
      if (!ownerId) return json({ error: "owner_id is required" }, 400);

      const { data: owner, error: oErr } = await admin
        .from("owners")
        .select("id, is_active")
        .eq("id", ownerId)
        .maybeSingle();
      if (oErr || !owner) return json({ error: "Owner not found" }, 404);

      const nowIso = new Date().toISOString();
      const { error: owUpdErr } = await admin
        .from("owners")
        .update({ is_active: false, deactivated_at: nowIso, deactivated_by: userRes.user.id })
        .eq("id", ownerId);
      if (owUpdErr) return json({ error: owUpdErr.message }, 400);

      const { data: linkedTenants } = await admin
        .from("tenants")
        .select("id, auth_user_id, lifecycle_status")
        .eq("owner_id", ownerId)
        .neq("lifecycle_status", "deleted");

      await Promise.all([
        admin
          .from("tenants")
          .update({ pre_inactive_status: "active", lifecycle_status: "inactive", is_active: false })
          .eq("owner_id", ownerId)
          .eq("lifecycle_status", "active"),
        admin
          .from("tenants")
          .update({ pre_inactive_status: "vacated", lifecycle_status: "inactive", is_active: false })
          .eq("owner_id", ownerId)
          .eq("lifecycle_status", "vacated"),
      ]);

      const banIds: string[] = [ownerId];
      for (const t of linkedTenants ?? []) {
        if (t.auth_user_id) banIds.push(t.auth_user_id);
      }
      await Promise.all(
        banIds.map((uid) =>
          admin.auth.admin.updateUserById(uid, { ban_duration: "876000h" }).catch(() => null),
        ),
      );

      return json({ ok: true, deactivated_tenants: (linkedTenants ?? []).length });
    }

    if (action === "admin_restore_owner") {
      const authHeader = req.headers.get("Authorization") ?? "";
      const token = authHeader.replace(/^Bearer\s+/i, "").trim();
      if (!token) return json({ error: "Missing authorization token" }, 401);

      const { data: userRes, error: userErr } = await admin.auth.getUser(token);
      if (userErr || !userRes.user) return json({ error: "Invalid session" }, 401);
      if (userRes.user.app_metadata?.role !== "admin") {
        return json({ error: "Only admin can restore owner" }, 403);
      }

      const ownerId = String(body.owner_id ?? "").trim();
      if (!ownerId) return json({ error: "owner_id is required" }, 400);

      const { error: owUpdErr } = await admin
        .from("owners")
        .update({ is_active: true, deactivated_at: null, deactivated_by: null })
        .eq("id", ownerId);
      if (owUpdErr) return json({ error: owUpdErr.message }, 400);

      const { data: inactiveTenants } = await admin
        .from("tenants")
        .select("id, auth_user_id, pre_inactive_status")
        .eq("owner_id", ownerId)
        .eq("lifecycle_status", "inactive");

      await Promise.all([
        admin
          .from("tenants")
          .update({ lifecycle_status: "active", is_active: true, pre_inactive_status: null })
          .eq("owner_id", ownerId)
          .eq("lifecycle_status", "inactive")
          .neq("pre_inactive_status", "vacated"),
        admin
          .from("tenants")
          .update({ lifecycle_status: "vacated", is_active: false, pre_inactive_status: null })
          .eq("owner_id", ownerId)
          .eq("lifecycle_status", "inactive")
          .eq("pre_inactive_status", "vacated"),
      ]);

      const unbanIds: string[] = [ownerId];
      for (const t of inactiveTenants ?? []) {
        if (t.auth_user_id) unbanIds.push(t.auth_user_id);
      }
      await Promise.all(
        unbanIds.map((uid) =>
          admin.auth.admin.updateUserById(uid, { ban_duration: "none" }).catch(() => null),
        ),
      );

      return json({ ok: true, restored_tenants: (inactiveTenants ?? []).length });
    }

    if (action === "admin_delete_owner_permanently") {
      const authHeader = req.headers.get("Authorization") ?? "";
      const token = authHeader.replace(/^Bearer\s+/i, "").trim();
      if (!token) return json({ error: "Missing authorization token" }, 401);

      const { data: userRes, error: userErr } = await admin.auth.getUser(token);
      if (userErr || !userRes.user) return json({ error: "Invalid session" }, 401);
      if (userRes.user.app_metadata?.role !== "admin") {
        return json({ error: "Only admin can permanently delete owner" }, 403);
      }

      const ownerId = String(body.owner_id ?? "").trim();
      if (!ownerId) return json({ error: "owner_id is required" }, 400);

      const { data: owner, error: oErr } = await admin
        .from("owners")
        .select("id")
        .eq("id", ownerId)
        .maybeSingle();
      if (oErr || !owner) return json({ error: "Owner not found" }, 404);

      const { data: linkedTenants } = await admin
        .from("tenants")
        .select("id, auth_user_id, aadhaar_doc_path, secondary_id_doc_path")
        .eq("owner_id", ownerId);

      const tenantIds = (linkedTenants ?? []).map((t) => t.id);
      const pathSet = new Set<string>();
      const authIds: string[] = [ownerId];

      for (const t of linkedTenants ?? []) {
        if (t.auth_user_id) authIds.push(t.auth_user_id);
        if (t.aadhaar_doc_path) pathSet.add(t.aadhaar_doc_path);
        if (t.secondary_id_doc_path) pathSet.add(t.secondary_id_doc_path);
      }

      if (tenantIds.length > 0) {
        const [{ data: memRows }, { data: payRows }, ...listedChunks] = await Promise.all([
          admin.from("household_members").select("id_doc_path").in("tenant_id", tenantIds),
          admin.from("payments").select("screenshot_path").in("tenant_id", tenantIds),
          ...tenantIds.map((tid) => listBucketFiles(admin, "tenant-docs", tid)),
        ]);
        for (const m of memRows ?? []) if (m.id_doc_path) pathSet.add(m.id_doc_path);
        for (const p of payRows ?? []) if (p.screenshot_path) pathSet.add(p.screenshot_path);
        for (const chunk of listedChunks) {
          for (const path of chunk) pathSet.add(path);
        }
      }

      const allPaths = Array.from(pathSet);
      for (let i = 0; i < allPaths.length; i += 100) {
        await admin.storage.from("tenant-docs").remove(allPaths.slice(i, i + 100));
      }

      // Delete tenants (cascades household_members, rent_history, payments, notifications), then stray owner records, then owner
      if (tenantIds.length > 0) {
        const { error: delTenantsErr } = await admin.from("tenants").delete().eq("owner_id", ownerId);
        if (delTenantsErr) return json({ error: delTenantsErr.message }, 400);
      }
      await admin.from("payments").delete().eq("owner_id", ownerId);
      await admin.from("rent_history").delete().eq("owner_id", ownerId);

      const { error: delOwnerErr } = await admin.from("owners").delete().eq("id", ownerId);
      if (delOwnerErr) return json({ error: delOwnerErr.message }, 400);

      await Promise.all(authIds.map((uid) => admin.auth.admin.deleteUser(uid).catch(() => null)));

      return json({ ok: true, deleted_tenants: tenantIds.length, deleted_files: allPaths.length });
    }

    if (action === "tenant_delete_unapproved_profile") {
      const authHeader = req.headers.get("Authorization") ?? "";
      const token = authHeader.replace(/^Bearer\s+/i, "").trim();
      if (!token) return json({ error: "Missing authorization token" }, 401);

      const { data: userRes, error: userErr } = await admin.auth.getUser(token);
      if (userErr || !userRes.user) return json({ error: "Invalid session" }, 401);
      if (userRes.user.app_metadata?.role !== "tenant") {
        return json({ error: "Only tenant can delete their unapproved profile" }, 403);
      }

      const { data: tenant, error: tErr } = await admin
        .from("tenants")
        .select("id, approval_status, aadhaar_doc_path, secondary_id_doc_path")
        .eq("auth_user_id", userRes.user.id)
        .eq("lifecycle_status", "active")
        .maybeSingle();
      if (tErr) return json({ error: tErr.message }, 400);

      if (tenant && tenant.approval_status === "approved") {
        return json(
          {
            error: "Approved profiles cannot be deleted by the tenant. Use Room Vacate Notice or contact the Owner.",
            error_hi: "मंज़ूर हो चुकी प्रोफ़ाइल किरायेदार खुद डिलीट नहीं कर सकते। कृपया कमरा खाली करने की सूचना दें या मकान मालिक से संपर्क करें।",
          },
          403
        );
      }

      if (tenant) {
        const [{ data: memRows }, { data: payRows }, listedFiles] = await Promise.all([
          admin.from("household_members").select("id_doc_path").eq("tenant_id", tenant.id),
          admin.from("payments").select("screenshot_path").eq("tenant_id", tenant.id),
          listBucketFiles(admin, "tenant-docs", tenant.id),
        ]);
        const pathSet = new Set<string>(listedFiles);
        if (tenant.aadhaar_doc_path) pathSet.add(tenant.aadhaar_doc_path);
        if (tenant.secondary_id_doc_path) pathSet.add(tenant.secondary_id_doc_path);
        for (const m of memRows ?? []) if (m.id_doc_path) pathSet.add(m.id_doc_path);
        for (const p of payRows ?? []) if (p.screenshot_path) pathSet.add(p.screenshot_path);

        const allPaths = Array.from(pathSet);
        for (let i = 0; i < allPaths.length; i += 100) {
          await admin.storage.from("tenant-docs").remove(allPaths.slice(i, i + 100));
        }

        const { error: delErr } = await admin.from("tenants").delete().eq("id", tenant.id);
        if (delErr) return json({ error: delErr.message }, 400);
      }

      await admin.auth.admin.deleteUser(userRes.user.id);
      return json({ ok: true });
    }

    return json({ error: `Unknown action: ${action}` }, 400);
  } catch (err) {
    return json({ error: err instanceof Error ? err.message : "Internal error" }, 500);
  }
});
