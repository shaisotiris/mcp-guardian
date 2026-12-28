-- Run in the Supabase SQL editor. The backend writes with the service key; the anon role can only read.
create table if not exists public.servers (
  name        text primary key,
  endpoint    text,
  repo_url    text,
  license     text,
  stars       integer default 0,
  description text default '',
  score       integer not null,
  level       text not null check (level in ('low', 'medium', 'high')),
  breakdown   jsonb not null default '{}'::jsonb,
  reasons     jsonb not null default '[]'::jsonb,
  updated_at  timestamptz not null default now()
);

create index if not exists servers_level_idx on public.servers (level);
create index if not exists servers_score_idx on public.servers (score desc);

alter table public.servers enable row level security;
create policy "public read" on public.servers for select using (true);
