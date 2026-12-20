-- Bounded variant ancestry, birthplace and craft tier.
select 'variant:'||v.dimension||':'||v.variant_id as id,v.dimension,v.variant_id,v.label,v.parent_id,v.born_year,v.born_in,v.tier
from trait_variant v where v.run_id=%(run_id)s
  and (%(settlement)s::integer is null or v.born_in=%(settlement)s)
  and (%(dimension)s::text is null or v.dimension=%(dimension)s)
  and (%(from_year)s::integer is null or v.born_year >= %(from_year)s)
  and (%(to_year)s::integer is null or v.born_year <= %(to_year)s)
order by v.born_year desc,v.dimension,v.variant_id desc limit %(limit)s;
