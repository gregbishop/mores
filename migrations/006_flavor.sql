-- the flavour pass: names and prose over the structural history.
--
-- everything here is generated OUT OF BAND, after a run finishes. nothing in
-- this schema is read or written by the tick loop.
--
-- generated text is CACHED AND KEYED TO ITS SUBJECT. re-running the pass fills
-- gaps only; a subject that already has text keeps the text it has, forever.
-- that is what makes a chronicle stable enough to read twice.

-- a culture's style bible. generated FIRST, then held in context for every
-- name and description belonging to that culture — which is what keeps one
-- culture's output coherent and two cultures' output distinguishable.
create table voice_profile (
    run_id        bigint  not null references run (id) on delete cascade,
    -- the settlement whose voice this is. root settlements get a full profile;
    -- daughters inherit their parent's and state small deviations.
    settlement_id integer not null,
    lineage_id    integer not null,          -- founding-line root settlement
    parent_id     integer,                   -- settlement this voice descends from
    -- invented phonology: syllable shapes, sounds favoured and avoided.
    -- NO real-world language is used — these are built per profile.
    phonology     jsonb   not null,
    naming        jsonb   not null,          -- patronymics, epithets, place-derived, …
    register      text    not null,          -- how they describe their own practices
    deviations    text,                      -- how a daughter drifted from its parent
    model         text    not null,
    prompt_sha    text    not null,          -- provenance for the exact prompt used
    generated_at  timestamptz not null default now(),
    primary key (run_id, settlement_id)
);

create index voice_profile_lineage_idx on voice_profile (run_id, lineage_id);

-- every generated text, keyed to the thing it names.
--
-- `subject` is a stable identity string, not a row id: `variant:3:412`,
-- `agent:84764`, `event:12345`, `culture:8@400`. same subject, same text.
create table flavor_text (
    run_id       bigint  not null references run (id) on delete cascade,
    kind         text    not null,
    subject      text    not null,
    text         text    not null,
    detail       jsonb   not null default '{}'::jsonb,
    -- the voice this was generated in, so a reader can tell whose words these are
    settlement_id integer,
    model        text    not null,
    prompt_sha   text    not null,
    generated_at timestamptz not null default now(),
    primary key (run_id, kind, subject)
);

create index flavor_text_kind_idx on flavor_text (run_id, kind);
create index flavor_text_settlement_idx on flavor_text (run_id, settlement_id);
