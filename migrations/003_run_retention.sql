-- run retention.
--
-- phase 4 is parameter tuning, which means a lot of runs that exist only to be
-- compared once and thrown away. every run is scratch until something says
-- otherwise, so the default is the safe one: forgetting to mark a run costs a
-- run you did not care about, never one you did.
--
-- `mores db prune` deletes scratch runs; every history table cascades from
-- run(id), so removing the run row removes everything it produced.

alter table run add column keep boolean not null default false;

-- a short reason a run was kept, so "why is this one here" survives the month
alter table run add column note text;

create index run_keep_idx on run (keep, started_at desc);

-- runs that were interrupted have no finished_at; prune should be able to find
-- them without scanning
create index run_finished_idx on run (finished_at);
