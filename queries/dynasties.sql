-- who keeps turning up at the top?
--
-- principals are the highest-standing people present when an event fired,
-- captured at that moment because standing moves and agents die. joined to kin
-- links from life_event, this is the raw material for named figures and
-- houses: a person who is rank 1 across many years, and their descendants.
--
-- params: run_id, limit
select p.agent_id,
       p.settlement_id,
       count(*)                                   as events_led,
       min(e.year)                                as first_seen,
       max(e.year)                                as last_seen,
       max(e.year) - min(e.year)                  as years_prominent,
       round(avg(p.standing)::numeric, 3)         as mean_standing,
       max(p.age)                                 as age_at_last,
       b.mother_id,
       b.father_id,
       (select count(*) from life_event c
         where c.run_id = p.run_id and c.kind = 'birth'
           and (c.mother_id = p.agent_id or c.father_id = p.agent_id)) as children
  from narrative_principal p
  join narrative_event e on e.id = p.event_id
  left join life_event b
    on b.run_id = p.run_id and b.agent_id = p.agent_id and b.kind = 'birth'
 where p.run_id = %(run_id)s
   and p.rank = 1
 group by p.agent_id, p.settlement_id, b.mother_id, b.father_id, p.run_id
 order by events_led desc, years_prominent desc
 limit %(limit)s;
