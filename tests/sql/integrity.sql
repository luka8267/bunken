-- psql -X -v ON_ERROR_STOP=1 -f tests/sql/integrity.sql in an EMPTY disposable PostgreSQL database only.
\set ON_ERROR_STOP 1
begin;
set local client_min_messages = warning;
create role authenticated;
create role anon;
create role service_role;
create schema auth;
create schema storage;
create table auth.users(id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$select current_setting('test.uid')::uuid$$;
create table storage.objects(bucket_id text,name text,metadata jsonb,created_at timestamptz default now(),
                             version text default 'v1', archived_at timestamptz, is_delete_marker boolean);
grant usage on schema auth,storage to authenticated;
grant select on storage.objects to authenticated;
create table public.papers(id uuid primary key,user_id uuid,title text,authors text,journal text,year int,doi text,
                           display_order int,status text,notes text,url text,pdf_path text,supporting_path text);
create table public.profiles(id uuid);
create table public.tags(id bigint,user_id uuid,name text);
create table public.paper_tags(paper_id uuid,tag_id bigint);
\ir ../../supabase/migrations/202605140002_zotero_phase0_audit_and_documents.sql
\ir ../../supabase/migrations/202605140004_add_collections.sql
\ir ../../supabase/migrations/202605160001_restore_normalized_items_security.sql
\ir ../../supabase/migrations/202605170002_add_item_publication_metadata.sql
\ir ../../supabase/migrations/20260517113913_add_document_citation_context_text.sql
\ir ../../supabase/migrations/20260521001351_add_duplicate_merge_backups.sql
\ir ../../supabase/migrations/20260521001605_grant_duplicate_merge_backups_access.sql
\ir ../../supabase/migrations/20260524232031_add_pdf_annotations.sql
insert into public.profiles values ('00000000-0000-4000-8000-000000000001');
\ir ../../supabase/migrations/20270101025225_backup_before_integrity.sql
do $$
begin
    assert (select count(*) from bunken_backups.library_before_integrity_20270101)=15;
    assert (select count(*) from bunken_backups.library_before_integrity_20270101 b
            cross join lateral jsonb_populate_recordset(null::public.profiles,b.snapshot) p
            where b.relation_name='profiles' and p.id='00000000-0000-4000-8000-000000000001')=1;
    assert not has_table_privilege('authenticated','bunken_backups.library_before_integrity_20270101','SELECT');
    assert not has_table_privilege('anon','bunken_backups.library_before_integrity_20270101','SELECT');
end $$;
\ir ../../supabase/migrations/20270101025306_word_sync.sql
\ir ../../supabase/migrations/20270101025326_library_write.sql
grant select on public.profiles,public.papers,public.paper_tags to authenticated;
\ir ../../supabase/migrations/20270101075553_bunken_drive_backup.sql
do $$
begin
    assert not has_function_privilege('anon','public.bunken_backup_export()','execute');
    assert not has_function_privilege('anon','public.bunken_backup_structure()','execute');
    assert not has_table_privilege('anon','public.bunken_backup_status','select');
    assert not has_table_privilege('authenticated','bunken_backups.structure_before_drive_20270101','select');
    assert (select jsonb_array_length(columns)>15 and jsonb_array_length(routines)>0
            from bunken_backups.structure_before_drive_20270101);
    assert not (select prosecdef from pg_proc where oid='public.bunken_backup_export()'::regprocedure);
end $$;
insert into auth.users values ('00000000-0000-4000-8000-000000000001'),('00000000-0000-4000-8000-000000000002');
set local test.uid='00000000-0000-4000-8000-000000000001';
insert into storage.objects(bucket_id,name,metadata) values ('paper-pdfs',auth.uid()::text||'/pdfs/a.pdf','{"size":12}');
insert into storage.objects(bucket_id,name,metadata,is_delete_marker) values
    ('paper-pdfs',auth.uid()::text||'/removed.pdf','{"size":8}',true),
    ('elsewhere',auth.uid()::text||'/other.pdf','{"size":8}',false);
-- Simulate the exact failure of the old multi-request synchronization.
create function public.fail_removal() returns trigger language plpgsql as $$
begin
    if current_setting('test.fail',true)='yes' then raise exception 'simulated removal failure'; end if;
    return old;
end $$;
create trigger fail_removal before delete on public.document_citations for each row execute function public.fail_removal();
set local role authenticated;
do $$
declare
    paper uuid;
    folder uuid;
    vers timestamptz;
    sync_time timestamptz;
    old_rows jsonb := '[{"citation_key":"old","word_control_id":"1","citation_items":[{"paperId":"legacy"}],
                          "rendered_text":"1","context_text":"","sort_order":1}]';
    new_rows jsonb := jsonb_set(old_rows,'{0,citation_key}','"new"');
    result jsonb;
    file jsonb := jsonb_build_object('path',auth.uid()::text||'/pdfs/a.pdf');
begin
    insert into public.items(user_id,title,extra) select auth.uid(),'A',jsonb_build_object('legacy_display_order',n)
        from generate_series(1,1000) n;
    insert into public.items(user_id,title,legacy_paper_id) values (auth.uid(),'Final','legacy')
        returning id,updated_at into paper,vers;
    insert into public.tags values (7,auth.uid(),'Science');
    insert into public.item_tags(item_id,tag_id) values (paper,'7');
    insert into public.collections(user_id,name) values (auth.uid(),'Lab') returning id into folder;
    insert into public.collection_items(item_id,collection_id) values(paper,folder);
    assert (select count(*) from public.search_word_library('','',''))=1001;
    assert (select id from public.search_word_library('Final','sci','Lab'))='legacy';

    result := public.sync_word_document('doc','Title','apa','ja',old_rows,false,null);
    sync_time := (result->>'syncedAt')::timestamptz;
    assert result->>'citationCount'='1';
    assert public.sync_word_document('doc','Title','apa','ja',old_rows,false,null)=result;
    perform set_config('test.fail','yes',true);
    begin
        perform public.sync_word_document('doc','Edited','apa','ja',new_rows,false,sync_time);
        raise exception 'expected deletion failure';
    exception when raise_exception then
        if sqlerrm <> 'simulated removal failure' then raise; end if;
    end;
    assert (select title from public.documents)='Title';
    assert (select citation_key from public.document_citations)='old';
    perform set_config('test.fail','no',true);
    result := public.sync_word_document('doc','Edited','apa','ja',new_rows,false,sync_time);
    begin
        perform public.sync_word_document('doc','Title','apa','ja',old_rows,false,sync_time);
        raise exception 'stale version was accepted';
    exception when sqlstate 'PT409' then null; end;
    assert (select citation_key from public.document_citations)='new';
    perform public.sync_word_document('doc','Edited','apa','ja','[]',true,(result->>'syncedAt')::timestamptz);
    assert not exists(select from public.document_citations);
    select jsonb_agg(jsonb_set(jsonb_set(old_rows->0,'{sort_order}',to_jsonb(n)),
                     '{citation_key}',to_jsonb('ref_'||n)) order by n)
    into new_rows from generate_series(1,1001) n;
    select updated_at into sync_time from public.documents;
    result := public.sync_word_document('doc','Edited','apa','ja',new_rows,false,sync_time);
    assert (select count(*) from public.document_citations)=1001;
    sync_time := (result->>'syncedAt')::timestamptz;
    assert (select updated_at from public.documents)=sync_time;
    update public.document_citations set context_text='manual' where sort_order=1;
    assert (select updated_at from public.documents)>sync_time;
    begin
        perform public.sync_word_document('doc','Title','apa','ja',old_rows,false,sync_time);
        raise exception 'ignored a manual citation edit';
    exception when sqlstate 'PT409' then null; end;
    select updated_at into sync_time from public.documents;
    update public.documents set citation_style='nature';
    assert (select updated_at from public.documents)>sync_time;
    begin
        perform public.save_library_item(paper,vers,'{"title":"Partial"}','[{}]','{}');
        raise exception 'invalid author accepted';
    exception when check_violation then null; end;
    assert (select title from public.items where id=paper)='Final';
    vers := public.save_library_item(paper,vers,'{"title":"Edited"}','[{"literal_name":"Alice"}]',
                                     jsonb_build_object('pdf',file),'{}');
    assert not exists(select from public.collection_items);
    assert (select literal_name from public.creators)='Alice';
    assert (select linked and bytes=12 from public.library_storage_report());
    begin
        perform public.add_library_file(paper,'pdf',file);
        raise exception 'overwrote existing file';
    exception when sqlstate 'PT409' then null; end;
    begin
        perform public.save_library_item(paper,vers,'{"title":"bad"}','[]',
            jsonb_build_object('pdf',file||'{"previous":"stale"}'));
        raise exception 'stale attachment accepted';
    exception when sqlstate 'PT409' then null; end;
    assert (select literal_name from public.creators)='Alice';
    assert (select title from public.items where id=paper)='Edited';
    begin
        perform public.create_library_item(jsonb_build_object('user_id',auth.uid(),'title','Incomplete'), '[{}]');
        raise exception 'incomplete creation accepted';
    exception when check_violation then null; end;
    assert not exists(select from public.items where title='Incomplete');
    result := public.create_library_item(jsonb_build_object('user_id',auth.uid(),'title','Created'),
        '[{"first_name":"Leo","last_name":"Lo Presti"}]',jsonb_build_object('pdf',file));
    assert (select updated_at from public.items where id=(result->>'id')::uuid)=(result->>'updated_at')::timestamptz;
    assert (select last_name from public.creators where item_id=(result->>'id')::uuid)='Lo Presti';
    assert (select storage_path from public.attachments where item_id=(result->>'id')::uuid)=file->>'path';
    assert public.create_library_item(jsonb_build_object('id',result->>'id','user_id',auth.uid(),'title','Changed'),
        '[]')='{}'::jsonb;
    assert (select title from public.items where id=(result->>'id')::uuid)='Created';
    begin
        perform public.create_library_item('{"user_id":"00000000-0000-4000-8000-000000000002"}','[]');
        raise exception 'cross-account insert accepted';
    exception when insufficient_privilege then null; end;
    result := public.bunken_backup_export();
    assert result->>'owner'=auth.uid()::text;
    assert (select count(*) from jsonb_object_keys(result->'tables'))=15;
    assert (select count(*) from jsonb_object_keys(public.bunken_backup_structure()))=15;
    assert jsonb_array_length(result#>'{tables,items}')=1002;
    assert jsonb_array_length(result#>'{tables,document_citations}')=1001;
    assert result#>>'{tables,profiles,0,id}'=auth.uid()::text;
    assert result#>>'{objects,0,name}'=file->>'path';
    assert jsonb_array_length(result->'objects')=1;
    insert into public.bunken_backup_status(user_id,file_count,succeeded_at) values (auth.uid(),1,now());
    insert into public.bunken_backup_status(user_id,error_code) values (auth.uid(),'repository')
        on conflict(user_id) do update set error_code=excluded.error_code;
    assert (select succeeded_at is not null and error_code='repository' from public.bunken_backup_status);
    perform set_config('test.uid','00000000-0000-4000-8000-000000000002',true);
    result := public.bunken_backup_export();
    assert result->>'owner'=auth.uid()::text;
    assert not exists(select from jsonb_each(result->'tables') where value<>'[]'::jsonb);
    assert result->'objects'='[]'::jsonb;
    assert not exists(select from public.bunken_backup_status);
    begin
        insert into public.bunken_backup_status(user_id) values ('00000000-0000-4000-8000-000000000001');
        raise exception 'cross-account backup status write accepted';
    exception when insufficient_privilege then null; end;
    assert not exists(select from public.search_word_library('','',''));
    assert not exists(select from public.library_storage_report());
    begin
        perform public.save_library_item(paper,vers,'{"title":"bad"}',null,'{}');
        raise exception 'cross-account edit accepted';
    exception when sqlstate 'PT409' then null; end;
    begin
        perform public.sync_word_document('doc','Title','apa','ja',old_rows,false,null);
        raise exception 'cross-account citation accepted';
    exception when invalid_parameter_value then null; end;
    assert not exists(select from public.documents);
end $$;
rollback;
