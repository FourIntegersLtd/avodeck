-- Back to before 0091: remove the four search flags (every scope).
set role app_migrator;
delete from app.feature_flags where key in ('focus_codes', 'focus_meaning', 'focus_rules', 'focus_ai_read');
reset role;
