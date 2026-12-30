# Trino to Databricks through the CData driver: end-to-end flow

This page explains how a query typed in Trino reaches a Databricks SQL warehouse through the
**CData Databricks JDBC driver**, and how the rows come back. It covers the catalog
`databricks_cdata` of the local stack in this directory.

The same warehouse is also reachable without CData, through the native `databricks` plugin. That
path is described in [`DATABRICKS.md`](DATABRICKS.md). The two are compared at the
[end of this page](#cdata-or-native).

In one sentence: Trino's generic `cdata` connector turns your SQL into CData SQL, the CData driver
turns that into Databricks SQL and sends it to the warehouse, and the connector only reads.

## The pieces

```mermaid
flowchart LR
    U[You: SQL workbench or trino CLI] -->|SQL over HTTP 8080| T[Trino]
    T --> P[cdata plugin<br/>plugin/trino-cdata]
    P -->|JDBC, CData SQL| D[CData Databricks driver<br/>cdata.jdbc.databricks.jar]
    D -->|HTTPS 443, Databricks SQL| W[Databricks SQL warehouse]
    W --> UC[Unity Catalog tables]
```

| Piece | What it is | Where it lives |
| --- | --- | --- |
| Trino | The query engine you talk to | Container `cdata-trino-1`, port 8080 |
| `cdata` plugin | One generic Trino connector for every CData JDBC driver. Built on `trino-base-jdbc` | `plugin/trino-cdata`, in the image at `/usr/lib/trino/plugin/cdata` |
| CData Databricks driver | Commercial JDBC driver from CData. Not in Git | `drivers/cdata.jdbc.databricks.jar`, copied next to the plugin jar |
| License key | The CData runtime key (`RTK`) for this driver | `.env`, variable `CDATA_DATABRICKS_RTK` |
| Catalog file | Names the driver class, the warehouse and the Unity Catalog catalog | [`catalog/databricks_cdata.properties`](catalog/databricks_cdata.properties) |
| `.env` | Host, HTTP path, access token, license key. Git ignores it | `.env`, created from [`.env.example`](.env.example) |
| SQL warehouse | The Databricks compute that runs the SQL | Your Databricks workspace |

Nothing in the plugin is specific to Databricks. Zendesk and Shopify use the same plugin with a
different driver jar and catalog file.

## The catalog file

```properties
connector.name=cdata
cdata.driver-class=cdata.jdbc.databricks.DatabricksDriver

# Logged by Trino at startup. Keep secrets out of it.
connection-url=jdbc:databricks:Server=${ENV:DATABRICKS_HOST};HTTPPath=${ENV:DATABRICKS_HTTP_PATH};AuthScheme=PersonalAccessToken;Catalog=${ENV:DATABRICKS_CDATA_CATALOG}

# Redacted in logs.
cdata.connection-properties=Token=${ENV:DATABRICKS_TOKEN};RTK=${ENV:CDATA_DATABRICKS_RTK}

case-insensitive-name-matching=true
metadata.cache-ttl=10m
unsupported-type-handling=CONVERT_TO_VARCHAR
```

| Property | Why it is there |
| --- | --- |
| `cdata.driver-class` | Which driver of the plugin directory to load. Must be in the `cdata.jdbc` package |
| `connection-url` | Where the warehouse is. Trino logs this line, so it holds no secret |
| `Catalog=` in the URL | The one Unity Catalog catalog this Trino catalog shows. Without it the driver lists the tables of every catalog, and a table name that exists in two of them cannot be resolved |
| `cdata.connection-properties` | The access token and the license key. Marked security sensitive, so Trino prints `***` |
| `case-insensitive-name-matching` | Lets `retail.product_master` match whatever case the driver reports |
| `metadata.cache-ttl` | Schema, table and column listings are remembered for 10 minutes |
| `unsupported-type-handling` | A type the connector does not know is read as `varchar` instead of being hidden |

## How names map

| Trino | Databricks |
| --- | --- |
| catalog `databricks_cdata` | Unity Catalog catalog named by `DATABRICKS_CDATA_CATALOG` (here `solution`) |
| schema `retail` | schema `retail` |
| table `product_master` | table `product_master` |

So `databricks_cdata.retail.product_master` in Trino is `solution.retail.product_master` in
Databricks. For another Unity Catalog catalog, copy the catalog file and change `Catalog=`.

## What happens when Trino starts

1. `make start` builds an image: the base Trino image plus `drivers/` copied into
   `/usr/lib/trino/plugin/cdata/` and `catalog/` copied into `/etc/trino/catalog/`.
2. Docker Compose passes every variable of `.env` to the container. Trino replaces each
   `${ENV:...}` of the catalog file with its value.
3. Trino loads the `cdata` plugin and creates the catalog `databricks_cdata`.
4. `CDataDriverProvider` loads `cdata.jdbc.databricks.DatabricksDriver` from the plugin's own
   class loader, checks that the class is in the `cdata.jdbc` package, and asks the driver
   whether it accepts the `connection-url`.
5. It logs one line: `Loaded CData JDBC driver cdata.jdbc.databricks.DatabricksDriver version ...`.
   No connection to Databricks is opened yet.

## How a query runs

Example: `SELECT count(*) FROM databricks_cdata.retail.product_master`

```mermaid
sequenceDiagram
    participant U as You
    participant T as Trino coordinator
    participant C as cdata connector
    participant D as CData driver
    participant W as Databricks warehouse

    U->>T: SQL
    T->>C: which columns does retail.product_master have?
    C->>D: JDBC metadata calls (cached 10 min)
    D->>W: metadata request
    W-->>T: columns and types
    T->>C: can you take the filter, LIMIT, count(*)?
    C-->>T: yes or no, per part
    T->>C: one split: run the remote query
    C->>D: SELECT count(*) AS [c] FROM [solution].[retail].[product_master]
    D->>W: Databricks SQL over HTTPS
    W-->>D: result rows
    D-->>C: JDBC ResultSet
    C-->>T: Trino pages
    T-->>U: rows
```

Step by step:

1. **Parse and analyse.** Trino resolves `databricks_cdata.retail.product_master`. The connector
   asks the driver for schemas, tables and columns through standard JDBC metadata calls. Answers
   are cached for `metadata.cache-ttl`.
2. **Map types.** `CDataClient.toColumnMapping` turns each JDBC type the driver reports into a
   Trino type (see [Data types](#data-types)).
3. **Plan pushdown.** The optimizer offers the filter, the `LIMIT` and the aggregation to the
   connector. The connector accepts what is safe (see [What is pushed down](#what-is-pushed-down))
   and Trino keeps the rest.
4. **One split.** A scan is always one split, so one worker runs one remote query on one JDBC
   connection. There is no parallel read of a table.
5. **Build the remote SQL.** `CDataQueryBuilder` writes CData SQL. Names are quoted with square
   brackets, and a small numeric range becomes an `IN` list.
6. **Open the connection.** `CDataConnectionFactory` asks the driver for a connection with the
   URL plus `Token` and `RTK`. If the driver's error text contains a secret, it is replaced by
   `***` before Trino sees it.
7. **The driver runs it.** The CData driver checks its license, signs in to the warehouse with
   the personal access token, translates CData SQL into Databricks SQL and sends it over HTTPS.
8. **Rows come back.** The driver returns a JDBC `ResultSet`. Trino reads it row by row into
   pages, applies whatever was not pushed down (remaining filters, joins, `GROUP BY`,
   `ORDER BY`), and returns the result.

### See it for yourself

```sql
EXPLAIN SELECT count(*) FROM databricks_cdata.retail.product_master;
```

The plan shows the SQL handed to the driver:

```
TableScan[table = databricks_cdata:Query[SELECT count(*) AS [_pfgnrtd_0] FROM [solution].[retail].[product_master]] ...
```

The square brackets are CData's quoting, which shows the query went through the CData driver.
`system.metadata.catalogs` also reports the connector of each catalog:

```sql
SELECT catalog_name, connector_name FROM system.metadata.catalogs WHERE catalog_name LIKE 'databricks%';
-- databricks_cdata | cdata
-- databricks       | databricks
```

## What is pushed down

Pushed down means Databricks does the work, and fewer rows travel to Trino.

| Part of the query | Pushed down | Note |
| --- | --- | --- |
| Column list | Yes | Only the columns you select are read |
| Filter on integer, decimal, boolean | Yes | |
| Filter on text | Equality only | Trino applies it again, because the driver's string comparison rules are not documented |
| Filter on `double`, `real`, date, timestamp | No | Trino filters after reading |
| `LIMIT` | Yes, when no filter is left for Trino | Trino keeps its own `LIMIT` too |
| `count(*)` without `GROUP BY` | Yes | |
| Other aggregates, `GROUP BY`, `ORDER BY`, joins | No | Trino does them |

Example: `WHERE category = 'Dairy' AND shelf_life_days > 10 LIMIT 5` sends both conditions to
the driver, Trino checks `category` again, and so the `LIMIT` is applied in Trino.

## Data types

| The driver reports | Trino shows |
| --- | --- |
| `BIT`, `BOOLEAN` | `boolean` |
| `TINYINT`, `SMALLINT`, `INTEGER`, `BIGINT` | the same integer type |
| `REAL` | `real` |
| `FLOAT`, `DOUBLE` | `double` |
| `DECIMAL(p, s)` up to precision 38 | `decimal(p, s)` |
| `VARCHAR` and other text types | `varchar` without a length, because the length a CData driver reports is not enforced |
| `BINARY` types | `varbinary` |
| `DATE` | `date` |
| `TIMESTAMP` | `timestamp(6)` |
| Anything else | `varchar`, through `unsupported-type-handling=CONVERT_TO_VARCHAR` |

## Sign-in and secrets

- The catalog signs in as **one identity**: the owner of `DATABRICKS_TOKEN`. Every Trino user
  sees what that token may see in Unity Catalog.
- The token and the license key are in `.env`, reach the container as environment variables, and
  are passed to the driver as connection properties, never in the URL.
- `.env` and `drivers/` are ignored by Git. Never commit them.

## Read-only

The connector refuses `INSERT`, `UPDATE`, `DELETE`, `CREATE TABLE` and raw statements. Nothing
Trino does through this catalog changes data in Databricks.

## Run it

```bash
cd docker/cdata

# once: create .env from .env.example and set
#   DATABRICKS_HOST, DATABRICKS_HTTP_PATH, DATABRICKS_TOKEN
#   CDATA_DATABRICKS_RTK, DATABRICKS_CDATA_CATALOG
# once: put cdata.jdbc.databricks.jar into drivers/

TRINO_IMAGE=trino-with-cdata:workbench make start

docker exec cdata-trino-1 trino --execute "SHOW SCHEMAS FROM databricks_cdata"
docker exec cdata-trino-1 trino --execute "SELECT count(*) FROM databricks_cdata.retail.product_master"
```

The driver jar comes from CData: their download page, or their Maven repository
`https://maven.cdata.com/p/jdbc/` (artifact `cdata:databricks-jdbc`).

## Checked results

The same queries were run through Trino with CData and directly on the warehouse:

| Check | Trino + CData | Databricks direct |
| --- | --- | --- |
| `retail.product_master` rows | 41 | 41 |
| `retail.store_master` rows | 25 | 25 |
| `retail.pos_inventory_snapshot` rows | 724 | 724 |
| `product_master`: distinct categories, sum of cost, sum of shelf life | 8, 13784.5, 12046 | 8, 13784.5, 12046 |

## Check each step when something fails

| Symptom | Likely cause | What to do |
| --- | --- | --- |
| Catalog missing from `SHOW CATALOGS` | The catalog file did not load | `make logs`, look for `databricks_cdata` |
| `CData JDBC driver class ... not found` | Driver jar is not in the plugin directory | Put the jar in `drivers/`, then `make start` |
| License error from the driver | `CDATA_DATABRICKS_RTK` empty or for another driver | Fix `.env`, restart |
| `Please ensure your Databricks SQL Warehouse is running` | The warehouse is asleep and starting | Run the query again after a few seconds |
| Authentication error | Token expired or wrong host or HTTP path | Fix `.env`, restart |
| `Schema ... does not exist` | The schema is in another Unity Catalog catalog | Check `DATABRICKS_CDATA_CATALOG` |
| A new table does not show | Metadata cache | Wait 10 minutes, or in the workbench click "Refresh all metadata" |

## Limits

- One split per scan: a large table is read on one connection, row by row.
- One identity per catalog: no per-user access.
- `GROUP BY`, `ORDER BY`, joins and most aggregates run in Trino, after the rows were fetched.
- Filters on dates, timestamps and floating point columns are not pushed down.
- A sleeping warehouse fails the first query instead of waiting.

## CData or native

| | `databricks_cdata` (this page) | `databricks` ([`DATABRICKS.md`](DATABRICKS.md)) |
| --- | --- | --- |
| Trino plugin | generic `cdata` | `databricks` |
| Driver | CData, commercial, needs a license key | Databricks JDBC 3.5.0, open source, bundled |
| Setup | Driver jar and license key to manage | Nothing to download |
| Unity Catalog catalog | `Catalog=` in the URL | `databricks.catalog` property, default catalog otherwise |
| Use it when | You already standardise on CData drivers for every source | You only need Databricks |
