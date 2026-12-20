-- which settlements share cultural ancestry?
--
-- walks the founding chain back to each settlement's original founding line,
-- then asks whether that line is still culturally one thing. a line with many
-- settlements but many distinct cultures has diverged; one with a single
-- culture has held together.
--
-- params: run_id, year
with recursive lineage as (
    select id as settlement_id, id as ancestor, 0 as depth
      from settlement
     where run_id = %(run_id)s
    union all
    select l.settlement_id, s.parent_id, l.depth + 1
      from lineage l
      join settlement s
        on s.run_id = %(run_id)s
       and s.id = l.ancestor
     where s.parent_id is not null
),
root as (
    select distinct on (settlement_id)
           settlement_id, ancestor as founding_line, depth as generations
      from lineage
     order by settlement_id, depth desc
)
select r.founding_line,
       count(*)                                          as settlements,
       max(r.generations)                                as depth,
       count(distinct snap.traits)                       as distinct_cultures,
       sum(snap.population)                              as people,
       array_agg(r.settlement_id order by r.settlement_id) as members
  from root r
  left join culture_snapshot snap
    on snap.run_id = %(run_id)s
   and snap.settlement_id = r.settlement_id
   and snap.year = %(year)s
 group by r.founding_line
 order by settlements desc, r.founding_line;
