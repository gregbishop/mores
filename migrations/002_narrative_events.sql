-- narratable events: discrete things that happened, with a cause and parties.
--
-- the tables in 001 record state changes. this one records EVENTS — each row
-- is meant to reconstruct into a sentence about what happened and why. the
-- cause vocabulary is a small closed set (conquest, migration_wave,
-- founder_effect, mutation, subjugation, lineage_split, attrition, war_losses,
-- world_start, drift) so it can be grouped and counted; the parties live in
-- their own columns rather than being baked into the cause string, so
-- "everything settlement 3 caused" is a query and not a text search.
--
-- as everywhere else, a trait dimension is a value in a row, never a column.

create table narrative_event (
    id             bigserial primary key,
    run_id         bigint  not null references run (id) on delete cascade,
    year           integer not null,
    type           text    not null,
    -- the settlement the event happened TO
    settlement_id  integer,
    -- the other party, when there is one: a conqueror, a parent, a twin
    other_id       integer,
    dimension      text,
    from_value     text,
    to_value       text,
    trigger        text    not null,
    -- everyone involved, for "what was settlement 3 mixed up in"
    participants   integer[] not null default '{}',
    -- type-dependent number: a share, a similarity, a count of generations
    magnitude      real,
    detail         jsonb   not null default '{}'::jsonb
);

create index narrative_event_run_year_idx on narrative_event (run_id, year);
create index narrative_event_type_idx on narrative_event (run_id, type, year);
create index narrative_event_trigger_idx on narrative_event (run_id, trigger);
create index narrative_event_settlement_idx on narrative_event (run_id, settlement_id, year);
create index narrative_event_participants_idx on narrative_event using gin (participants);
create index narrative_event_dimension_idx on narrative_event (run_id, dimension, to_value);
