-- Apply after backup, before deploying the new Word API. No backfill.
-- A saved timestamp identifies a specific document snapshot. A retry after a
-- lost response is safe if the requested snapshot is already the current one.
create or replace function public.sync_word_document(
    p_word_id text, p_title text, p_style text, p_locale text,
    p_citations jsonb, p_allow_empty boolean, p_expected timestamptz
) returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
    owner_id uuid := auth.uid();
    doc public.documents%rowtype;
    created boolean;
    stamp timestamptz;
    saved_count integer;
begin
    if owner_id is null then raise insufficient_privilege; end if;
    if nullif(btrim(p_word_id), '') is null or jsonb_typeof(p_citations) is distinct from 'array'
       or (jsonb_array_length(p_citations) = 0 and p_allow_empty is not true)
       or exists (
           select 1 from jsonb_array_elements(p_citations) c
           where nullif(c->>'citation_key', '') is null
              or jsonb_typeof(c->'citation_items') is distinct from 'array'
              or jsonb_array_length(c->'citation_items') = 0
       ) then raise exception 'Invalid citation snapshot' using errcode='22023'; end if;

    -- The unique key serializes simultaneous first saves, including absent rows.
    insert into public.documents(user_id, word_document_id)
    values (owner_id, p_word_id) on conflict (user_id, word_document_id) do nothing;
    created := found;
    select * into strict doc from public.documents
    where user_id=owner_id and word_document_id=p_word_id for update;

    if (created and p_expected is not null) or
       (not created and doc.updated_at is distinct from p_expected) then
        if not created and doc.title=p_title and doc.citation_style=p_style and doc.locale=p_locale
           and (select coalesce(jsonb_agg(jsonb_build_object(
                'citation_key', citation_key, 'citation_items', citation_items,
                'word_control_id', word_control_id, 'rendered_text', rendered_text,
                'context_text', context_text, 'sort_order', sort_order
           ) order by sort_order, citation_key), '[]'::jsonb)
           from public.document_citations where document_id=doc.id) = p_citations then
            return jsonb_build_object('synced', true, 'documentId', doc.id,
                'citationCount', jsonb_array_length(p_citations), 'syncedAt', doc.updated_at);
        end if;
        raise exception 'word_version_conflict' using errcode='PT409';
    end if;

    if exists (
        select 1 from jsonb_array_elements(p_citations) c
        cross join lateral jsonb_array_elements(c->'citation_items') i
        where not exists (
          select from public.items p where p.user_id=owner_id
            and coalesce(p.legacy_paper_id, p.id::text)=i->>'paperId'
            and p.extra->>'legacy_status' is distinct from '__bunken_trash_v1__'
        )
    ) then raise exception 'Unavailable reference' using errcode='22023'; end if;

    stamp := greatest(clock_timestamp(), doc.updated_at + interval '1 microsecond');
    insert into public.document_citations as dest (
        document_id,citation_key,word_control_id,citation_items,rendered_text,context_text,sort_order,updated_at
    ) select doc.id,citation_key,word_control_id,citation_items,rendered_text,context_text,sort_order,stamp
      from jsonb_to_recordset(p_citations) as row_data(
          citation_key text, word_control_id text, citation_items jsonb,
          rendered_text text, context_text text, sort_order integer)
    on conflict (document_id,citation_key) do update set
        word_control_id=excluded.word_control_id, citation_items=excluded.citation_items,
        rendered_text=excluded.rendered_text, context_text=excluded.context_text,
        sort_order=excluded.sort_order, updated_at=excluded.updated_at;
    get diagnostics saved_count = row_count;
    delete from public.document_citations where document_id=doc.id
      and citation_key not in (select c->>'citation_key' from jsonb_array_elements(p_citations) c);
    if saved_count <> jsonb_array_length(p_citations) or
       (select count(*) from public.document_citations where document_id=doc.id) <> saved_count then
        raise exception 'Incomplete citation replacement';
    end if;
    update public.documents set title=p_title, citation_style=p_style, locale=p_locale, updated_at=stamp
    where id=doc.id and user_id=owner_id;
    if not found then raise insufficient_privilege; end if;
    return jsonb_build_object('synced',true,'documentId',doc.id,'citationCount',saved_count,'syncedAt',stamp);
end $$;

revoke all on function public.sync_word_document(text,text,text,text,jsonb,boolean,timestamptz) from public, anon;
grant execute on function public.sync_word_document(text,text,text,text,jsonb,boolean,timestamptz) to authenticated;

-- Restrict matches before paging. Match both generations of membership IDs.
create or replace function public.search_word_library(p_query text default '',p_tag text default '',p_collection text default '')
returns setof public.paper_items_view language sql stable security invoker set search_path = '' as $$
    select p.* from public.paper_items_view p
    where p.user_id=(select auth.uid()) and p.status is distinct from '__bunken_trash_v1__'
    and (p_query='' or strpos(lower(p.title),lower(p_query))>0
         or strpos(lower(p.authors),lower(p_query))>0 or strpos(lower(p.journal),lower(p_query))>0
         or strpos(lower(p.doi),lower(p_query))>0 or p.year::text=p_query)
    and (p_tag='' or exists (
        select from public.tags t where t.user_id=p.user_id and strpos(lower(t.name),lower(p_tag))>0
        and (exists(select from public.item_tags it where it.item_id=p.item_id and it.tag_id::text=t.id::text)
          or exists(select from public.paper_tags pt where pt.paper_id::text=p.id and pt.tag_id::text=t.id::text))
    ))
    and (p_collection='' or exists (
        select from public.collections c where c.user_id=p.user_id and strpos(lower(c.name),lower(p_collection))>0
        and (exists(select from public.collection_items ci where ci.item_id=p.item_id and ci.collection_id=c.id)
          or exists(select from public.collection_papers cp where cp.paper_id::text=p.id and cp.collection_id=c.id))
    ))
$$;
revoke all on function public.search_word_library(text,text,text) from public, anon;
grant execute on function public.search_word_library(text,text,text) to authenticated;

-- bunken can edit individual citations, merge papers and change document style.
-- Keep those changes visible to a Word client holding an earlier version.
create or replace function public.bump_citation_parent()
returns trigger language plpgsql security invoker set search_path = '' as $$
begin
    update public.documents d set updated_at=greatest(clock_timestamp(),d.updated_at+interval '1 microsecond')
    where d.user_id=auth.uid() and d.id in (select document_id from changed_citations);
    return null;
end $$;

revoke all on function public.bump_citation_parent() from public, anon;
create or replace trigger citation_parent_insert after insert on public.document_citations
    referencing new table as changed_citations for each statement execute function public.bump_citation_parent();
create or replace trigger citation_parent_update after update on public.document_citations
    referencing new table as changed_citations for each statement execute function public.bump_citation_parent();
create or replace trigger citation_parent_delete after delete on public.document_citations
    referencing old table as changed_citations for each statement execute function public.bump_citation_parent();

create or replace function public.bump_document_style()
returns trigger language plpgsql security invoker set search_path = '' as $$
begin
    if new.updated_at is not distinct from old.updated_at then
        new.updated_at := greatest(clock_timestamp(),old.updated_at+interval '1 microsecond');
    end if;
    return new;
end $$;
revoke all on function public.bump_document_style() from public, anon;
create or replace trigger document_style_version before update of title,citation_style,locale on public.documents
    for each row execute function public.bump_document_style();
