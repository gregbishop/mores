-- Small new branches must not rescan their cause rows for each inherited event.
-- Both predicates belong in one lookup even before automatic statistics refresh.
create index narrative_cause_run_event_idx on narrative_cause (run_id, event_id);
