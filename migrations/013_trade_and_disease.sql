-- Optional terrain routes and disease leave structural, queryable records.
alter table settlement_event drop constraint settlement_event_kind_check;
alter table settlement_event add constraint settlement_event_kind_check
    check (kind in ('founding', 'conquest', 'extinction', 'alliance',
                    'alliance_broken', 'secession', 'civil_war', 'flood',
                    'era_entered', 'era_lost', 'trade_route_opened',
                    'trade_route_closed', 'outbreak', 'epidemic_ended', 'disease_deaths'));
