-- =============================================================================
-- ELVARA — Supabase PostgreSQL Schema & Row Level Security (Phase 4)
-- =============================================================================
-- Fresh-project bootstrap script matching the live database after Migration 001.
-- For upgrading an existing Step 3 database without losing data, run:
--   sql/migrations/001_step4_medicine_returns.sql
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. Tables
-- -----------------------------------------------------------------------------
create table if not exists public.users (
  id uuid primary key default gen_random_uuid(),
  full_name text not null check (char_length(btrim(full_name)) >= 2),
  email text not null unique check (email ~* '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
  phone text not null check (char_length(regexp_replace(phone, '\D', '', 'g')) between 10 and 15),
  role text not null default 'user' check (role in ('user', 'admin')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create unique index if not exists users_email_lower_idx
  on public.users (lower(email));

create table if not exists public.medicine_returns (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.users(id) on delete cascade,
  medicine_name text not null check (char_length(btrim(medicine_name)) >= 1),
  category text not null default 'Other' check (category in ('Tablet', 'Capsule', 'Syrup', 'Injection', 'Other')),
  expiry_date date not null,
  quantity integer not null check (quantity > 0),
  image_url text,
  description text check (description is null or char_length(description) <= 1000),
  status text not null default 'Pending' check (status in ('Pending', 'Approved', 'Rejected', 'Collected')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- Indexes
create index if not exists medicine_returns_user_id_idx
  on public.medicine_returns (user_id);

create index if not exists medicine_returns_status_idx
  on public.medicine_returns (status);

create index if not exists medicine_returns_user_created_idx
  on public.medicine_returns (user_id, created_at desc);

-- -----------------------------------------------------------------------------
-- 2. Trigger Functions (SECURITY INVOKER, pinned search_path)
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

create or replace function public.prevent_role_escalation()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
  if current_user in ('anon', 'authenticated') then
    if tg_op = 'INSERT' and new.role is distinct from 'user' then
      raise exception 'Only the default user role is allowed during registration.'
        using errcode = '42501';
    end if;
    if tg_op = 'UPDATE' and new.role is distinct from old.role then
      raise exception 'Users cannot modify account roles.'
        using errcode = '42501';
    end if;
  end if;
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

drop trigger if exists users_set_updated_at on public.users;
create trigger users_set_updated_at
  before update on public.users
  for each row
  execute function public.handle_updated_at();

drop trigger if exists users_prevent_role_escalation on public.users;
create trigger users_prevent_role_escalation
  before insert or update on public.users
  for each row
  execute function public.prevent_role_escalation();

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

-- -----------------------------------------------------------------------------
-- 3. Row Level Security & Least-Privilege Grants
-- -----------------------------------------------------------------------------
alter table public.users enable row level security;
alter table public.medicine_returns enable row level security;

revoke all on table public.users from anon;
revoke all on table public.medicine_returns from anon;

revoke all on table public.users from authenticated;
grant select, insert on table public.users to authenticated;
grant update (full_name, phone) on table public.users to authenticated;

revoke all on table public.medicine_returns from authenticated;
grant select, insert on table public.medicine_returns to authenticated;
grant update (medicine_name, category, expiry_date, quantity, image_url, description)
  on table public.medicine_returns to authenticated;

grant select, insert, update, delete on table public.users to service_role;
grant select, insert, update, delete on table public.medicine_returns to service_role;

revoke execute on function public.handle_updated_at() from public, anon, authenticated;
revoke execute on function public.prevent_role_escalation() from public, anon, authenticated;
revoke execute on function public.prevent_return_status_tampering() from public, anon, authenticated;

-- Policies for public.users
drop policy if exists users_select_own on public.users;
create policy users_select_own on public.users for select to authenticated using ((select auth.uid()) = id);

drop policy if exists users_insert_own on public.users;
create policy users_insert_own on public.users for insert to authenticated with check ((select auth.uid()) = id and role = 'user');

drop policy if exists users_update_own on public.users;
create policy users_update_own on public.users for update to authenticated using ((select auth.uid()) = id) with check ((select auth.uid()) = id);

-- Policies for public.medicine_returns
drop policy if exists medicine_returns_select_own on public.medicine_returns;
create policy medicine_returns_select_own on public.medicine_returns for select to authenticated using ((select auth.uid()) = user_id);

drop policy if exists medicine_returns_insert_own on public.medicine_returns;
create policy medicine_returns_insert_own on public.medicine_returns for insert to authenticated with check ((select auth.uid()) = user_id and status = 'Pending');

drop policy if exists medicine_returns_update_own on public.medicine_returns;
create policy medicine_returns_update_own on public.medicine_returns for update to authenticated using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

-- -----------------------------------------------------------------------------
-- 4. Private Storage Bucket: `medicine-images`
-- -----------------------------------------------------------------------------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'medicine-images',
  'medicine-images',
  false,
  5242880,
  array['image/jpeg', 'image/png', 'image/webp']
)
on conflict (id) do update set
  public = excluded.public,
  file_size_limit = excluded.file_size_limit,
  allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists medicine_images_select_own on storage.objects;
create policy medicine_images_select_own
  on storage.objects for select to authenticated
  using (bucket_id = 'medicine-images' and (storage.foldername(name))[1] = (select auth.uid())::text);

drop policy if exists medicine_images_insert_own on storage.objects;
create policy medicine_images_insert_own
  on storage.objects for insert to authenticated
  with check (bucket_id = 'medicine-images' and (storage.foldername(name))[1] = (select auth.uid())::text);

drop policy if exists medicine_images_update_own on storage.objects;
create policy medicine_images_update_own
  on storage.objects for update to authenticated
  using (bucket_id = 'medicine-images' and (storage.foldername(name))[1] = (select auth.uid())::text)
  with check (bucket_id = 'medicine-images' and (storage.foldername(name))[1] = (select auth.uid())::text);

drop policy if exists medicine_images_delete_own on storage.objects;
create policy medicine_images_delete_own
  on storage.objects for delete to authenticated
  using (bucket_id = 'medicine-images' and (storage.foldername(name))[1] = (select auth.uid())::text);
