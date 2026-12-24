# Databricks connector

The Databricks connector lets Trino query the tables and views of
[Unity Catalog](https://docs.databricks.com/aws/en/data-governance/unity-catalog/) through a
[Databricks SQL warehouse](https://docs.databricks.com/aws/en/compute/sql-warehouse/). You can
join Databricks tables with tables of any other Trino catalog, such as Snowflake or PostgreSQL.

The connector is **read-only**.

> **Verification status.** The unit tests run without Databricks; the pushdown tests use an H2
> database in place of a SQL warehouse. In addition, the connector was run against one real SQL
> warehouse through `docker/cdata` on a single-node Trino server: listing schemas, tables and
> columns, filters, `LIMIT`, `ORDER BY ... LIMIT`, a grouped count, a join with Snowflake, and
> rejection of `INSERT`. `TestDatabricksConnectorTest` needs a SQL warehouse and was not run.
> Multi-node clusters and OAuth authentication have not been tested against a real workspace.

## In one picture

```
 you ──SQL──▶ Trino ──JDBC over HTTPS (443)──▶ SQL warehouse ──▶ Unity Catalog tables
              │                                  │
              │  decides which part of the       │  runs that part and
              │  query Databricks can run        │  returns rows
              ▼
        does the rest (joins with other catalogs, functions Databricks was not given)
```

1. You send a query to Trino, for example `SELECT ... FROM databricks.sales.orders`.
2. Trino asks the connector what the SQL warehouse can do: filters, limits, sorting with a
   limit, aggregations and joins inside the same catalog.
3. The connector writes one Databricks SQL statement for that part and runs it on the warehouse.
4. Rows come back to Trino, which finishes whatever was not sent to Databricks.

`EXPLAIN` shows the split: everything inside the `TableScan` of the Databricks catalog runs in
Databricks, everything above it runs in Trino.

## How names map

One Trino catalog shows one Unity Catalog catalog.

| Databricks | Trino |
| --- | --- |
| Unity Catalog `catalog.schema.table` | `<trino catalog>.schema.table` |
| Default catalog of the SQL warehouse | Used unless `databricks.catalog` is set |

For several Unity Catalog catalogs, create one catalog file each, with the same connection
properties and a different `databricks.catalog`.

## Architecture

The plugin is a thin layer over `trino-base-jdbc`, which provides metadata listing, split
generation, the page source, query building, metadata caching, connection retries and
cancellation.

| Class | Responsibility |
| --- | --- |
| `DatabricksPlugin` | Registers the `databricks` connector through `JdbcPlugin` |
| `DatabricksClientModule` | Guice bindings, builds the connection factory, binds read-only access control, checks the JVM options |
| `DatabricksConfig` | The `databricks.*` catalog properties and their validation |
| `DatabricksClient` | Databricks to Trino type mapping, `` `identifier` `` quoting, pushdown, table row count |

The connection factory always sets two driver properties: `ANSI_MODE=true`, so that an overflow
or an invalid cast is an error in Databricks as it is in Trino, and `UserAgentEntry=Trino`.

There is one split per table scan.

## Supported Trino versions

The plugin is built as part of Trino and only loads in the Trino version it was built for
(currently `485-SNAPSHOT`); Trino enforces an exact SPI version match.

## Prerequisites

- JDK and Maven wrapper as required by the Trino build (see `.github/DEVELOPMENT.md`)
- A running SQL warehouse, or one that is allowed to start automatically
- Network access from the coordinator and every worker to the workspace host on port 443
- A personal access token, or an OAuth secret of a service principal, with the `CAN USE`
  permission on the SQL warehouse

## JDBC driver

Nothing to install. The plugin bundles the open source
[Databricks JDBC driver](https://github.com/databricks/databricks-jdbc), version 3.5.0, which is
Apache 2.0 licensed.

The driver uses Apache Arrow, which needs two JVM options **on the coordinator and on every
worker**. Add them to `etc/jvm.config`:

```text
--add-opens=java.base/java.nio=ALL-UNNAMED
--sun-misc-unsafe-memory-access=allow
```

Without them the catalog fails to load, with a message that names the missing option.

## Configuration

`etc/catalog/databricks.properties`:

```properties
connector.name=databricks
connection-url=jdbc:databricks://<workspace-host>:443;httpPath=/sql/1.0/warehouses/<warehouse-id>;AuthMech=3
connection-user=token
connection-password=${ENV:DATABRICKS_TOKEN}
databricks.catalog=main
metadata.cache-ttl=10m
```

The `connection-url` is the JDBC URL shown under **Connection details** of the SQL warehouse.

| Property | Description | Default |
| --- | --- | --- |
| `connection-url` | JDBC URL of the SQL warehouse. **Logged by Trino at startup, must not contain a token.** Required | |
| `connection-user` | `token`, for a personal access token | |
| `connection-password` | The personal access token | |
| `databricks.catalog` | Unity Catalog catalog that this Trino catalog shows | Default catalog of the SQL warehouse |
| `databricks.oauth.client-id` | Client ID of the service principal, for OAuth | |
| `databricks.oauth.client-secret` | OAuth secret of the service principal. Must be set together with the client ID | |
| `statistics.enabled` | Read the row count of a table for the query planner | `true` |

All general JDBC connector properties also apply, in particular `metadata.cache-ttl`,
`metadata.statistics.cache-ttl`, `case-insensitive-name-matching`, `unsupported-type-handling`
and `join-pushdown.enabled`.

Parameters of the driver, such as `socketTimeout`, can be added to `connection-url`. A parameter
in the URL takes precedence over the same setting from a catalog property.

Every `${ENV:...}` variable referenced in a catalog file must be set on every node.

### Authentication

| Scheme | Configuration | Renewal |
| --- | --- | --- |
| Personal access token | `AuthMech=3` in `connection-url`, `connection-user=token`, token in `connection-password` | None. Replace the token when it expires |
| OAuth machine-to-machine (service principal) | No `AuthMech`, user or password. Set `databricks.oauth.client-id` and `databricks.oauth.client-secret` | The driver requests and renews tokens |

All queries of a catalog run as the configured identity. Unity Catalog permissions of that
identity decide what Trino can read, and Trino access control must decide who may use the
catalog.

## Build

```bash
./mvnw install -DskipTests -Dair.check.skip-all=true -pl plugin/trino-databricks -am   # first build
./mvnw test -Dair.check.skip-all=true -pl plugin/trino-databricks \
    -Dtest='TestDatabricksClient,TestDatabricksConfig,TestDatabricksPlugin,TestDatabricksPushdown'
```

The plugin is packaged as `plugin/trino-databricks/target/trino-databricks-<version>.zip` and is
part of the server tarball (`core/trino-server`) as `plugin/databricks`.

| Test | Needs Databricks | Covers |
| --- | --- | --- |
| `TestDatabricksConfig` | No | Catalog properties and their validation |
| `TestDatabricksPlugin` | No | The connector loads, rejects the URL of another driver, and does not report a secret in a configuration error |
| `TestDatabricksClient` | No | Type mapping, and the SQL written for `ORDER BY ... LIMIT` |
| `TestDatabricksPushdown` | No, uses H2 | Which filters, aggregations, limits and joins are pushed down |
| `TestDatabricksConnectorTest` | Yes | Read-only queries on a real SQL warehouse. Runs only when `DATABRICKS_JDBC_URL` and `DATABRICKS_TOKEN` are set; `DATABRICKS_CATALOG` and `DATABRICKS_TEST_TABLE` (`schema.table`) are optional. It creates nothing |

## Docker deployment

The local stack in `docker/cdata` contains this connector, with the JVM options already set:

```bash
cd docker/cdata
# create .env locally with DATABRICKS_TOKEN (never commit)
make image
TRINO_IMAGE=trino-with-cdata:workbench make start
docker compose exec trino trino --execute 'SHOW SCHEMAS FROM databricks'
```

The step by step guide, with real query plans, is [`docker/cdata/DATABRICKS.md`](../../docker/cdata/DATABRICKS.md).

## End-to-end validation

Schema and table names are discovered, not assumed:

```sql
SHOW CATALOGS;
SHOW SCHEMAS FROM databricks;
SHOW TABLES FROM databricks.<schema>;
DESCRIBE databricks.<schema>.<table>;
SELECT * FROM databricks.<schema>.<table> LIMIT 10;
SELECT <column>, count(*) FROM databricks.<schema>.<table> GROUP BY <column>;
SELECT * FROM databricks.<schema>.<table> ORDER BY <column> LIMIT 10;

EXPLAIN SELECT <column>, count(*) FROM databricks.<schema>.<table> GROUP BY <column>;
```

In `EXPLAIN`, a fully pushed down query appears as `TableScan[table = databricks:Query[SELECT ...]]`
with the Databricks SQL inside. A `ScanFilter`, `Aggregate` or `TopN` above the scan means Trino
does that step.

## Type mapping

| Databricks type | Trino type | Notes |
| --- | --- | --- |
| `BOOLEAN` | `BOOLEAN` | |
| `TINYINT`, `SMALLINT`, `BIGINT` | same | |
| `INT` | `INTEGER` | |
| `FLOAT` | `REAL` | |
| `DOUBLE` | `DOUBLE` | |
| `DECIMAL(p, s)` | `DECIMAL(p, s)` | |
| `STRING`, `VARCHAR(n)` | `VARCHAR` | Without a length |
| `BINARY` | `VARBINARY` | |
| `DATE` | `DATE` | |
| `TIMESTAMP` | `TIMESTAMP(6) WITH TIME ZONE` | A point in time, returned in UTC |
| `TIMESTAMP_NTZ` | `TIMESTAMP(6)` | |
| `ARRAY`, `MAP`, `STRUCT`, `VARIANT` | `VARCHAR` | The JSON text the warehouse returns. Read it with `json_parse`. Not pushed down |
| `CHAR(n)`, `INTERVAL` | `VARCHAR` | The text the warehouse returns. Not pushed down |

`GEOGRAPHY`, `GEOMETRY`, `VOID` and any other type are not supported: such a column is hidden,
or read as text with `unsupported-type-handling=CONVERT_TO_VARCHAR`.

## Pushdown

| Operation | Pushed down |
| --- | --- |
| Column projection | Yes |
| `=`, `<>`, `<`, `>`, `IN`, `IS NULL`, `nullif`, combined with `AND`, `OR`, `NOT` | Yes |
| `LIKE`, casts, arithmetic, other functions | No, evaluated in Trino |
| `LIMIT` | Yes |
| `ORDER BY ... LIMIT` | Yes |
| `count`, `sum`, `avg`, `min`, `max`, `stddev`, `variance`, `covar_pop`, `covar_samp`, `corr` and their variants | Yes |
| Joins between tables of the same Databricks catalog | Yes, unless `join-pushdown.enabled=false` |
| Joins with another catalog | No, executed by Trino |
| Anything on `ARRAY`, `MAP`, `STRUCT`, `VARIANT`, `CHAR`, `INTERVAL` columns | No |

An aggregation is pushed down only when everything below it is. When a filter stays in Trino,
the aggregation above it stays in Trino too.

String comparisons are pushed down, because the default collation of Databricks, `UTF8_BINARY`,
compares strings like Trino does. For a column defined with another collation, a pushed down
comparison, sort or grouping can give a different result than Trino would.

## Table statistics and metadata caching

- The connector reads the row count of a table from Unity Catalog, and the Trino planner uses it
  to order joins. A row count exists after `ANALYZE TABLE ... COMPUTE STATISTICS` ran in
  Databricks.
- Reading it costs one statement on the warehouse per table, per query: about 0.6 seconds was
  measured. With `metadata.cache-ttl` set it is read once per table in that time.
- Listing schemas, tables and columns also uses the warehouse. `metadata.cache-ttl` covers these
  too.

## Known limitations

- Read-only. `INSERT`, `UPDATE`, `DELETE`, `MERGE`, DDL and the `system.execute` procedure fail
  with `Access Denied`. `CALL system.flush_metadata_cache()` is refused by the same rule, so
  cached metadata is only renewed when `metadata.cache-ttl` expires.
- One Trino catalog shows one Unity Catalog catalog.
- Every query, and every uncached metadata listing, needs the SQL warehouse. A stopped warehouse
  makes the first query wait until it has started, and planning waits with it.
- All queries run as one identity per catalog.
- The pushdown tests run on H2, which accepts SQL that Databricks rejects. `ORDER BY ... LIMIT`
  was broken this way until it was run on a real warehouse. Filters, limits, sort with limit, a
  grouped count and a cross-catalog join are verified on a warehouse; pushed down joins and the
  less common aggregate functions are not.
- A secret is never read from `connection-url`, but nothing stops you from writing one there,
  and Trino logs the URL.

## Troubleshooting

| Symptom | Cause |
| --- | --- |
| Catalog is missing from `SHOW CATALOGS` | The plugin is not in the image or tarball, or the catalog failed to load: read the server log at startup |
| Startup error that names `--add-opens=java.base/java.nio=ALL-UNNAMED` or `--sun-misc-unsafe-memory-access=allow` | The JVM options are missing from `etc/jvm.config` on that node |
| `Invalid JDBC URL for Databricks connector` | `connection-url` does not start with `jdbc:databricks://` |
| `databricks.oauth.client-id and databricks.oauth.client-secret must be set together` | Only one of the two is set |
| Catalog fails to load with a missing environment variable | A `${ENV:...}` variable is not set on that node |
| Authentication error, HTTP 401 or 403 | Token expired or wrong, `AuthMech=3` missing for a token, or no `CAN USE` on the warehouse |
| The first query takes minutes | The SQL warehouse was stopped and is starting |
| Schema or table is missing | The identity has no Unity Catalog permission on it, or it is in another catalog: set `databricks.catalog` |
| Column is missing | Unsupported type, set `unsupported-type-handling=CONVERT_TO_VARCHAR` |
| New table does not appear | Metadata is cached, wait for `metadata.cache-ttl` |
| `Access Denied: Cannot insert into table ...` | The connector is read-only |
| Query is slow and `EXPLAIN` shows `ScanFilter` or `Aggregate` above the scan | That part is not pushed down, see [Pushdown](#pushdown) |

## More documentation

- User documentation: [`docs/src/main/sphinx/connector/databricks.md`](../../docs/src/main/sphinx/connector/databricks.md)
- Local stack walkthrough: [`docker/cdata/DATABRICKS.md`](../../docker/cdata/DATABRICKS.md)
- Design notes: [`research/databricks`](../../research/databricks)
- Review findings and measurements: [`research/code-quality`](../../research/code-quality/README.md)

## Contributing

Follow `.github/DEVELOPMENT.md`. Tests must run without a Databricks account, except
`TestDatabricksConnectorTest`. Never add tokens, workspace hosts or customer data to fixtures.
