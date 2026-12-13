from sqlalchemy import Connection, MetaData, Table, inspect
from sqlalchemy.schema import CreateTable

from app.shop_sync.models import ShopBinding, ShopConnection, ShopMcpConnector, ShopPlatform, ShopRecord, ShopRun, shop_name_key


def migrate_mcp_permissions(connection: Connection) -> None:
    table = ShopMcpConnector.__table__.name
    columns = {col["name"] for col in inspect(connection).get_columns(table)}
    for column, sql_type in (
        ("collect_shop_ids", "JSON"),
        ("last_used_at", "TIMESTAMP"),
        ("client_app", "VARCHAR"),
        ("paused_at", "TIMESTAMP"),
        ("revoked_at", "TIMESTAMP"),
    ):
        if column not in columns:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")
    connection.exec_driver_sql(
        f"CREATE INDEX IF NOT EXISTS ix_shop_mcp_tenant_created ON {table} (tenant_id, created_at, id)"
    )


def migrate_store_scoping(connection: Connection) -> None:
    connection_table = ShopConnection.__table__
    inspector = inspect(connection)
    columns = {column["name"] for column in inspector.get_columns(connection_table.name)}
    if "shop_key" in columns:
        return

    records_table = ShopRecord.__table__
    legacy_connections = "shop_sync_connections_single_store"
    legacy_records = "shop_sync_records_single_store"
    connection.exec_driver_sql(
        f"ALTER TABLE {connection_table.name} RENAME TO {legacy_connections}"
    )
    connection_table.create(connection)
    shops = []
    for row in connection.exec_driver_sql(f"SELECT * FROM {legacy_connections}").mappings():
        shops.append({**row, "shop_key": shop_name_key(row["shop_name"])})
    if shops:
        connection.execute(connection_table.insert(), shops)

    run_table = ShopRun.__table__.name
    connection.exec_driver_sql(
        f"ALTER TABLE {run_table} ADD COLUMN connection_id VARCHAR NOT NULL DEFAULT ''"
    )
    connection.exec_driver_sql(
        f"""
        UPDATE {run_table}
        SET connection_id = COALESCE(
            (SELECT profile_id FROM {connection_table.name}
             WHERE tenant_id = {run_table}.tenant_id), ''
        )
        """
    )
    connection.exec_driver_sql(
        f"CREATE INDEX ix_{run_table}_connection_id ON {run_table}(connection_id)"
    )

    connection.exec_driver_sql(f"ALTER TABLE {records_table.name} RENAME TO {legacy_records}")
    connection.exec_driver_sql(f"DROP INDEX IF EXISTS ix_{records_table.name}_tenant_id")
    records_table.create(connection)
    connection.exec_driver_sql(
        f"""
        INSERT INTO {records_table.name}
            (id, tenant_id, connection_id, kind, platform_id, data, updated_at)
        SELECT r.id, r.tenant_id, COALESCE(s.profile_id, r.tenant_id),
               r.kind, r.platform_id, r.data, r.updated_at
        FROM {legacy_records} r
        LEFT JOIN {connection_table.name} s ON s.tenant_id = r.tenant_id
        """
    )
    connection.exec_driver_sql(f"DROP TABLE {legacy_records}")
    connection.exec_driver_sql(f"DROP TABLE {legacy_connections}")


def migrate_report_kind(connection: Connection) -> None:
    table = ShopRun.__table__.name
    if "report_kind" not in {col["name"] for col in inspect(connection).get_columns(table)}:
        connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN report_kind VARCHAR")


def migrate_report_batches(connection: Connection) -> None:
    table = ShopRun.__table__.name
    columns = {col["name"] for col in inspect(connection).get_columns(table)}
    for column in ("report_kinds", "failed_report_kinds"):
        if column not in columns:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} JSON")
    if "current_report_kind" not in columns:
        connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN current_report_kind VARCHAR")


def migrate_run_history(connection: Connection) -> None:
    table = ShopRun.__table__.name
    if "deleted_at" not in {col["name"] for col in inspect(connection).get_columns(table)}:
        connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN deleted_at TIMESTAMP NULL")


def migrate_open_request(connection: Connection) -> None:
    table = ShopConnection.__table__.name
    if "open_requested" not in {col["name"] for col in inspect(connection).get_columns(table)}:
        connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN open_requested BOOLEAN NOT NULL DEFAULT 0")


def migrate_shop_session(connection: Connection) -> None:
    table = ShopConnection.__table__.name
    columns = {col["name"] for col in inspect(connection).get_columns(table)}
    if "account_name" not in columns:
        connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN account_name VARCHAR")
    if "platform_shop_id" not in columns:
        connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN platform_shop_id VARCHAR")


def _rebuild_platform_table(connection: Connection, table: Table) -> None:
    if "platform" in {col["name"] for col in inspect(connection).get_columns(table.name)}:
        return
    # Replacing the table removes the old inline uniqueness constraints. The
    # final table name stays the same so per-shop settings keep their foreign key.
    temporary = table.to_metadata(MetaData(), name=f"{table.name}_with_platform")
    connection.execute(CreateTable(temporary))
    columns = ", ".join(column.name for column in table.columns if column.name != "platform")
    connection.exec_driver_sql(
        f"INSERT INTO {temporary.name} ({columns}) SELECT {columns} FROM {table.name}"
    )
    connection.exec_driver_sql(f"DROP TABLE {table.name}")
    connection.exec_driver_sql(f"ALTER TABLE {temporary.name} RENAME TO {table.name}")
    for index in table.indexes:
        index.create(connection)


def migrate_shop_platforms(connection: Connection) -> None:
    _rebuild_platform_table(connection, ShopConnection.__table__)
    _rebuild_platform_table(connection, ShopBinding.__table__)
    table = ShopRun.__table__.name
    if "platform" not in {col["name"] for col in inspect(connection).get_columns(table)}:
        connection.exec_driver_sql(
            f"ALTER TABLE {table} ADD COLUMN platform VARCHAR NOT NULL DEFAULT '{ShopPlatform.TMALL}'"
        )
    connection.exec_driver_sql(
        f"CREATE INDEX IF NOT EXISTS ix_shop_sync_runs_tenant_platform ON {table}(tenant_id, platform)"
    )
