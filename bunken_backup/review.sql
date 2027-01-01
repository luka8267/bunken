-- Run psql -X -f review.sql inside a new restore folder, against an isolated
-- copy of the matching application schema. All work is session-local.
\set ON_ERROR_STOP on
begin;
set local search_path = pg_catalog, pg_temp;
create temp table backup_lines (line_no bigserial primary key, value text);
-- JSON control characters are escaped. Preserve quotes, Japanese and backslashes.
\copy pg_temp.backup_lines(value) from 'library.json' with (format csv, delimiter E'\x01', quote E'\x02', encoding 'UTF8')
create temp table backup_source as
    select string_agg(value, E'\n' order by line_no)::jsonb as payload from pg_temp.backup_lines;
create temp table backup_review (relation text, records bigint);
do $$
declare
    payload jsonb := (select s.payload from pg_temp.backup_source s);
    relation_name text;
    n bigint;
begin
    if payload->>'format' is distinct from '1' or jsonb_typeof(payload->'tables') is distinct from 'object' then
        raise exception 'Unsupported snapshot';
    end if;
    foreach relation_name in array array[
        'profiles','papers','items','creators','attachments','tags','paper_tags',
        'item_tags','collections','collection_papers','collection_items','documents',
        'document_citations','pdf_annotations','duplicate_merge_backups'
    ] loop
        if jsonb_typeof(payload->'tables'->relation_name) is distinct from 'array' then
            raise exception 'Missing table %', relation_name;
        end if;
        execute format('create temp table %I as select * from jsonb_populate_recordset(null::public.%I, $1)',
                       'recovered_' || relation_name, relation_name)
            using payload->'tables'->relation_name;
        get diagnostics n = row_count;
        insert into pg_temp.backup_review values (relation_name, n);
    end loop;
end $$;
select * from pg_temp.backup_review order by relation;
-- For a manual review add SELECTs on pg_temp.recovered_items etc. here.
-- Do not change this to a production overwrite.
rollback;
