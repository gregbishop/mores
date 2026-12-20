-- Keep terrain assignments inside the same run and prevent dangling links.

alter table settlement_region
    add constraint settlement_region_settlement_fk
    foreign key (run_id, settlement_id)
    references settlement (run_id, id)
    on delete cascade;

alter table settlement_region
    add constraint settlement_region_region_fk
    foreign key (run_id, region_id)
    references region (run_id, id)
    on delete cascade;
