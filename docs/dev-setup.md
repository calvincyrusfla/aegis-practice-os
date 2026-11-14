# Developer setup

This guide takes a Windows machine from nothing to running the tests and the server. Commands are given for PowerShell first, with bash equivalents (macOS, Linux, or Git Bash on Windows) where they differ.

## 1. Install Python 3.13

1. Download the Python 3.13 Windows installer (64-bit) from <https://www.python.org/downloads/windows/>.
2. Run it and tick **Add python.exe to PATH** on the first screen, then choose **Install Now**.
3. Open a new PowerShell window and check:

   ```powershell
   python --version
   ```

   It should print `Python 3.13.x`.

On macOS or Linux, install Python 3.13 from python.org or your package manager and use `python3` where this guide says `python`.

## 2. Install PostgreSQL 16

1. Download the PostgreSQL 16 installer for Windows from EDB: <https://www.enterprisedb.com/downloads/postgres-postgresql-downloads>.
2. Run it and keep the defaults: port **5432**, all components selected (PostgreSQL Server, pgAdmin, Command Line Tools).
3. When it asks for a password for the `postgres` superuser, choose one and **remember it**; you need it in the next step.
4. Skip Stack Builder at the end.

Aegis uses PostgreSQL only; SQLite is not supported.

## 3. Create the role and database

Open PowerShell and connect as the `postgres` superuser (enter the password from step 2):

```powershell
& "C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -h localhost -p 5432
```

Bash:

```bash
psql -U postgres -h localhost -p 5432
```

At the `postgres=#` prompt, run:

```sql
CREATE ROLE aegis LOGIN PASSWORD 'aegis' CREATEDB;
CREATE DATABASE aegis OWNER aegis;
\q
```

The `aegis` database is for running the server. The tests connect to the `postgres` database as `aegis` and create their own throwaway databases, which is why the role needs `CREATEDB`.

## 4. Get the code and create a virtual environment

```powershell
git clone <repository-url> aegis-practice-os
cd aegis-practice-os
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
```

If PowerShell refuses to run `Activate.ps1`, allow local scripts once for your user and try again:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

Bash:

```bash
git clone <repository-url> aegis-practice-os
cd aegis-practice-os
python3 -m venv .venv
source .venv/bin/activate          # Git Bash on Windows: source .venv/Scripts/activate
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
```

## 5. Set the database URLs

For the current PowerShell session:

```powershell
$env:AEGIS_DATABASE_URL = "postgresql+psycopg://aegis:aegis@localhost:5432/aegis"
$env:AEGIS_TEST_DATABASE_URL = "postgresql+psycopg://aegis:aegis@localhost:5432/postgres"
```

To keep them permanently for your Windows user (takes effect in **new** windows only):

```powershell
setx AEGIS_DATABASE_URL "postgresql+psycopg://aegis:aegis@localhost:5432/aegis"
setx AEGIS_TEST_DATABASE_URL "postgresql+psycopg://aegis:aegis@localhost:5432/postgres"
```

Bash (add these lines to `~/.bashrc` to keep them):

```bash
export AEGIS_DATABASE_URL="postgresql+psycopg://aegis:aegis@localhost:5432/aegis"
export AEGIS_TEST_DATABASE_URL="postgresql+psycopg://aegis:aegis@localhost:5432/postgres"
```

## 6. Migrate, test and run

With the virtual environment active and the variables set:

```powershell
python -m aegis migrate
python -m pytest -q
python -m aegis serve
```

Then open <http://127.0.0.1:8700/health> in a browser. It should report that the server is healthy. Stop the server with `Ctrl+C`.

## Troubleshooting

### Port 5432 is already in use

Another PostgreSQL (or another program) is listening on 5432. Find it:

```powershell
Get-NetTCPConnection -LocalPort 5432 | Select-Object OwningProcess
Get-Process -Id <OwningProcess>
```

Bash: `lsof -i :5432` (macOS/Linux) or `netstat -ano | grep 5432` (Git Bash).

Stop the other service (for an older PostgreSQL, open **Services**, find `postgresql-x64-NN` and stop it), or reinstall PostgreSQL 16 on another port and change `5432` in both URLs to match.

### password authentication failed for user "aegis"

The role is missing or has a different password. Connect as `postgres` (step 3) and run:

```sql
ALTER ROLE aegis WITH LOGIN PASSWORD 'aegis' CREATEDB;
```

If the failure is for user `postgres`, you are using the wrong superuser password from the installer. Check the URLs too: `echo $env:AEGIS_DATABASE_URL` (PowerShell) or `echo "$AEGIS_DATABASE_URL"` (bash). Remember that `setx` does not change the window you ran it in.

### psql is not recognized

The installer does not add PostgreSQL to PATH. Either use the full path shown in step 3, or add it for the current session:

```powershell
$env:Path += ";C:\Program Files\PostgreSQL\16\bin"
```

To add it permanently, open **Edit the system environment variables** > **Environment Variables**, edit **Path** under your user, add `C:\Program Files\PostgreSQL\16\bin`, and open a new window.
