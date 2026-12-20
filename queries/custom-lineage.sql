-- the phylogeny of a custom.
--
-- open-ended novelty gives every minted variant a parent, so a practice has an
-- ancestry the way a settlement does. this walks it: which inventions
-- established, what they descended from, and how long the line ran.
--
-- params: run_id, limit
with recursive descent as (
    select run_id, dimension, variant_id, label, parent_id, born_year,
           peak_holders, is_seed, 0 as generation, variant_id as root
      from trait_variant
     where run_id = %(run_id)s and parent_id is null
    union all
    select v.run_id, v.dimension, v.variant_id, v.label, v.parent_id, v.born_year,
           v.peak_holders, v.is_seed, d.generation + 1, d.root
      from trait_variant v
      join descent d
        on v.run_id = d.run_id and v.dimension = d.dimension
       and v.parent_id = d.variant_id
)
select dimension,
       label,
       generation,
       born_year,
       peak_holders,
       (select label from trait_variant p
         where p.run_id = descent.run_id and p.dimension = descent.dimension
           and p.variant_id = descent.parent_id)             as descended_from,
       (select label from trait_variant r
         where r.run_id = descent.run_id and r.dimension = descent.dimension
           and r.variant_id = descent.root)                  as founding_practice
  from descent
 where not is_seed
   and peak_holders > 0
 order by peak_holders desc, born_year
 limit %(limit)s;
