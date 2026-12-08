"""Create all tables. Usage: python -m scripts.init_db (from backend/)."""
from sqlalchemy import inspect

from app.core.logging import setup_logging
from app.db.session import check_db, engine, init_db

if __name__ == "__main__":
    setup_logging()
    ok, info = check_db()
    if not ok:
        raise SystemExit(f"Database not reachable ({info}). Is `docker compose up -d` running?")
    init_db()
    print(f"Connected: {info}")
    print("Tables:", ", ".join(sorted(inspect(engine).get_table_names())))
