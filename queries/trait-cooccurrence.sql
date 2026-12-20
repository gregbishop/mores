-- which trait values co-occur?
--
-- reads the joint distribution out of culture_snapshot.traits (jsonb), so it
-- works for any trait set without knowing a single dimension name. `lift` is
-- how much more often two values share a settlement than they would if the
-- dimensions were independent: 1.0 is chance, 2.0 is twice as often as chance.
--
-- params: run_id, year, min_settlements, limit
with snap as (
    select settlement_id, traits
      from culture_snapshot
     where run_id = %(run_id)s
       and year = %(year)s
),
held as (
    select s.settlement_id, e.key as dimension, e.value #>> '{}' as value
      from snap s, lateral jsonb_each(s.traits) e
),
pairs as (
    select a.dimension as dim_a, a.value as val_a,
           b.dimension as dim_b, b.value as val_b
      from held a
      join held b
        on a.settlement_id = b.settlement_id
       and a.dimension < b.dimension
),
joint as (
    select dim_a, val_a, dim_b, val_b, count(*)::numeric as together
      from pairs
     group by 1, 2, 3, 4
),
marginal as (
    select dimension, value, count(*)::numeric as n
      from held
     group by 1, 2
),
total as (select count(*)::numeric as n from snap)
select j.dim_a,
       j.val_a,
       j.dim_b,
       j.val_b,
       j.together::int                                        as settlements,
       round(100 * j.together / t.n, 1)                       as pct_of_settlements,
       round((j.together / t.n) /
             nullif(ma.n * mb.n / (t.n * t.n), 0), 2)          as lift
  from joint j
  join marginal ma on ma.dimension = j.dim_a and ma.value = j.val_a
  join marginal mb on mb.dimension = j.dim_b and mb.value = j.val_b
 cross join total t
 where j.together >= %(min_settlements)s
 order by lift desc, settlements desc
 limit %(limit)s;
