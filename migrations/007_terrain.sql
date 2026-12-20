-- seeded terrain for a run.
--
-- interface contract: downstream code reads ONLY region and
-- settlement_region. painter internals belong in region.detail and may be
-- replaced without changing flavour, rendering, or the simulation history.

create table region (
    run_id bigint  not null references run (id) on delete cascade,
    id     integer not null,
    kind   text    not null,
    detail jsonb   not null default '{}'::jsonb,
    primary key (run_id, id)
);

create table settlement_region (
    run_id        bigint  not null references run (id) on delete cascade,
    settlement_id integer not null,
    region_id     integer not null,
    primary key (run_id, settlement_id)
);
