set role app_migrator;

drop policy if exists page_pictures_served_job on app.page_pictures_served;
revoke select on app.page_pictures_served from app_worker;
drop function if exists app.case_expert_flag(uuid, text);

reset role;
