-- a readable history of one stretch of years, with customs under their own names.
--
-- selection is the whole problem here. years 600-650 of the reference run hold
-- 1,940 narratable events; a chronicle that prints all of them is a log, not a
-- history. so each type is ranked by its own magnitude and only the largest
-- `per_type` survive — magnitudes are NOT comparable across types (a share of
-- the population for a majority shift, a body count for a conquest), so ranking
-- them against each other would silently bury every conquest under trait churn.
--
-- values arrive either as configured seed names ('elopement') or as opaque
-- variant ids ('greeting_form#325'); the opaque ones are resolved to whatever
-- the flavour pass named them, so the chronicle reads in the world's own words.
--
-- causes come back as a weighted map rather than one winner: naming a single
-- cause structurally erases diffuse influences like migration, which never win
-- a share-of-holders vote but are doing real work.
--
-- params: run_id, from_year, to_year, per_type
with windowed as (
    select e.*,
           row_number() over (
               partition by e.type
               order by e.magnitude desc nulls last, e.id
           ) as rank_in_type
      from narrative_event e
     where e.run_id = %(run_id)s
       and e.year between %(from_year)s and %(to_year)s
),
picked as (
    select * from windowed where rank_in_type <= %(per_type)s
),
named as (
    select p.*,
           coalesce(fv.label, p.from_value) as from_name,
           coalesce(tv.label, p.to_value)   as to_name
      from picked p
      -- an opaque id carries its dimension in the string; seed values do not
      left join trait_variant fv
             on fv.run_id = p.run_id
            and fv.dimension = p.dimension
            and p.from_value like '%%#%%'
            and fv.variant_id = nullif(split_part(p.from_value, '#', 2), '')::int
      left join trait_variant tv
             on tv.run_id = p.run_id
            and tv.dimension = p.dimension
            and p.to_value like '%%#%%'
            and tv.variant_id = nullif(split_part(p.to_value, '#', 2), '')::int
)
select n.id,
       n.year,
       n.type,
       n.settlement_id,
       n.other_id,
       n.dimension,
       n.from_name,
       n.to_name,
       n.magnitude,
       n.detail,
       coalesce(
           (select jsonb_object_agg(c.cause, c.weight)
              from narrative_cause c
             where c.run_id = n.run_id and c.event_id = n.id),
           '{}'::jsonb
       ) as causes,
       coalesce(
           (select count(*)
              from narrative_principal pr
             where pr.run_id = n.run_id and pr.event_id = n.id),
           0
       ) as principals,
       (select ft.text
          from flavor_text ft
         where ft.run_id = n.run_id
           and ft.kind = 'event_narration'
           and ft.subject = 'event:' || n.id) as narration
  from named n
 order by n.year, n.id;
