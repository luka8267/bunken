-- Operator-only structure reference before the first Drive backup is possible.
-- Keep this and the previous 15-table rollback point inside the private schema.
create schema if not exists bunken_backups;
create table bunken_backups.structure_before_drive_20270101 as
select statement_timestamp() as captured_at,
    (select jsonb_agg(to_jsonb(c)) from information_schema.columns c
        where table_schema = 'public') as columns,
    (select jsonb_object_agg(k.conrelid::regclass::text || '.' || k.conname, pg_get_constraintdef(k.oid))
        from pg_constraint k where k.connamespace = 'public'::regnamespace) as constraints,
    (select jsonb_object_agg(indexname, indexdef) from pg_indexes where schemaname = 'public') as indexes,
    (select jsonb_agg(to_jsonb(p)) from pg_policies p where schemaname = 'public') as policies,
    (select jsonb_object_agg(viewname, definition) from pg_views where schemaname = 'public') as views,
    (select jsonb_agg(pg_get_triggerdef(t.oid)) from pg_trigger t join pg_class c on c.oid = t.tgrelid
        where c.relnamespace = 'public'::regnamespace and not t.tgisinternal) as triggers,
    (select jsonb_agg(pg_get_functiondef(p.oid)) from pg_proc p
        where p.pronamespace = 'public'::regnamespace and p.prokind in ('f','p')
        and not exists (select from pg_depend d where d.classid = 'pg_proc'::regclass
                        and d.objid = p.oid and d.deptype = 'e')) as routines;
revoke all on bunken_backups.structure_before_drive_20270101 from public, anon, authenticated, service_role;
alter table bunken_backups.structure_before_drive_20270101 enable row level security;

-- No elevated API, storage writes or token storage. One statement, one MVCC snapshot.
-- The backup belongs to the caller. RLS also applies to all joined tables.
create function public.bunken_backup_export()
returns jsonb language sql stable security invoker set search_path = '' as $$
    with me as (select auth.uid() as uid),
    my_items as (select t.* from public.items t, me where t.user_id = me.uid),
    my_papers as (select t.* from public.papers t, me where t.user_id = me.uid),
    my_tags as (select t.* from public.tags t, me where t.user_id = me.uid),
    my_collections as (select t.* from public.collections t, me where t.user_id = me.uid),
    my_documents as (select t.* from public.documents t, me where t.user_id = me.uid),
    relations(name, rows) as (
        select 'profiles', jsonb_agg(t order by t.id) from public.profiles t, me where t.id = me.uid
        union all select 'papers', jsonb_agg(t order by t.id) from my_papers t
        union all select 'items', jsonb_agg(t order by t.id) from my_items t
        union all select 'creators', jsonb_agg(t order by t.id) from public.creators t
            join my_items i on i.id = t.item_id
        union all select 'attachments', jsonb_agg(t order by t.id) from public.attachments t
            join my_items i on i.id = t.item_id and i.user_id = t.user_id
        union all select 'tags', jsonb_agg(t order by t.id) from my_tags t
        union all select 'paper_tags', jsonb_agg(t order by t.paper_id, t.tag_id) from public.paper_tags t
            join my_papers p on p.id = t.paper_id join my_tags g on g.id = t.tag_id
        union all select 'item_tags', jsonb_agg(t order by t.item_id, t.tag_id) from public.item_tags t
            join my_items i on i.id = t.item_id join my_tags g on g.id::text = t.tag_id::text
        union all select 'collections', jsonb_agg(t order by t.id) from my_collections t
        union all select 'collection_papers', jsonb_agg(t order by t.collection_id, t.paper_id)
            from public.collection_papers t join my_collections c on c.id = t.collection_id
            join my_papers p on p.id = t.paper_id
        union all select 'collection_items', jsonb_agg(t order by t.collection_id, t.item_id)
            from public.collection_items t join my_collections c on c.id = t.collection_id
            join my_items i on i.id = t.item_id
        union all select 'documents', jsonb_agg(t order by t.id) from my_documents t
        union all select 'document_citations', jsonb_agg(t order by t.id) from public.document_citations t
            join my_documents d on d.id = t.document_id
        union all select 'pdf_annotations', jsonb_agg(t order by t.id)
            from public.pdf_annotations t, me where t.user_id = me.uid
        union all select 'duplicate_merge_backups', jsonb_agg(t order by t.id)
            from public.duplicate_merge_backups t, me where t.user_id = me.uid
    )
    select jsonb_build_object(
        'format', 1, 'owner', me.uid, 'captured_at', statement_timestamp(),
        'tables', (select jsonb_object_agg(name, coalesce(rows, '[]'::jsonb)) from relations),
        'objects', coalesce((select jsonb_agg(jsonb_build_object(
            'name', o.name, 'version', o.version, 'size', (o.metadata->>'size')::bigint,
            'etag', o.metadata->>'eTag', 'type', o.metadata->>'mimetype'
        ) order by o.name) from storage.objects o
        where o.bucket_id = 'paper-pdfs' and split_part(o.name, '/', 1) = me.uid::text
            and (to_jsonb(o)->>'archived_at') is null
            and not coalesce((to_jsonb(o)->>'is_delete_marker')::boolean, false)), '[]'::jsonb)
    ) from me where me.uid is not null
$$;

-- A portable structure inventory for non-admins. Full DDL is an optional
-- operator-side pg_dump. Never expose SECURITY DEFINER routine bodies or defaults.
create function public.bunken_backup_structure()
returns jsonb language sql stable security invoker set search_path = '' as $$
    select jsonb_object_agg(c.relname, jsonb_build_object(
        'rls', c.relrowsecurity,
        'columns', (select jsonb_agg(jsonb_build_object(
            'name', a.attname, 'type', pg_catalog.format_type(a.atttypid,a.atttypmod),
            'not_null', a.attnotnull
        ) order by a.attnum) from pg_catalog.pg_attribute a
            where a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped),
        'constraints', (select jsonb_object_agg(k.conname, pg_catalog.pg_get_constraintdef(k.oid))
            from pg_catalog.pg_constraint k where k.conrelid = c.oid),
        'indexes', (select jsonb_object_agg(i.indexname, i.indexdef)
            from pg_catalog.pg_indexes i where i.schemaname = 'public' and i.tablename = c.relname)
    )) from pg_catalog.pg_class c
    where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p')
        and c.relname in ('profiles','papers','items','creators','attachments','tags',
            'paper_tags','item_tags','collections','collection_papers','collection_items',
            'documents','document_citations','pdf_annotations','duplicate_merge_backups')
        and auth.uid() is not null and has_table_privilege(c.oid, 'SELECT')
$$;

revoke all on function public.bunken_backup_export() from public, anon;
revoke all on function public.bunken_backup_structure() from public, anon;
grant execute on function public.bunken_backup_export() to authenticated;
grant execute on function public.bunken_backup_structure() to authenticated;

-- Status is self-reported, not an authorization or audit mechanism.
-- No content, storage names, Drive links, tokens or error text.
create table public.bunken_backup_status (
    user_id uuid primary key references auth.users(id) on delete cascade,
    attempted_at timestamptz not null default now(),
    succeeded_at timestamptz,
    structure_at timestamptz,
    file_count integer check (file_count >= 0),
    missing_count integer not null default 0 check (missing_count >= 0),
    error_code text check (error_code in ('source','storage','repository','structure',
        'verify','retention','missing','status','auth','setup'))
);
alter table public.bunken_backup_status enable row level security;
revoke all on public.bunken_backup_status from public, anon, authenticated;
grant select, insert, update on public.bunken_backup_status to authenticated;
create policy backup_status_own on public.bunken_backup_status to authenticated
    using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
