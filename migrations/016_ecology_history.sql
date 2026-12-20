-- Living ecology begins only where a simulation recorded it. No legacy backfill.
create table ecology_snapshot (
    run_id bigint not null references run (id) on delete cascade,
    year integer not null check (year >= 0),
    detail jsonb not null,
    primary key (run_id, year)
);

-- Threshold episodes share the established structural event history.
alter table settlement_event drop constraint settlement_event_kind_check;
alter table settlement_event add constraint settlement_event_kind_check
    check (kind in ('founding', 'conquest', 'extinction', 'alliance',
                    'alliance_broken', 'secession', 'civil_war', 'flood',
                    'era_entered', 'era_lost', 'trade_route_opened',
                    'trade_route_closed', 'outbreak', 'epidemic_ended', 'disease_deaths',
                    'harvest_failure', 'harvest_recovered', 'food_shortage', 'food_recovered',
                    'livestock_loss', 'livestock_recovered', 'woodland_depletion', 'woodland_recovered',
                    'wildlife_depletion', 'wildlife_recovered'));
