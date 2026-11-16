-- Back to before 0080: remove the three focus flags (every scope).
set role app_migrator;
delete from app.feature_flags where key in ('verify_at_cite', 'focus_filter', 'focus_ai_terms');
reset role;
