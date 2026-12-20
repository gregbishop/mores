-- Bounded settlement identity and recorded place names.
select 'settlement:'||s.id as id,s.id as settlement_id,s.parent_id,s.founded,s.extinct,
       (select jsonb_agg(jsonb_build_object('subject',f.subject,'name',f.text,'detail',f.detail))
        from flavor_text f where f.run_id=s.run_id and f.settlement_id=s.id and f.kind='settlement_name') as names
from settlement s where s.run_id=%(run_id)s
  and (%(settlement)s::integer is null or s.id=%(settlement)s)
order by s.id limit %(limit)s;
