-- weighted causes, and the people who were there.
--
-- WHY WEIGHTED CAUSES: migration's influence on a culture is diffuse and
-- cumulative — there is no discrete moment to name — so picking a single
-- winning cause structurally erases it. an event now carries a DISTRIBUTION
-- over causes, and narrative_event.trigger keeps only the largest as a
-- convenience for filtering. the proportions are the substance.
--
-- WHY PRINCIPALS: kin links and prestige are enough to reconstruct named
-- figures and dynasties later, but only if the people present at an event are
-- recorded while the event is firing. agents die and their standing changes;
-- the moment is not recoverable afterwards.

create table narrative_cause (
    run_id   bigint  not null references run (id) on delete cascade,
    event_id bigint  not null references narrative_event (id) on delete cascade,
    cause    text    not null,
    -- share of this event attributable to this cause; the causes of one event
    -- sum to 1.0
    weight   real    not null check (weight >= 0 and weight <= 1),
    detail   jsonb   not null default '{}'::jsonb,
    primary key (event_id, cause)
);

create index narrative_cause_run_idx on narrative_cause (run_id, cause);
create index narrative_cause_weight_idx on narrative_cause (run_id, cause, weight desc);

create table narrative_principal (
    run_id        bigint  not null references run (id) on delete cascade,
    event_id      bigint  not null references narrative_event (id) on delete cascade,
    settlement_id integer not null,
    agent_id      bigint  not null,
    -- rank 1 is the highest-standing person in that settlement at that moment
    rank          integer not null,
    standing      real    not null,
    age           integer not null,
    primary key (event_id, settlement_id, rank)
);

create index narrative_principal_agent_idx on narrative_principal (run_id, agent_id);
create index narrative_principal_run_idx on narrative_principal (run_id, settlement_id);
