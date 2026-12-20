-- Sorted row hashes prove restoration of every public application table.
create temporary table recovery_fingerprint (table_name text, row_count bigint, digest text);
do $$
declare entry record;
begin
  for entry in select tablename from pg_tables where schemaname='public' order by tablename loop
    execute format('insert into recovery_fingerprint select %L,count(*),md5(coalesce(string_agg(hash,%L order by hash),%L)) from (select md5(row_to_json(t)::text) hash from public.%I t) rows', entry.tablename, '', '', entry.tablename);
  end loop;
end $$;
select table_name || ':' || row_count || ':' || digest from recovery_fingerprint order by table_name;
