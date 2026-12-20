-- Optional cultural state is recorded only from its actual activation year.
create table community_snapshot (
    run_id bigint not null references run (id) on delete cascade,
    year integer not null check (year >= 0),
    detail jsonb not null,
    primary key (run_id, year)
);

alter table settlement_event drop constraint settlement_event_kind_check;
alter table settlement_event add constraint settlement_event_kind_check
    check (kind in ('founding', 'conquest', 'extinction', 'alliance',
                    'alliance_broken', 'secession', 'civil_war', 'flood',
                    'era_entered', 'era_lost', 'trade_route_opened',
                    'trade_route_closed', 'outbreak', 'epidemic_ended', 'disease_deaths',
                    'harvest_failure', 'harvest_recovered', 'food_shortage', 'food_recovered',
                    'livestock_loss', 'livestock_recovered', 'woodland_depletion', 'woodland_recovered',
                    'wildlife_depletion', 'wildlife_recovered', 'food_trade',
                    'irrigation_started', 'irrigation_ended', 'rationing_started', 'rationing_ended',
                    'crops_adapted', 'habitat_protected', 'protection_ended',
                    'pest_outbreak', 'pests_receded', 'crop_disease_outbreak', 'crop_disease_receded',
                    'memory_formed', 'memory_retold', 'memory_carried',
                    'ritual_held', 'ritual_deferred', 'faction_decision',
                    'breeding_selected', 'settlement_resettled'));
