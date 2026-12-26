-- =============================================================================
-- ELVARA — Migration 002: Step 6 Admin Management & Audit Columns
-- =============================================================================
-- Run this non-destructive script in Supabase SQL Editor.
-- Adds admin review & collection audit fields to `public.medicine_returns`
-- and adds admin RLS policies for future Supabase Auth JWT sessions.
-- =============================================================================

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

-- Ensure trigger permits admins in future Supabase Auth JWT sessions while
-- continuing to block standard users from changing status or ownership.
create or replace function public.prevent_return_status_tampering()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_is_admin boolean := false;
begin
  if current_user in ('anon', 'authenticated') then
    select exists (
      select 1 from public.users u
      where u.id = (select auth.uid()) and u.role = 'admin'
    ) into v_is_admin;

    if not v_is_admin then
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
  end if;
  return new;
end;
$$;

-- Least-privilege admin RLS policies (for future Supabase Auth JWT sessions)
drop policy if exists users_select_admin on public.users;
create policy users_select_admin
  on public.users
  for select
  to authenticated
  using (
    exists (
      select 1 from public.users me
      where me.id = (select auth.uid()) and me.role = 'admin'
    )
  );

drop policy if exists medicine_returns_select_admin on public.medicine_returns;
create policy medicine_returns_select_admin
  on public.medicine_returns
  for select
  to authenticated
  using (
    exists (
      select 1 from public.users me
      where me.id = (select auth.uid()) and me.role = 'admin'
    )
  );

drop policy if exists medicine_returns_update_admin on public.medicine_returns;
create policy medicine_returns_update_admin
  on public.medicine_returns
  for update
  to authenticated
  using (
    exists (
      select 1 from public.users me
      where me.id = (select auth.uid()) and me.role = 'admin'
    )
  )
  with check (
    exists (
      select 1 from public.users me
      where me.id = (select auth.uid()) and me.role = 'admin'
    )
  );

grant update (status, rejection_reason, reviewed_by, reviewed_at, collected_at)
  on table public.medicine_returns to authenticated;

drop policy if exists medicine_images_select_admin on storage.objects;
create policy medicine_images_select_admin
  on storage.objects
  for select
  to authenticated
  using (
    bucket_id = 'medicine-images'
    and exists (
      select 1 from public.users me
      where me.id = (select auth.uid()) and me.role = 'admin'
    )
  );
