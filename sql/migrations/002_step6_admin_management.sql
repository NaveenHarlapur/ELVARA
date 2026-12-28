-- =============================================================================
-- ELVARA — Migration 002: Step 6 Admin Management & Audit Columns
-- =============================================================================
-- Run this non-destructive script in Supabase SQL Editor.
-- Adds admin review & collection audit fields to `public.medicine_returns`
-- and adds non-recursive admin RLS policies for future Supabase Auth JWT
-- sessions.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. Non-destructive audit columns & constraints on public.medicine_returns
-- -----------------------------------------------------------------------------
alter table public.medicine_returns
  add column if not exists rejection_reason text;

alter table public.medicine_returns
  add column if not exists reviewed_by uuid references public.users(id) on delete set null;

alter table public.medicine_returns
  add column if not exists reviewed_at timestamptz;

alter table public.medicine_returns
  add column if not exists collected_at timestamptz;

do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'medicine_returns_rejection_reason_check'
      and conrelid = 'public.medicine_returns'::regclass
  ) then
    alter table public.medicine_returns
      add constraint medicine_returns_rejection_reason_check
      check (rejection_reason is null or char_length(rejection_reason) <= 500);
  end if;
end $$;

-- Helpful index for admin analytics & collection queue
create index if not exists medicine_returns_category_idx
  on public.medicine_returns (category);

-- -----------------------------------------------------------------------------
-- 2. Non-recursive admin helper in private (unexposed) schema
-- -----------------------------------------------------------------------------
-- Storing SECURITY DEFINER inside an unexposed schema prevents direct RPC
-- exposure AND prevents infinite RLS recursion when policies on public.users
-- check whether the caller is an administrator.
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;
grant usage on schema private to authenticated;

create or replace function private.is_admin()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select case
    when (select auth.uid()) is null then false
    else exists (
      select 1
      from public.users u
      where u.id = (select auth.uid())
        and u.role = 'admin'
    )
  end;
$$;

revoke execute on function private.is_admin() from public, anon;
grant execute on function private.is_admin() to authenticated;

-- -----------------------------------------------------------------------------
-- 3. Trigger: strictly block non-admins from tampering with status, ownership,
--    or admin audit columns (rejection_reason, reviewed_by, reviewed_at,
--    collected_at)
-- -----------------------------------------------------------------------------
create or replace function public.prevent_return_status_tampering()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
  -- Separate IF + early return guarantees PL/pgSQL never plans or executes
  -- private.is_admin() when called by service_role or postgres.
  if current_user not in ('anon', 'authenticated') then
    return new;
  end if;

  if private.is_admin() then
    return new;
  end if;

  if tg_op = 'INSERT' then
    if new.status is distinct from 'Pending' then
      raise exception 'New medicine return requests must start with Pending status.'
        using errcode = '42501';
    end if;
    if new.rejection_reason is not null
       or new.reviewed_by is not null
       or new.reviewed_at is not null
       or new.collected_at is not null then
      raise exception 'Users cannot set admin review or collection fields.'
        using errcode = '42501';
    end if;
  elsif tg_op = 'UPDATE' then
    if new.status is distinct from old.status then
      raise exception 'Users cannot change medicine return request status.'
        using errcode = '42501';
    end if;
    if new.user_id is distinct from old.user_id then
      raise exception 'Users cannot reassign request ownership.'
        using errcode = '42501';
    end if;
    if new.rejection_reason is distinct from old.rejection_reason
       or new.reviewed_by is distinct from old.reviewed_by
       or new.reviewed_at is distinct from old.reviewed_at
       or new.collected_at is distinct from old.collected_at then
      raise exception 'Users cannot modify admin review or collection fields.'
        using errcode = '42501';
    end if;
  end if;
  return new;
end;
$$;

drop trigger if exists medicine_returns_prevent_status_tampering on public.medicine_returns;
create trigger medicine_returns_prevent_status_tampering
  before insert or update on public.medicine_returns
  for each row
  execute function public.prevent_return_status_tampering();

revoke execute on function public.prevent_return_status_tampering() from public, anon, authenticated;

-- -----------------------------------------------------------------------------
-- 4. Least-privilege admin RLS policies (for future Supabase Auth JWT sessions)
-- -----------------------------------------------------------------------------
drop policy if exists users_select_admin on public.users;
create policy users_select_admin
  on public.users
  for select
  to authenticated
  using (private.is_admin());

drop policy if exists medicine_returns_select_admin on public.medicine_returns;
create policy medicine_returns_select_admin
  on public.medicine_returns
  for select
  to authenticated
  using (private.is_admin());

drop policy if exists medicine_returns_update_admin on public.medicine_returns;
create policy medicine_returns_update_admin
  on public.medicine_returns
  for update
  to authenticated
  using (private.is_admin())
  with check (private.is_admin());

grant update (status, rejection_reason, reviewed_by, reviewed_at, collected_at)
  on table public.medicine_returns to authenticated;

drop policy if exists medicine_images_select_admin on storage.objects;
create policy medicine_images_select_admin
  on storage.objects
  for select
  to authenticated
  using (
    bucket_id = 'medicine-images'
    and private.is_admin()
  );
