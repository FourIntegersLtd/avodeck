-- Back to before 0083: remove the clips flag (every scope).
set role app_migrator;
delete from app.feature_flags where key = 'clips';
reset role;
