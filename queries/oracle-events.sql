-- Bounded canonical events, including measured causal weights.
select 'event:'||e.id as id,e.year,e.type,e.settlement_id,e.other_id,
       e.dimension,e.from_value,e.to_value,e.trigger,e.magnitude,e.detail,
       coalesce((select jsonb_object_agg(cause,weight) from narrative_cause c where c.event_id=e.id),'{}'::jsonb) as causes
from narrative_event e
where e.run_id=%(run_id)s
  and (%(settlement)s::integer is null or e.participants @> array[%(settlement)s::integer])
  and (%(from_year)s::integer is null or e.year >= %(from_year)s)
  and (%(to_year)s::integer is null or e.year <= %(to_year)s)
  and (%(dimension)s::text is null or e.dimension=%(dimension)s)
order by e.year desc,e.id desc limit %(limit)s;
