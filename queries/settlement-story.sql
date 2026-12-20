-- everything one settlement was mixed up in, as either party.
--
-- uses the participants array rather than settlement_id alone, so a conqueror
-- shows up in its victim's story and vice versa.
--
-- params: run_id, settlement, limit, types (nullable text array)
select e.year,
       e.type,
       e.trigger,
       e.settlement_id,
       e.other_id,
       e.dimension,
       e.from_value,
       e.to_value,
       e.magnitude,
       e.detail,
       coalesce(
           (select jsonb_object_agg(c.cause, c.weight)
              from narrative_cause c
             where c.event_id = e.id),
           '{}'::jsonb
       ) as causes
  from narrative_event e
 where e.run_id = %(run_id)s
   and e.participants @> array[%(settlement)s::integer]
   and (%(types)s::text[] is null or e.type = any(%(types)s::text[]))
 order by e.year, e.id
 limit %(limit)s;
