-- =============================================================================
-- ELVARA — Migration 001: Step 4 Medicine Return Request System
-- =============================================================================
-- Non-destructive migration for existing `public.medicine_returns` table.
-- Preserves all existing rows, adds missing columns, normalizes statuses to
-- ('Pending', 'Approved', 'Rejected', 'Collected'), creates the private
-- `medicine-images` Storage bucket, and applies least-privilege RLS policies.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. Add missing columns to public.medicine_returns (non-destructive)
-- -----------------------------------------------------------------------------
alter table public.medicine_returns
  add column if not exists category text not null default 'Other';

alter table public.medicine_returns
  add column if not exists image_url text;

alter table public.medicine_returns
  add column if not exists description text;

alter table public.medicine_returns
  add column if not exists updated_at timestamptz not null default now();

-- Category constraint (idempotent)
do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'medicine_returns_category_check'
      and conrelid = 'public.medicine_returns'::regclass
  ) then
    alter table public.medicine_returns
      add constraint medicine_returns_category_check
      check (category in ('Tablet', 'Capsule', 'Syrup', 'Injection', 'Other'));
  end if;
end $$;

-- Description length constraint (idempotent)
do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'medicine_returns_description_check'
      and conrelid = 'public.medicine_returns'::regclass
  ) then
    alter table public.medicine_returns
      add constraint medicine_returns_description_check
      check (description is null or char_length(description) <= 1000);
  end if;
end $$;

-- -----------------------------------------------------------------------------
-- 2. Normalize existing status values & update status check/default
-- -----------------------------------------------------------------------------
alter table public.medicine_returns
  drop constraint if exists medicine_returns_status_check;

update public.medicine_returns
set status = case lower(btrim(status))
  when 'pending' then 'Pending'
  when 'verified' then 'Approved'
  when 'approved' then 'Approved'
  when 'collected' then 'Collected'
  when 'rejected' then 'Rejected'
  else 'Pending'
end
where status not in ('Pending', 'Approved', 'Rejected', 'Collected');

alter table public.medicine_returns
  alter column status set default 'Pending';

alter table public.medicine_returns
  add constraint medicine_returns_status_check
  check (status in ('Pending', 'Approved', 'Rejected', 'Collected'));

-- -----------------------------------------------------------------------------
-- 3. Triggers: auto-update `updated_at` & block user status tampering
-- -----------------------------------------------------------------------------
create or replace function public.handle_updated_at()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

create or replace function public.prevent_return_status_tampering()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
  if current_user in ('anon', 'authenticated') then
    if tg_op = 'INSERT' and new.status is distinct from 'Pending' then
      raise exception 'New medicine return requests must start with Pending status.'
        using errcode = '42501';
    end if;
    if tg_op = 'UPDATE' and new.status is distinct from old.status then
      raise exception 'Users cannot change medicine return request status.'
        using errcode = '42501';
    end if;
    if tg_op = 'UPDATE' and new.user_id is distinct from old.user_id then
      raise exception 'Users cannot reassign request ownership.'
        using errcode = '42501';
    end if;
  end if;
  return new;
end;
$$;

drop trigger if exists medicine_returns_set_updated_at on public.medicine_returns;
create trigger medicine_returns_set_updated_at
  before update on public.medicine_returns
  for each row
  execute function public.handle_updated_at();

drop trigger if exists medicine_returns_prevent_status_tampering on public.medicine_returns;
create trigger medicine_returns_prevent_status_tampering
  before insert or update on public.medicine_returns
  for each row
  execute function public.prevent_return_status_tampering();

revoke execute on function public.prevent_return_status_tampering() from public, anon, authenticated;

-- Sort index for user request timelines
create index if not exists medicine_returns_user_created_idx
  on public.medicine_returns (user_id, created_at desc);

-- -----------------------------------------------------------------------------
-- 4. Least-privilege grants & RLS policies on public.medicine_returns
-- -----------------------------------------------------------------------------
alter table public.medicine_returns enable row level security;

revoke all on table public.medicine_returns from anon;
revoke all on table public.medicine_returns from authenticated;
grant select, insert on table public.medicine_returns to authenticated;
grant update (medicine_name, category, expiry_date, quantity, image_url, description)
  on table public.medicine_returns to authenticated;
grant select, insert, update, delete on table public.medicine_returns to service_role;

drop policy if exists medicine_returns_select_own on public.medicine_returns;
create policy medicine_returns_select_own
  on public.medicine_returns
  for select
  to authenticated
  using ((select auth.uid()) = user_id);

drop policy if exists medicine_returns_insert_own on public.medicine_returns;
create policy medicine_returns_insert_own
  on public.medicine_returns
  for insert
  to authenticated
  with check ((select auth.uid()) = user_id and status = 'Pending');

drop policy if exists medicine_returns_update_own on public.medicine_returns;
create policy medicine_returns_update_own
  on public.medicine_returns
  for update
  to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

-- -----------------------------------------------------------------------------
-- 5. Supabase Storage Bucket: `medicine-images` (Private)
-- -----------------------------------------------------------------------------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'medicine-images',
  'medicine-images',
  false,
  5242880, -- 5 MB
  array['image/jpeg', 'image/png', 'image/webp']
)
on conflict (id) do update set
  public = excluded.public,
  file_size_limit = excluded.file_size_limit,
  allowed_mime_types = excluded.allowed_mime_types;

-- Storage RLS: users may only access files under their own `<user_id>/` prefix
drop policy if exists medicine_images_select_own on storage.objects;
create policy medicine_images_select_own
  on storage.objects
  for select
  to authenticated
  using (
    bucket_id = 'medicine-images'
    and (storage.foldername(name))[1] = (select auth.uid())::text
  );

drop policy if exists medicine_images_insert_own on storage.objects;
create policy medicine_images_insert_own
  on storage.objects
  for insert
  to authenticated
  with check (
    bucket_id = 'medicine-images'
    and (storage.foldername(name))[1] = (select auth.uid())::text
  );

drop policy if exists medicine_images_update_own on storage.objects;
create policy medicine_images_update_own
  on storage.objects
  for update
  to authenticated
  using (
    bucket_id = 'medicine-images'
    and (storage.foldername(name))[1] = (select auth.uid())::text
  )
  with check (
    bucket_id = 'medicine-images'
    and (storage.foldername(name))[1] = (select auth.uid())::text
  );

drop policy if exists medicine_images_delete_own on storage.objects;
create policy medicine_images_delete_own
  on storage.objects
  for delete
  to authenticated
  using (
    bucket_id = 'medicine-images'
    and (storage.foldername(name))[1] = (select auth.uid())::text
  );
