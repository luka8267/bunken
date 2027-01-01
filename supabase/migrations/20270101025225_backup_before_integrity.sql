-- Pre-release snapshot stays in the same project's private backup schema.
-- Includes application rows and Storage object paths, never Auth or file contents.
-- For selective recovery, review rows in a separate transaction with
-- jsonb_populate_recordset(null::public.items, snapshot) for relation_name='items'.
-- Do not replay a whole snapshot over later work.
create schema if not exists bunken_backups;
create table bunken_backups.library_before_integrity_20270101 (
    relation_name text primary key,
    captured_at timestamptz not null default statement_timestamp(),
    snapshot jsonb not null check (jsonb_typeof(snapshot) = 'array')
);
revoke all on bunken_backups.library_before_integrity_20270101 from public, anon, authenticated, service_role;
alter table bunken_backups.library_before_integrity_20270101 enable row level security;

-- One statement gives all relations the same MVCC snapshot.
insert into bunken_backups.library_before_integrity_20270101 (relation_name, snapshot)
select 'profiles', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.profiles t
union all
select 'papers', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.papers t
union all
select 'items', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.items t
union all
select 'creators', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.creators t
union all
select 'attachments', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.attachments t
union all
select 'tags', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.tags t
union all
select 'paper_tags', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.paper_tags t
union all
select 'item_tags', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.item_tags t
union all
select 'collections', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.collections t
union all
select 'collection_papers', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.collection_papers t
union all
select 'collection_items', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.collection_items t
union all
select 'documents', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.documents t
union all
select 'document_citations', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.document_citations t
union all
select 'pdf_annotations', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.pdf_annotations t
union all
select 'duplicate_merge_backups', coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from public.duplicate_merge_backups t;
