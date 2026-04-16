#!/usr/bin/env python3
"""Grant SELECT permissions to the Workload Identity SA on the ecommerce DB."""
import asyncio
import os
import sys

async def main():
    import asyncpg
    from google.cloud.sql.connector import create_async_connector

    pg_password = os.environ.get("PGPASSWORD") or input("Enter postgres password: ")
    instance = "voicebot-pipecat-007:asia-south1:voicebot-db"
    iam_user = "voicebot-sa@voicebot-pipecat-007.iam"

    print(f"Connecting to {instance}...")
    connector = await create_async_connector()
    conn = await connector.connect_async(
        instance,
        "asyncpg",
        user="postgres",
        password=pg_password,
        db="ecommerce",
        enable_iam_auth=False,
    )

    print("Connected. Running grants...")
    grants = [
        f'GRANT USAGE ON SCHEMA public TO "{iam_user}"',
        f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "{iam_user}"',
        f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO "{iam_user}"',
    ]
    for sql in grants:
        await conn.execute(sql)
        print(f"  OK: {sql[:60]}...")

    # Show tables that were granted
    tables = await conn.fetch(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY table_name"
    )
    print(f"\nGranted SELECT on {len(tables)} tables:")
    for t in tables:
        print(f"  - {t['table_name']}")

    await conn.close()
    await connector.close()
    print("\nDone! IAM user has SELECT access to all ecommerce tables.")

if __name__ == "__main__":
    asyncio.run(main())
