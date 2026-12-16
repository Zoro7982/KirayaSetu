# KirayaSetu (किरायासेतु) — Bilingual Tenant & Rent Management

A lightweight Python (FastAPI) + Supabase web app designed for **non-technical users** and **lower-end phones**, supporting **English and Hindi (हिन्दी)** and up to ~500 tenants on the **Supabase Free Tier**.

## Key Features
- **Two Portals (Owner & Tenant)** with simple **Mobile Number + 4-Digit PIN** login.
- **Illiterate & Literate Tenant Flows**:
  - Owner can fill complete details and upload Aadhaar/IDs for illiterate tenants (plus optional 4-digit PIN for family phone access).
  - Literate tenants can self-register and submit Name, Hometown, Last Location, Aadhaar Number + Upload, Optional Secondary ID + Upload, Emergency Contact, and Co-residents + their IDs.
- **Co-Resident Approval Workflow**: Tenants can add new people, edit existing co-residents, or request removal; all changes require Owner approval.
- **Owner Contact & Owner ID on Approval**: Tenant UI prominently displays **"Subject to Owner Approval"** along with the Owner's Name, **Owner ID (`OWN-1001`)**, and tap-to-call phone number.
- **Rent Fixing & Automatic Rent-Increase Notifications**: Increasing a tenant's monthly rent records `rent_history` and automatically sends a bilingual (English + Hindi) notification.
- **18-Minute (`0.30 hour`) Payment Edit Window**: Logged payments can be edited by the tenant for 18 minutes (`18 * 60` seconds); after 18 minutes, Postgres RLS & triggers lock the record so only the Owner can update it.
- **Free-Tier Optimized**: Client-side + server-side JPEG compression keeps 500 tenants' Aadhaar & ID photos well within Supabase's 1 GB private Storage limit.

## Running Locally
```bash
cd /home/zoro/.gemini/antigravity/scratch/kirayasetu
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```
Open `http://localhost:8000` in your browser (or your phone on the same Wi-Fi using your computer's local IP).

## Running Tests
```bash
.venv/bin/pytest -v
```
