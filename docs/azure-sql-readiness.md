# Azure SQL readiness (documentation only)

Nothing here provisions Azure resources or adds cloud cost, and no Azure connection has been tested. The connection layer
(`app/db/connection.py`) builds an ODBC string from `DB_SERVER`, `DB_DRIVER`, `DB_ENCRYPT` and
`DB_TRUST_SERVER_CERTIFICATE`, so an Azure SQL server name and encryption already fit the existing settings.

| Topic | Today | Needed later |
|---|---|---|
| Server name | `DB_SERVER=YOUR_SERVER.database.windows.net,1433` is a valid value | none |
| Encryption and certificates | `DB_ENCRYPT=true`; `DB_TRUST_SERVER_CERTIFICATE=false` is the default and setup refuses `true` for a remote server | none (Azure presents a trusted certificate) |
| Authentication | `windows` or `sql` only | Microsoft Entra / managed identity would need a new auth mode (`ActiveDirectoryMsi` etc.) in `build_odbc_connection_string` and Settings. Not implemented. |
| Databases | four fixed names | Azure SQL cannot `USE` another database on one connection; the explorer already opens one short-lived connection per database, which fits. Cross-database setup (`CREATE DATABASE`) differs on Azure (service tier, region). |
| `dq_reader` | a local Windows account | Windows accounts do not exist on Azure SQL; an Entra identity with SELECT only would replace it, and `app/ecommerce/guard.py` would need an equivalent identity rule. Until then Ecommerce stays Windows-only. |
| Secrets | `.env` is git-ignored | use a secret store (for example Key Vault) and inject variables; never commit credentials |
| Networking | local or LAN | restrict the server firewall to known addresses; prefer private endpoints |
| Environments | `APP_ENV` development/test/production | separate servers or databases and credentials per environment; setup refuses production |
