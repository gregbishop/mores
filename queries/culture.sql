-- one settlement's whole picture at one year: what it practised, under its own
-- names, with the description of each custom.
--
-- the census is sampled at the nearest recorded year rather than requiring an
-- exact hit — censuses are periodic, and asking for year 617 of a run that
-- censused every 25 years should not return nothing.
--
-- the material profile is not here: it belongs to the settlement rather than to
-- any one custom, so the renderer fetches it separately and prints it once.
--
-- params: run_id, settlement, year
with nearest as (
    select year
      from culture_census
     where run_id = %(run_id)s and settlement_id = %(settlement)s
     order by abs(year - %(year)s), year
     limit 1
)
select c.dimension,
       coalesce(v.label, c.value) as custom,
       c.holders,
       (select cs.population
          from culture_snapshot cs
         where cs.run_id = c.run_id and cs.settlement_id = c.settlement_id
           and cs.year = c.year) as population,
       c.year as censused,
       (select ft.text
          from flavor_text ft
         where ft.run_id = c.run_id
           and ft.kind = 'custom_description'
           and ft.subject = 'custom:' || c.dimension || ':' ||
               coalesce(nullif(split_part(c.value, '#', 2), ''), '')) as description
  from culture_census c
  left join trait_variant v
    on v.run_id = c.run_id and v.dimension = c.dimension
   and c.value like '%%#%%'
   and v.variant_id = nullif(split_part(c.value, '#', 2), '')::int
 where c.run_id = %(run_id)s
   and c.settlement_id = %(settlement)s
   and c.year = (select year from nearest)
 order by c.holders desc, c.dimension;
