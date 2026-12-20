-- what actually drives cultural change in this world?
--
-- WEIGHTED. an event's causes sum to 1.0, so summing weights counts influence
-- rather than headlines — which is the whole point: migration never wins an
-- event outright, so counting winners made it invisible.
--
-- params: run_id
select c.cause,
       round(sum(c.weight)::numeric, 1)                                  as weighted_events,
       round(100 * sum(c.weight)::numeric / sum(sum(c.weight)::numeric) over (), 1) as pct_of_influence,
       count(*)                                                          as events_touched,
       round(avg(c.weight)::numeric, 3)                                  as mean_share,
       count(*) filter (where c.weight > 0.5)                            as times_dominant
  from narrative_cause c
 where c.run_id = %(run_id)s
 group by c.cause
 order by weighted_events desc;
