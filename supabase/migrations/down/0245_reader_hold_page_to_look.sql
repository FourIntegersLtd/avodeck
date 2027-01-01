-- Down 0245.

set role app_migrator;
drop function if exists app.hold_page_to_look(uuid);
reset role;
