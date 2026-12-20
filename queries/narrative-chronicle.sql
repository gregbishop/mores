-- the raw material for a narrated history: every event, in order.
--
-- `mores narrate` runs this and renders each row into a sentence. causes come
-- back as a jsonb map of cause -> weight, because a sentence that names one
-- winning cause structurally erases diffuse influences like migration.
--
-- params: run_id, limit, types (nullable text array)
select e.year,
       e.type,
       e.trigger,
       e.settlement_id,
       e.other_id,
       e.dimension,
       e.from_value,
       e.to_value,
       e.magnitude,
       e.participants,
       e.detail,
       coalesce(
           (select jsonb_object_agg(c.cause, c.weight)
              from narrative_cause c
             where c.event_id = e.id),
           '{}'::jsonb
       ) as causes
  from narrative_event e
 where e.run_id = %(run_id)s
   and (%(types)s::text[] is null or e.type = any(%(types)s::text[]))
 order by e.year, e.id
 limit %(limit)s;
