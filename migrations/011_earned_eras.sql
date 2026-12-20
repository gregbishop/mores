-- phase 10: earned eras.
--
-- variants on craft dimensions carry a knowledge tier: seeds are tier 0,
-- minted descendants inherit their parent's, and a breakthrough lands one
-- higher. null = the dimension is not a craft — customs have no up. the
-- engine reads tiers from its in-memory registry; this column is the run's
-- record of them, mirroring 009's effects.

alter table trait_variant add column tier int;

-- a settlement entering or losing an era is a structural event like a flood:
-- it happens to one settlement in one year and the chronicle keeps it.

alter table settlement_event drop constraint settlement_event_kind_check;
alter table settlement_event add constraint settlement_event_kind_check
    check (kind in ('founding', 'conquest', 'extinction', 'alliance',
                    'alliance_broken', 'secession', 'civil_war', 'flood',
                    'era_entered', 'era_lost'));
