-- Sabka Rozgar Least-Privilege PostgreSQL Access Policy
-- Never grant SUPERUSER or ALL PRIVILEGES to the application runtime role.

CREATE ROLE sabka_rozgar_app_user NOINHERIT LOGIN;

REVOKE ALL ON DATABASE sabka_rozgar_db FROM PUBLIC;
GRANT CONNECT ON DATABASE sabka_rozgar_db TO sabka_rozgar_app_user;

GRANT USAGE ON SCHEMA public TO sabka_rozgar_app_user;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO sabka_rozgar_app_user;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO sabka_rozgar_app_user;

ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO sabka_rozgar_app_user;