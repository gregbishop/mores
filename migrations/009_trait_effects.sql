-- phase 9: culture with consequences.
--
-- a trait value may carry behavioural effect multipliers on the four
-- disposition axes (aggression, openness, industriousness, wanderlust),
-- declared on seed values in config and inherited by minted descendants.
-- null means the value is behaviourally neutral — the overwhelmingly common
-- case. the engine reads effects from its in-memory registry; this column
-- is the run's record of them, so history stays interpretable.

alter table trait_variant add column effects jsonb;
