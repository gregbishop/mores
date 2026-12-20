-- mores history schema.
--
-- the shape of the trait set is DATA, never schema. a dimension is a text
-- value in a row, or a key in jsonb — never a column. adding a ninth dimension
-- to config/mores.toml must never require a migration, and no dimension or
-- value name appears anywhere below. tests/test_db.py asserts that, by reading
-- the active trait set out of config and grepping this file for it — which is
-- why this comment names none of them either.

create table run (
    id                bigserial primary key,
    label             text        not null,
    seed              bigint      not null,
    -- the active trait set, so runs with different trait sets stay
    -- distinguishable when querying across history later
    trait_fingerprint text        not null,
    trait_schema      jsonb       not null,
    config            jsonb       not null,
    started_at        timestamptz not null default now(),
    finished_at       timestamptz,
    last_year         integer     not null default 0
);

create index run_fingerprint_idx on run (trait_fingerprint);
create index run_started_idx on run (started_at desc);

create table settlement (
    run_id    bigint  not null references run (id) on delete cascade,
    id        integer not null,
    founded   integer not null,
    parent_id integer,
    x         double precision not null,
    y         double precision not null,
    extinct   integer,
    primary key (run_id, id)
);

create index settlement_parent_idx on settlement (run_id, parent_id);

-- one row per birth and per death
create table life_event (
    run_id        bigint  not null references run (id) on delete cascade,
    year          integer not null,
    kind          text    not null check (kind in ('birth', 'death')),
    agent_id      bigint  not null,
    settlement_id integer,
    mother_id     bigint,
    father_id     bigint,
    age           integer
);

create index life_event_run_year_idx on life_event (run_id, year);
create index life_event_settlement_idx on life_event (run_id, settlement_id, year);

-- foundings, conquests, extinctions
create table settlement_event (
    run_id        bigint  not null references run (id) on delete cascade,
    year          integer not null,
    kind          text    not null check (kind in ('founding', 'conquest', 'extinction')),
    settlement_id integer not null,
    other_id      integer,
    detail        jsonb   not null default '{}'::jsonb
);

create index settlement_event_run_year_idx on settlement_event (run_id, year);
create index settlement_event_kind_idx on settlement_event (run_id, kind, year);

-- every change of a culture's value on one dimension.
-- dimension and value are NAMES IN ROWS, so the trait set can change freely.
create table trait_change (
    run_id        bigint  not null references run (id) on delete cascade,
    year          integer not null,
    scope         text    not null check (scope in ('settlement', 'agent')),
    subject_id    bigint  not null,
    settlement_id integer,
    dimension     text    not null,
    old_value     text,
    new_value     text    not null
);

create index trait_change_run_year_idx on trait_change (run_id, year);
create index trait_change_value_idx on trait_change (run_id, dimension, new_value, year);
create index trait_change_subject_idx on trait_change (run_id, scope, subject_id);

-- periodic snapshot of each settlement's dominant culture, as a whole vector.
-- jsonb keeps the joint distribution intact, which is what "which trait values
-- co-occur" needs — per-dimension counts alone cannot answer it.
create table culture_snapshot (
    run_id        bigint  not null references run (id) on delete cascade,
    year          integer not null,
    settlement_id integer not null,
    population    integer not null,
    cohesion      real    not null,
    traits        jsonb   not null,
    primary key (run_id, year, settlement_id)
);

create index culture_snapshot_traits_idx on culture_snapshot using gin (traits);

-- periodic count of how many people in a settlement actually hold each value.
-- the snapshot says what a settlement's culture IS; this says how widely held.
create table culture_census (
    run_id        bigint  not null references run (id) on delete cascade,
    year          integer not null,
    settlement_id integer not null,
    dimension     text    not null,
    value         text    not null,
    holders       integer not null
);

create index culture_census_run_year_idx on culture_census (run_id, year);
create index culture_census_value_idx on culture_census (run_id, dimension, value, year);
