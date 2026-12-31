-- Down for 9019 foundation: remove the focus period.
set role app_migrator;

alter table app.focus_settings
  drop constraint if exists focus_settings_period_order,
  drop column if exists period_start,
  drop column if exists period_end;

reset role;
