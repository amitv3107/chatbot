#!/usr/bin/env python3
"""Inspect actual ecommerce DB schema via Cloud SQL Connector."""
import asyncio, os, sys
sys.path.insert(0, "server")

async def main():
    from google.cloud.sql.connector import create_async_connector
    import asyncpg

    pg_password = os.environ.get("PGPASSWORD")
    connector = await create_async_connector()
    conn = await connector.connect_async(
        "voicebot-pipecat-007:asia-south1:voicebot-db",
        "asyncpg",
        user="postgres",
        password=pg_password,
        db="ecommerce",
        enable_iam_auth=False,
    )

    rows = await conn.fetch("""
        SELECT table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'public'
        ORDER BY table_name, ordinal_position
    """)

    current_table = None
    for r in rows:
        if r["table_name"] != current_table:
            current_table = r["table_name"]
            print(f"\n[{current_table}]")
        print(f"  {r['column_name']} ({r['data_type']})")

    await conn.close()
    await connector.close()

asyncio.run(main())
