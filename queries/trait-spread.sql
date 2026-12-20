-- how fast did this taboo spread?
--
-- one row per census year: how many settlements hold the value at all, how
-- many people hold it, and what share of the world that is. because
-- culture_census counts holders rather than just the settlement's mode, this
-- shows a custom seeping into a population before it ever becomes dominant.
--
-- params: run_id, dimension, value
with population as (
    -- every agent holds exactly one value per dimension, so summing holders
    -- over a dimension gives the whole living population that year
    select year, sum(holders) as total
      from culture_census
     where run_id = %(run_id)s
       and dimension = %(dimension)s
     group by year
)
select c.year,
       count(distinct c.settlement_id)                       as settlements_holding,
       sum(c.holders)                                        as people_holding,
       p.total                                               as world_population,
       round(100.0 * sum(c.holders) / nullif(p.total, 0), 1) as pct_of_world
  from culture_census c
  join population p on p.year = c.year
 where c.run_id = %(run_id)s
   and c.dimension = %(dimension)s
   and c.value = %(value)s
 group by c.year, p.total
 order by c.year;
