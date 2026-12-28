-- =============================================================================
-- ELVARA — Migration 003: Fix 42501 on medicine_returns updates via backend
-- =============================================================================
-- ROOT CAUSE:
--   In Migration 002, schema `private` and `private.is_admin()` had privileges
--   revoked from PUBLIC and granted only to `authenticated`.
--   `public.prevent_return_status_tampering()` runs as SECURITY INVOKER with:
--     if current_user in ('anon', 'authenticated') and not private.is_admin() then
--   PostgreSQL does not guarantee left-to-right short-circuit evaluation for
--   AND in SQL expressions, so backend requests running as `service_role`
--   triggered:
--     42501: permission denied for schema private
--
-- FIX (least privilege — no extra grants, RLS unchanged):
--   Return early when `current_user` is not in ('anon', 'authenticated') so
--   PL/pgSQL never plans or evaluates `private.is_admin()` for `service_role`
--   (or `postgres`). All restrictions for `anon` and non-admin `authenticated`
--   callers remain 100% intact.
--
-- NOTE: Non-destructive. Does not modify existing rows, tables, or RLS policies.
-- =============================================================================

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

revoke execute on function public.prevent_return_status_tampering() from public, anon, authenticated;
