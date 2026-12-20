-- what runs are in here, and are they comparable?
--
-- runs with different trait_fingerprint values used different trait sets and
-- are NOT directly comparable — the number and width of the dimensions changes
-- the model's behaviour, not just its detail.
--
-- params: limit
select r.id,
       case when r.keep then 'keep' else 'scratch' end       as retention,
       r.label,
       r.note,
       r.seed,
       r.trait_fingerprint,
       jsonb_array_length(r.trait_schema)                  as dimensions,
       r.last_year,
       r.started_at::timestamp(0)                          as started,
       (select count(*) from settlement s where s.run_id = r.id)        as settlements,
       (select count(*) from settlement_event e
         where e.run_id = r.id and e.kind = 'conquest')                 as conquests,
       (select count(*) from trait_change t
         where t.run_id = r.id and t.scope = 'settlement')              as culture_shifts,
       r.parent_run_id,
       r.start_year
  from run r
 order by r.started_at desc
 limit %(limit)s;
