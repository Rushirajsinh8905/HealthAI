-- One-time bootstrap for an EMPTY Supabase development project.
-- Requires pgvector in the extensions schema and Supabase's built-in roles.
begin;
create extension if not exists vector with schema extensions;

create table public.daily_logs (
    user_id uuid not null references auth.users(id) on delete cascade,
    date date not null,
    physical_score real not null check (physical_score between 0 and 40),
    mental_score real not null check (mental_score between 0 and 15),
    diet_score real not null check (diet_score between 0 and 25),
    risk_score real not null check (risk_score between 0 and 15),
    chronic_score real not null check (chronic_score between 0 and 5),
    primary key (user_id, date)
);
alter table public.daily_logs enable row level security;
revoke all on public.daily_logs from public, anon, authenticated;
grant select, insert, update, delete on public.daily_logs to authenticated;
create policy own_logs on public.daily_logs for all to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

create table public.health_embeddings (
    user_id uuid not null references auth.users(id) on delete cascade,
    chunk_type text not null check (chunk_type in ('daily_log','recommendation','profile','medication')),
    chunk_key text not null,
    chunk_date date,
    content text not null,
    embedding extensions.vector(768) not null,
    primary key (user_id, chunk_type, chunk_key)
);
alter table public.health_embeddings enable row level security;
revoke all on public.health_embeddings from public, anon, authenticated;
grant usage on schema extensions to service_role;
grant select, insert, update, delete on public.health_embeddings to service_role;

-- Only the API's service role calls this after verifying the session.
create function public.match_health_embeddings(
    query_embedding extensions.vector(768), match_user_id uuid, match_count integer default 5
) returns table(user_id uuid, chunk_type text, chunk_date date, content text, similarity double precision)
language sql stable security invoker set search_path = '' as $$
    select e.user_id, e.chunk_type, e.chunk_date, e.content,
           1 - (e.embedding operator(extensions.<=>) query_embedding)
    from public.health_embeddings e
    where e.user_id = match_user_id
    order by e.embedding operator(extensions.<=>) query_embedding, e.chunk_type, e.chunk_key
    limit least(10, greatest(1, coalesce(match_count, 5)))
$$;
revoke all on function public.match_health_embeddings(extensions.vector, uuid, integer)
    from public, anon, authenticated;
grant execute on function public.match_health_embeddings(extensions.vector, uuid, integer) to service_role;
commit;
