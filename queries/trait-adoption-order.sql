-- which settlements took up this custom, and when did each one flip?
--
-- reads settlement-scope trait_change rows, so "adopted" means the value became
-- the settlement's dominant one. pair it with trait-spread.sql: this gives the
-- order of conversion, that one gives the depth of it.
--
-- params: run_id, dimension, value
select tc.settlement_id,
       min(tc.year)                       as first_adopted,
       count(*)                           as times_adopted,
       s.founded,
       s.parent_id,
       min(tc.year) - s.founded           as years_after_founding
  from trait_change tc
  join settlement s
    on s.run_id = tc.run_id and s.id = tc.settlement_id
 where tc.run_id = %(run_id)s
   and tc.scope = 'settlement'
   and tc.dimension = %(dimension)s
   and tc.new_value = %(value)s
 group by tc.settlement_id, s.founded, s.parent_id
 order by first_adopted, tc.settlement_id;
