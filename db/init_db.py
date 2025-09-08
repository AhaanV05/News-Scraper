import psycopg2
import os
from psycopg2 import sql
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT

from dotenv import load_dotenv, find_dotenv
load_dotenv(find_dotenv())  #

DB_NAME = os.environ.get("DB_NAME")
DB_USER = os.environ.get("DB_USER")
DB_PASSWORD = os.environ.get("DB_PASSWORD")
DB_HOST = os.environ.get("DB_HOST")


def create_database():
    """Create the database if it does not already exist."""
    conn = None
    cur = None
    try:
        conn = psycopg2.connect(
            dbname="postgres",
            user=DB_USER,
            password=DB_PASSWORD,
            host=DB_HOST
        )
        conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
        cur = conn.cursor()

        # Check if database exists
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DB_NAME,))
        exists = cur.fetchone()

        if not exists:
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB_NAME)))
            print(f"✅ Database '{DB_NAME}' created")
        else:
            print(f"ℹ️ Database '{DB_NAME}' already exists")

    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()


def create_table():
    """Create raw_news table inside the database."""
    conn = None
    cur = None
    try:
        conn = psycopg2.connect(
            dbname=DB_NAME,
            user=DB_USER,
            password=DB_PASSWORD,
            host=DB_HOST
        )
        cur = conn.cursor()

        create_table_query = """
            CREATE TABLE IF NOT EXISTS raw_news (
                news_id   TEXT PRIMARY KEY,
                source    TEXT NOT NULL,
                url       TEXT UNIQUE NOT NULL,
                ticker    TEXT[],              
                sectors   TEXT[],             
                headline  TEXT,
                timestamp TIMESTAMPTZ NOT NULL
            );
        """

        cur.execute(create_table_query)
        conn.commit()
        print("✅ raw_news table ready (with unique URL constraint)")

    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()


if __name__ == "__main__":
    create_database()
    create_table()