-- the named cast of one settlement.
--
-- who led its events, when they lived, and the family line they belong to —
-- the join through narrative_principal follows dynasties.sql, with the
-- flavour pass's cached names layered on so it reads as people rather than
-- agent ids. a figure's home is where its name says it lived (the modal
-- settlement recorded when it was named), not where any one event fired.
--
-- params: run_id, settlement (null selects every named settlement's cast)
select p.agent_id,
       f.text                                     as name,
       count(*)                                   as events_led,
       min(e.year)                                as first_seen,
       max(e.year)                                as last_seen,
       max(e.year) - min(e.year)                  as years_prominent,
       b.year                                     as born,
       d.year                                     as died,
       dy.text                                    as dynasty,
       (f.detail ->> 'settlement')::int             as home_settlement
  from narrative_principal p
  join narrative_event e
    on e.run_id = p.run_id and e.id = p.event_id
  join flavor_text f
    on f.run_id = p.run_id and f.kind = 'figure_name'
   and f.subject = 'figure:' || p.agent_id
  left join life_event b
    on b.run_id = p.run_id and b.agent_id = p.agent_id and b.kind = 'birth'
  left join life_event d
    on d.run_id = p.run_id and d.agent_id = p.agent_id and d.kind = 'death'
  left join flavor_text dy
    on dy.run_id = p.run_id and dy.kind = 'dynasty_name'
   and dy.detail -> 'members' @> to_jsonb(p.agent_id)
 where p.run_id = %(run_id)s
   and p.rank = 1
   and (%(settlement)s::integer is null or (f.detail ->> 'settlement')::int = %(settlement)s)
 group by p.agent_id, f.text, b.year, d.year, dy.text, (f.detail ->> 'settlement')::int
 order by events_led desc, p.agent_id;
