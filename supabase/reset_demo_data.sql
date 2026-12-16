-- Optional: Run this in Supabase Dashboard -> SQL Editor to wipe verification test data
-- and start completely fresh (including hidden /ks-admin setup).
delete from public.payments;
delete from public.rent_history;
delete from public.notifications;
delete from public.household_members;
delete from public.tenants;
delete from public.owners;
delete from public.admins;
delete from auth.users where email like '%@kirayasetu.in';
select setval('public.owner_code_seq', 1001, false);
select setval('public.tenant_code_seq', 1001, false);
