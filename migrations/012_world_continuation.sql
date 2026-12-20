-- A child owns its new years; its immutable ancestry supplies earlier history.
alter table run add column parent_run_id bigint references run(id) on delete restrict;
alter table run add column start_year integer not null default 0 check (start_year >= 0);
create index run_parent_idx on run(parent_run_id);

create table run_checkpoint (
    run_id bigint primary key references run(id) on delete cascade,
    year integer not null check (year >= 0),
    format_version integer not null,
    payload bytea not null,
    saved_at timestamptz not null default now()
);
