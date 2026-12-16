# KirayaSetu (किरायासेतु) — Bilingual Tenant & Rent Management

A lightweight Python (FastAPI) + Supabase web app designed for **non-technical users** and **lower-end phones**, supporting **English and Hindi (हिन्दी)** and up to ~500 tenants on the **Supabase Free Tier**.

## Key Features
- **Three Roles (Admin, Owner, Tenant)** with **Mobile Number + 4-Digit PIN** login:
  - **Admin** (hidden portal `/ks-admin` → `/admin`): Approves newly registered property owners and has full read visibility across owners, tenants, co-residents, documents, and payments.
  - **Property Owner**: Registers via `"Owner of property? Register here.."` (`/register-owner`). Once approved by Admin, can add/manage tenants (assisted entry or self-registered), approve profiles & co-resident changes, fix/increase rent, and approve cash payments.
  - **Tenant**: Self-registers and fills Name, Hometown, Previous Address, Aadhaar Number + Upload, Optional Secondary ID + Upload, Emergency Contact, and compulsory Co-Resident details.
- **Owner Contact & Owner ID on Approval**: Tenant UI prominently displays **"Subject to Owner Approval"** along with the Owner's Name, **Owner ID (`OWN-1001`)**, and tap-to-call phone number.
- **Rent Fixing & Automatic Rent-Increase Notifications**: Increasing monthly rent records `rent_history` and automatically triggers a bilingual (English + Hindi) notification.
- **Payments & 18-Minute (`0.30 hour`) Edit Window**:
  - **Cash** payments stay pending until Owner approval while retaining the 18-minute edit window.
  - **UPI / Bank Transfer / Other** modes dynamically show and require **Transaction ID** and **Payment Screenshot**.
  - After 18 minutes, Postgres RLS & triggers lock edits so only the Owner can update the payment.
- **Strict Upload Limits**: Only **JPG/JPEG** and **PDF** files up to **2 MB** are accepted, with client-side & server-side JPEG compression to stay well within Supabase's 1 GB free storage.

## Running Your Own Instance

### 1. Clone & Install Dependencies
```bash
git clone git@github.com:Zoro7982/KirayaSetu.git
cd KirayaSetu
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 2. Set Up Your Supabase Project
1. Create a free project on [supabase.com](https://supabase.com).
2. Run the SQL migrations in order in the Supabase SQL Editor (or via Supabase CLI):
   - `supabase/migrations/0001_initial_schema.sql`
   - `supabase/migrations/0002_harden_triggers_and_consolidate_rls.sql`
   - `supabase/migrations/0003_v2_features_admin_payments_uploads.sql`
3. Deploy the Edge Function (`auth-pin`) from `supabase/functions/auth-pin/index.ts` with JWT verification turned off:
   ```bash
   supabase functions deploy auth-pin --no-verify-jwt
   ```

### 3. Configure `.env`
Copy `.env.example` to `.env` and fill in your Supabase URL, Publishable Key (`sb_publishable_...`), and a strong random `APP_SECRET_KEY`:
```bash
cp .env.example .env
```
> For public/HTTPS deployments, set `APP_ENV=production` and a long random `APP_SECRET_KEY`.

### 4. Start the Server & Bootstrap
```bash
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```
- Visit `/ks-admin` once to create the Admin account.
- Property owners can then register via `/register-owner` and be approved on `/admin`.

## Running Tests
```bash
.venv/bin/pytest -v
```
