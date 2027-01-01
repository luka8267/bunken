// These are the only application tables exported. Fail closed on schema drift.
export const TABLES = [
  "profiles",
  "papers",
  "items",
  "creators",
  "attachments",
  "tags",
  "paper_tags",
  "item_tags",
  "collections",
  "collection_papers",
  "collection_items",
  "documents",
  "document_citations",
  "pdf_annotations",
  "duplicate_merge_backups",
  "bunken_backup_status",
];

export const KEY_SQL = `
select decrypted_secret as recovery
from vault.decrypted_secrets
where name = 'bunken_admin_recovery_v1'`;

// Each incarnation of an object has its own opaque identity. Never put a path or email in Drive metadata.
const inventory = `
  select encode(extensions.digest(jsonb_build_array(
             bucket_id, name, version, metadata->>'eTag', metadata->>'size', updated_at at time zone 'UTC'
           )::text, 'sha256'), 'hex') as id,
         bucket_id as bucket, name, version, metadata->>'eTag' as etag,
         (metadata->>'size')::bigint as bytes, owner_id, created_at, updated_at,
         metadata->>'mimetype' as mimetype, user_metadata
    from storage.objects
   where archived_at is null and not coalesce(is_delete_marker, false)`;

export const OBJECT_SQL = `select * from (${inventory}) o where id=$1`;

// One read-only statement for the whole restore point, including every tenant, join table and live object.
// Rows are kept as the original Postgres JSON text so JS never rounds numeric values before encryption.
const rows = TABLES.map((name) =>
  `'${name}', coalesce((select jsonb_agg(t) from public."${name}" t), '[]'::jsonb)`
).join(",\n");

export const SNAPSHOT_SQL = `
with objects as materialized (${inventory}),
links(path) as (
  select pdf_path from public.papers union select supporting_path from public.papers
  union select storage_path from public.attachments
),
missing as (
  select path from links where nullif(path,'') is not null and not exists (
    select 1 from objects where bucket = 'paper-pdfs' and name=path)
),
catalog as (
  select jsonb_build_object(
    'version', current_setting('server_version'),
    'tables', (select jsonb_agg(c.relname order by c.relname) from pg_class c
               where c.relnamespace = 'public'::regnamespace and c.relkind in ('r','p') and not c.relispartition),
    'columns', (select jsonb_agg(to_jsonb(c) order by table_name, ordinal_position)
                from information_schema.columns c where table_schema='public'),
    'constraints', (select jsonb_agg(jsonb_build_object('table',conrelid::regclass::text,
                    'name',conname,'def',pg_get_constraintdef(oid))) from pg_constraint
                    where connamespace='public'::regnamespace),
    'indexes', (select jsonb_agg(i) from pg_indexes i where schemaname='public'),
    'sequences', (select jsonb_agg(s) from pg_sequences s where schemaname='public'),
    'policies', (select jsonb_agg(p) from pg_policies p where schemaname='public'),
    'rls', (select jsonb_object_agg(relname,relrowsecurity) from pg_class
            where relnamespace='public'::regnamespace and relkind in ('r','p')),
    'views', (select jsonb_agg(v) from pg_views v where schemaname='public'),
    'triggers', (select jsonb_agg(pg_get_triggerdef(t.oid)) from pg_trigger t join pg_class c on c.oid=t.tgrelid
                 where c.relnamespace='public'::regnamespace and not t.tgisinternal),
    'routines', (select jsonb_agg(pg_get_functiondef(p.oid)) from pg_proc p
                  where p.pronamespace='public'::regnamespace and p.prokind in ('f','p')
                  and not exists (select from pg_depend d where d.classid='pg_proc'::regclass
                                and d.objid=p.oid and d.deptype='e'))
  ) as data
)
select jsonb_build_object(
  'format', 1,
  'capturedAt', statement_timestamp(),
  'tables', jsonb_build_object(${rows}),
  'accounts', coalesce((select jsonb_agg(a order by a.id) from (
     select id, email, phone, created_at, email_confirmed_at, deleted_at, is_anonymous
     from auth.users) a), '[]'::jsonb),
  'buckets', coalesce((select jsonb_agg(b) from (
     select id, name, public, file_size_limit, allowed_mime_types, versioning_status from storage.buckets
  ) b), '[]'::jsonb),
  'objects', coalesce((select jsonb_agg(o order by o.id) from objects o), '[]'::jsonb),
  'missing', coalesce((select jsonb_agg(path order by path) from missing), '[]'::jsonb),
  'schema', (select data from catalog)
)::text as snapshot`;
