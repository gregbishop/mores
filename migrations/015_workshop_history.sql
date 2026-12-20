-- A workshop's replay owns one run and resumes only its committed batches.
alter table run add column workshop_job_id text unique;
alter table run add column workshop_checkpoint_sha256 text;
alter table run add column workshop_ancestry_sha256 text;
alter table run add column workshop_status text
    check (workshop_status in ('replaying', 'verified', 'failed'));
alter table run add column workshop_progress jsonb;
alter table run add constraint run_workshop_identity check (
    workshop_job_id is null or
    (workshop_checkpoint_sha256 ~ '^[0-9a-f]{64}$' and
     workshop_ancestry_sha256 ~ '^[0-9a-f]{64}$' and workshop_status is not null)
);
