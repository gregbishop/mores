-- open-ended trait variants and their ancestry.
--
-- a dimension's config values are SEEDS; mutation mints new variants with a
-- pointer to the one they descended from. an id is never reissued, so loss is
-- permanent and a custom has a phylogeny.
--
-- labels are opaque for minted variants (`patron_deity#412`). naming them is
-- the flavour pass's job, and it can update this table in place.

create table trait_variant (
    run_id        bigint  not null references run (id) on delete cascade,
    dimension     text    not null,
    variant_id    integer not null,
    label         text    not null,
    -- the variant this one descended from; null for the seeds declared in config
    parent_id     integer,
    born_year     integer not null,
    born_in       integer,
    -- most minted variants die with a single practitioner. this is the
    -- high-water mark of simultaneous holders, and it is what separates a
    -- custom that established from one nobody ever copied.
    peak_holders  integer not null default 0,
    is_seed       boolean not null,
    primary key (run_id, dimension, variant_id)
);

create index trait_variant_parent_idx on trait_variant (run_id, dimension, parent_id);
create index trait_variant_peak_idx on trait_variant (run_id, peak_holders desc);
create index trait_variant_born_idx on trait_variant (run_id, born_year);
