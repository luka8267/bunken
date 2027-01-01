-- An attachment is staged at a new, owner-scoped object name before this call.
-- Keep displaced objects available for inspection and recovery.
create or replace function public.save_library_item(
    p_item uuid, p_expected timestamptz, p_fields jsonb, p_authors jsonb,
    p_files jsonb, p_collections uuid[] default null
) returns timestamptz language plpgsql security invoker set search_path = '' as $$
declare
    owner_id uuid := auth.uid();
    original public.items%rowtype;
    edited public.items%rowtype;
    file_kind text;
    change jsonb;
    previous text;
    next_path text;
    stamp timestamptz;
begin
    if owner_id is null then raise insufficient_privilege; end if;
    select * into original from public.items where id=p_item and user_id=owner_id for update;
    if not found or original.updated_at is distinct from p_expected
       or original.extra->>'legacy_status'='__bunken_trash_v1__'
       or original.extra ? 'bunken_trash' then
        raise exception 'library_version_conflict' using errcode='PT409';
    end if;

    edited := jsonb_populate_record(original, p_fields);
    stamp := greatest(clock_timestamp(), original.updated_at + interval '1 microsecond');
    update public.items set
        title=edited.title, publication_title=edited.publication_title, year=edited.year,
        volume=edited.volume, issue=edited.issue, pages=edited.pages, publisher=edited.publisher,
        abstract_note=edited.abstract_note, doi=edited.doi, url=edited.url,
        extra=edited.extra, updated_at=stamp
    where id=p_item and user_id=owner_id;
    if not found then raise insufficient_privilege; end if;

    if p_authors is not null then
        insert into public.creators (item_id,creator_type,position,first_name,last_name,literal_name)
        select p_item,'author',n,a->>'first_name',a->>'last_name',a->>'literal_name'
        from jsonb_array_elements(p_authors) with ordinality as names(a,n)
        on conflict (item_id,creator_type,position) do update set
           first_name=excluded.first_name,last_name=excluded.last_name,literal_name=excluded.literal_name;
        delete from public.creators where item_id=p_item and creator_type='author'
          and position>jsonb_array_length(p_authors);
    end if;

    for file_kind,change in select * from jsonb_each(p_files) loop
        next_path := change->>'path';
        previous := change->>'previous';
        if file_kind not in ('pdf','supporting') or next_path is null
           or split_part(next_path,'/',1) <> owner_id::text then
            raise exception 'Invalid file' using errcode='22023';
        end if;
        if previous is null then
            if exists (select from public.attachments where item_id=p_item
                       and kind=file_kind and storage_path is not null) then
                raise exception 'attachment_conflict' using errcode='PT409';
            end if;
            insert into public.attachments (item_id,user_id,kind,storage_path,filename,content_type,title)
            values (p_item,owner_id,file_kind,next_path,change->>'filename',change->>'content_type',change->>'title');
        else
            -- Merged records can have multiple files. Never overwrite an arbitrary one.
            update public.attachments set storage_path=next_path,filename=change->>'filename',
                content_type=change->>'content_type', created_at=stamp
            where item_id=p_item and user_id=owner_id and kind=file_kind and storage_path=previous
              and previous=(select storage_path from public.attachments where item_id=p_item
                       and kind=file_kind and storage_path is not null order by created_at desc,id desc limit 1);
            if not found then raise exception 'attachment_conflict' using errcode='PT409'; end if;
        end if;
    end loop;

    if p_collections is not null then
        if exists (select from unnest(p_collections) v where not exists
            (select from public.collections where id=v and user_id=owner_id)) then
            raise insufficient_privilege;
        end if;
        delete from public.collection_items where item_id=p_item and not (collection_id=any(p_collections));
        delete from public.collection_papers where paper_id::text=original.legacy_paper_id
            and not (collection_id=any(p_collections));
        insert into public.collection_items (item_id,collection_id)
        select p_item, unnest(p_collections) on conflict do nothing;
    end if;
    return stamp;
end $$;

revoke all on function public.save_library_item(uuid,timestamptz,jsonb,jsonb,jsonb,uuid[]) from public, anon;
grant execute on function public.save_library_item(uuid,timestamptz,jsonb,jsonb,jsonb,uuid[]) to authenticated;

-- Use the same author and attachment validation for new records. A reviewed
-- extension request may supply a deterministic ID. Conflicts never edit it.
create or replace function public.create_library_item(
    p_fields jsonb, p_authors jsonb, p_files jsonb default '{}'
) returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
    owner_id uuid := auth.uid();
    item_id uuid := coalesce((p_fields->>'id')::uuid, gen_random_uuid());
    stamp timestamptz;
begin
    if owner_id is null or (p_fields->>'user_id')::uuid is distinct from owner_id then
        raise insufficient_privilege;
    end if;
    if jsonb_typeof(p_authors) is distinct from 'array'
       or jsonb_typeof(p_files) is distinct from 'object' then
        raise exception 'Invalid item' using errcode='22023';
    end if;
    insert into public.items(id,user_id,item_type)
    values (item_id,owner_id,coalesce(p_fields->>'item_type','journalArticle'))
    on conflict (id) do nothing returning updated_at into stamp;
    if not found then return '{}'::jsonb; end if;
    stamp := public.save_library_item(item_id,stamp,p_fields,p_authors,p_files);
    return jsonb_build_object('id',item_id,'updated_at',stamp);
end $$;
revoke all on function public.create_library_item(jsonb,jsonb,jsonb) from public, anon;
grant execute on function public.create_library_item(jsonb,jsonb,jsonb) to authenticated;

-- Extension writes are add-only. Read the version while holding the same row lock.
create or replace function public.add_library_file(p_item uuid, p_kind text, p_file jsonb)
returns timestamptz language plpgsql security invoker set search_path = '' as $$
declare
    stamp timestamptz;
begin
    select updated_at into strict stamp from public.items where id=p_item and user_id=auth.uid() for update;
    return public.save_library_item(p_item, stamp, '{}', null,
        jsonb_build_object(p_kind, p_file - 'previous'));
end $$;
revoke all on function public.add_library_file(uuid,text,jsonb) from public, anon;
grant execute on function public.add_library_file(uuid,text,jsonb) to authenticated;

-- Read only. Storage objects may be shared by multiple items and merge snapshots.
create or replace function public.library_storage_report()
returns table (path text, bytes bigint, uploaded timestamptz, linked boolean, archived boolean)
language sql stable security invoker set search_path = '' as $$
    select o.name, coalesce((o.metadata->>'size')::bigint,0), o.created_at,
        exists(select from public.attachments a where a.user_id=auth.uid() and a.storage_path=o.name)
        or exists(select from public.papers p where p.user_id=auth.uid()
                  and o.name in (p.pdf_path,p.supporting_path)),
        exists(select from public.duplicate_merge_backups b where b.user_id=auth.uid()
             and (strpos(b.keeper_snapshot::text,o.name)>0 or strpos(b.duplicate_snapshot::text,o.name)>0))
    from storage.objects o where o.bucket_id='paper-pdfs'
        and split_part(o.name,'/',1)=auth.uid()::text
        and split_part(o.name,'/',2) in ('pdfs','supporting')
$$;
revoke all on function public.library_storage_report() from public, anon;
grant execute on function public.library_storage_report() to authenticated;
