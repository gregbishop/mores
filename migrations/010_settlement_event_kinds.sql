-- the settlement_event kind check lags the engine: alliances (phase-9-era
-- marriage diplomacy), their breakage, secessions, civil wars, and floods
-- all emit structural rows now, and the old three-kind constraint made
-- every logged run crash at first flush. the list below matches exactly
-- what mores/history.py records.

alter table settlement_event drop constraint settlement_event_kind_check;
alter table settlement_event add constraint settlement_event_kind_check
    check (kind in ('founding', 'conquest', 'extinction', 'alliance',
                    'alliance_broken', 'secession', 'civil_war', 'flood'));
