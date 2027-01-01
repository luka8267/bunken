-- Run once in the project owner's SQL editor. No app grants, schema or rows change.
-- Never re-create a missing recovery key in an established repository.
do $$
declare
  keys_present integer;
begin
  perform pg_advisory_xact_lock(hashtext('bunken_admin_backup_v1'));
  select count(*) into keys_present from vault.secrets
    where name in ('bunken_admin_recovery_v1', 'bunken_admin_transfer_v1');
  if keys_present = 1 then
    raise exception 'Incomplete backup configuration. Restore the missing secret before continuing.';
  elsif keys_present = 0 then
    perform vault.create_secret(encode(extensions.gen_random_bytes(32), 'hex'),
      'bunken_admin_recovery_v1', 'Offline recovery key. Save separately. Never put in Drive or Apps Script.');
    perform vault.create_secret(encode(extensions.gen_random_bytes(32), 'hex'),
      'bunken_admin_transfer_v1', 'Export encrypted bunken backups only. For the private administrator script.');
  end if;
end
$$;

-- Only the fingerprint of the transfer credential is used to configure the function.
select encode(extensions.digest(decrypted_secret, 'sha256'), 'hex') as transfer_sha256
from vault.decrypted_secrets where name = 'bunken_admin_transfer_v1';
