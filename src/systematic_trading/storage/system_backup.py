"""Optional application recovery backups. No live database restore or remote dependency.

Native consistent DB/queue snapshots plus all durable file roots go into restic.
Only fully readable, checked candidates are tagged system-complete. Interrupted
uploads keep their capture and reuse already uploaded content on reconnect.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from uuid import uuid4

from systematic_trading.runtime_io import exclusive_lock
from systematic_trading.storage.nas_sync import LocalDatabases, file_hash, read_json, write_json


class BackupStopped(RuntimeError):
    pass


class PendingSourceMissingError(FileNotFoundError):
    pass


def check_nas(repository: Path):
    value = str(repository)
    if value.startswith("\\\\"):
        with socket.create_connection((value[2:].split("\\", 1)[0], 445), timeout=2):
            pass
        # Windows SMB metadata calls can hang even with port 445 reachable.
        # Probe those in the cancellable child below, never on the worker thread.
        return
    if not repository.parent.is_dir():
        raise OSError("NAS backup parent is unavailable")


async def snapshot_nats(url, directory):
    import nats
    connection = await nats.connect(servers=[url], name="system-backup", connect_timeout=3,
                                    allow_reconnect=False)
    try:
        offset, streams = 0, []
        while True:
            response = json.loads((await connection.request("$JS.API.STREAM.NAMES",
                json.dumps({"offset": offset}).encode(), timeout=10)).data)
            if response.get("error"):
                raise RuntimeError("NATS stream inventory failed")
            names = response.get("streams", [])
            streams.extend(names)
            offset += len(names)
            if offset >= response.get("total", 0):
                break
            if not names:
                raise RuntimeError("Incomplete NATS stream inventory")
        directory.mkdir(parents=True, exist_ok=True)
        inventory = {}
        for name in streams:
            if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
                raise ValueError("Unsupported NATS stream name")
            subject = connection.new_inbox()
            subscription = await connection.subscribe(subject, pending_bytes_limit=32*1024**2)
            try:
                response = json.loads((await connection.request(f"$JS.API.STREAM.SNAPSHOT.{name}",
                    json.dumps(dict(deliver_subject=subject, no_consumers=False,
                                    chunk_size=131072, jsck=True)).encode(), timeout=120)).data)
                if response.get("error"):
                    raise RuntimeError(f"NATS snapshot failed: {name}")
                with (directory / (name + ".snapshot")).open("wb") as output:
                    while True:
                        message = await subscription.next_msg(timeout=120)
                        if not message.data:
                            break
                        output.write(message.data)
                        if message.reply:
                            await message.respond(b"")
                inventory[name] = response
            finally:
                await subscription.unsubscribe()
        write_json(directory / "streams.json", inventory)
        return inventory
    finally:
        await connection.close()


class SystemBackup:
    def __init__(self, workspace, config, settings):
        self.workspace = Path(workspace).resolve()
        self.config, self.settings = config, settings
        self.local = self.workspace / "var/system-backup"
        self.local.mkdir(parents=True, exist_ok=True)
        self.run_dir = self.workspace / "var/run"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.stop_path = self.run_dir / "system_backup.stop"
        self.state_path = self.run_dir / "system_backup.state.json"
        self.state = read_json(self.state_path) if self.state_path.exists() else {}
        self.repository = Path(config["repository"])
        self.stage = Path(config["staging_root"]).resolve()
        # Never permit cleanup to target a drive, the workspace, or a source root.
        sources = [self.resolve(p) for p in config["required_paths"]]
        if len(self.stage.parts) < 3 or any(p == self.stage or p.is_relative_to(self.stage) for p in sources):
            raise ValueError("Unsafe backup staging root")
        if any(self.stage.is_relative_to(p) for p in sources):
            raise ValueError("Backup staging must be outside all source roots")
        self.password = self.resolve(config["password_file"])
        if not self.password.is_relative_to(self.workspace / "var/private"):
            raise ValueError("Recovery key must stay in excluded var/private")
        self.binary = self.resolve(config["restic_binary"])

    def resolve(self, path):
        return (self.workspace / path).resolve()

    def status(self, status, **fields):
        self.state.update(status=status, at=datetime.now(UTC).isoformat(), **fields)
        write_json(self.state_path, self.state)
        self.heartbeat()

    def heartbeat(self):
        from systematic_trading.services.health import write_service_state_file
        status = self.state.get("status", "starting")
        write_service_state_file(self.run_dir / "system_backup.health.json", service_id="system_backup",
            running=status not in {"disabled", "paused"}, last_error=self.state.get("error"),
            message="Full recovery backup: " + status, details=self.state)

    def command(self, args, *, env=None, timeout=None, stall_timeout=None, capture_output=True):
        """Bounded child process; shutdown cancels work, never waits for NAS upload."""
        output = self.local / "command.stdout.log"
        errors = self.local / "command.stderr.log"
        with output.open("wb") as stdout, errors.open("wb") as stderr:
            process = subprocess.Popen(list(map(str, args)), cwd=self.workspace, env=env,
                stdout=stdout, stderr=stderr,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            deadline = time.monotonic() + (timeout or self.config.get("command_timeout_seconds", 21600))
            # A reachable-but-hung NAS/SMB call can block restic forever without
            # writing output. Bound silence separately so a wedged upload cannot
            # keep the capture/retirement locks until the long command timeout.
            limit = stall_timeout if stall_timeout is not None else self.config.get("stall_timeout_seconds", 900)
            try:
                limit = float(limit)
            except (TypeError, ValueError):
                limit = 900.0
            last_size, last_output = -1, time.monotonic()
            next_heartbeat = 0
            try:
                while process.poll() is None:
                    if self.stop_path.exists():
                        raise BackupStopped("Backup paused for local shutdown")
                    now = time.monotonic()
                    if now > deadline:
                        raise TimeoutError("Backup command timed out; retry will reuse uploaded content")
                    if limit > 0:
                        size = os.fstat(stdout.fileno()).st_size + os.fstat(stderr.fileno()).st_size
                        if size != last_size:
                            last_size, last_output = size, now
                        elif now - last_output > limit:
                            raise TimeoutError(
                                f"{Path(args[0]).name} produced no output for "
                                f"{int(now - last_output)} seconds; the stalled command timed out")
                    if now >= next_heartbeat:
                        self.heartbeat()
                        next_heartbeat = now+30
                    time.sleep(.25)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=10)
        if process.returncode:
            # A restic exit 3 creates an incomplete snapshot. Never tag it complete.
            raise RuntimeError(f"{Path(args[0]).name} failed (exit {process.returncode}); inspect var/system-backup/command.stderr.log")
        return output.read_text(encoding="utf8", errors="replace") if capture_output else ""

    def restic(self, *args, timeout=None, stall_timeout=None):
        env = os.environ.copy()
        env.update(RESTIC_REPOSITORY=str(self.repository), RESTIC_PASSWORD_FILE=str(self.password),
                   RESTIC_CACHE_DIR=str(self.local / "cache"), RESTIC_PROGRESS_FPS='0.1')
        return self.command([self.binary, "--json", *args], env=env,
            timeout=timeout, stall_timeout=stall_timeout)

    def initialize_repository(self):
        if not self.binary.is_file():
            raise RuntimeError("Run scripts/install_restic.py to provision verified restic")
        probe = json.loads(self.command([sys.executable, "-c",
            "import json,sys; from pathlib import Path; p=Path(sys.argv[1]); "
            "print(json.dumps(dict(parent=p.parent.is_dir(), configured=(p/'config').is_file(), "
            "nonempty=p.exists() and any(p.iterdir()))))", self.repository], timeout=30))
        if not probe["parent"]:
            raise OSError("NAS backup parent is unavailable")
        if probe["configured"]:
            if not self.password.is_file():
                raise RuntimeError("Existing backup requires its recovery key; never generate a replacement")
            return
        if probe["nonempty"]:
            raise RuntimeError("Backup repository contains data but has no config; preserve it for repair")
        # Provision once, retaining the same key if initialization is interrupted.
        if not self.password.exists():
            self.password.parent.mkdir(parents=True, exist_ok=True)
            with self.password.open("x", encoding="ascii") as stream:
                stream.write(secrets.token_urlsafe(48) + "\n")
        self.restic("init", "--repository-version", "2")

    def inventory_progress(self):
        now = time.monotonic()
        if now >= getattr(self, '_inventory_heartbeat_at', 0):
            if self.stop_path.exists():
                raise BackupStopped('Recovery inventory paused for local shutdown')
            self.heartbeat()
            self._inventory_heartbeat_at = now + 20

    def source_paths(self, dependencies=None):
        paths = [self.resolve(p) for p in self.config["required_paths"]]
        paths.append(self.settings.market_data_storage_policy_path.resolve())
        policy = read_json(self.settings.market_data_storage_policy_path)
        paths.append(Path(policy["hot_spool_root"]).resolve())
        archive = policy.get("local_archive_root")
        if archive and Path(archive).exists():
            paths.append(Path(archive).resolve())
        # Explicit model/FX inputs and governed roots may be outside configured
        # machine defaults. The dependency inventory defines required coverage.
        from systematic_trading.storage.dependencies import dependency_receipt
        dependencies = dependencies if dependencies is not None else dependency_receipt(self.settings)
        paths.extend(Path(p).resolve() for p in dependencies.get("files", {}))
        if self.config.get('scope') == 'recovery-v1':
            # A pinned bundle manifest represents its entire sealed directory.
            # Its payload must accompany it even outside configured roots.
            for name in dependencies.get('files', {}):
                path = Path(name)
                if path.name in {'manifest.json', 'run.json'}:
                    paths.append(path.parent.resolve())
        paths.extend(Path(item["root"]).resolve() for item in dependencies.get("governed_roots", []))
        if self.settings.lean_runtime_backend=='native':
            runtime=read_json(self.workspace/'config/native-runtime.json')['lean']
            runtime_keys = ('manifest', 'acceptance') if self.config.get('scope') == 'recovery-v1' else (
                'engine_root','data_root','python_root','dotnet_root','manifest','acceptance')
            paths.extend(Path(runtime[key]).resolve() for key in runtime_keys)
        if self.config.get('scope') == 'recovery-v1':
            # Registered frozen inputs can live in research directories. Include
            # their declared files and audited parent chain, not the experiment.
            from systematic_trading.research.governed_inputs import GovernedInputs
            for name in self.config.get('input_manifests', []):
                manifest_path = self.resolve(name)
                record = read_json(manifest_path)
                paths.append(manifest_path)
                dependencies['files'][str(manifest_path)] = file_hash(manifest_path)
                for relative, expected in record['files'].items():
                    path = self.resolve(relative)
                    if file_hash(path) != expected:
                        raise ValueError('Frozen recovery input changed: ' + relative)
                    paths.append(path)
                    dependencies['files'][str(path)] = expected
                pin = record.get('price_pin')
                reader = GovernedInputs(Path(pin['root']), pin['batch']) if pin else None
                while reader:
                    paths.append(reader.root.resolve())
                    pin = dict(root=str(reader.root.resolve()), manifest_sha256=file_hash(reader.root/'manifest.json'))
                    if pin not in dependencies['governed_roots']:
                        dependencies['governed_roots'].append(pin)
                    reader = reader.parent
        unique = sorted(set(paths), key=lambda p: (len(p.parts), str(p)))
        roots = []
        root_set = set()
        for index, path in enumerate(unique):
            if index % 1024 == 0:
                self.inventory_progress()
            if not path.exists():
                raise FileNotFoundError(f"Required recovery source missing: {path}")
            if path == self.stage or path.is_relative_to(self.stage):
                raise ValueError("Recovery source cannot be inside staging")
            if not any(parent in root_set for parent in path.parents):
                roots.append(path)
                root_set.add(path)
        return roots, dependencies

    def prune(self, *, dry_run=False):
        """Retain the current verified recovery point; never group by changing paths."""
        acceptance = self.resolve(self.config.get('retention_acceptance', 'var/system-backup/restore-acceptance.json'))
        proof = read_json(acceptance)
        if (not proof.get('passed') or proof.get('repository') != str(self.repository)
                or proof.get('scope') != 'recovery-v1' or self.config.get('scope') != 'recovery-v1'):
            raise ValueError('A passed restore of the recovery-only repository is required before pruning')
        from systematic_trading.storage.recovery_checks import recovery_policy_hash
        if proof.get('policy_sha256') != recovery_policy_hash(self.config):
            raise ValueError('Recovery coverage changed; verify a new restore before pruning')
        snapshot = self.state.get('snapshot', '')
        if self.state.get('status') not in {'complete', 'paused'} or not re.fullmatch(r'[0-9a-f]{64}', snapshot):
            raise ValueError('Pruning requires a current complete snapshot')
        rows = json.loads(self.restic('snapshots', snapshot))
        if len(rows) != 1 or not {'system-complete', 'recovery-v1'} <= set(rows[0].get('tags', [])):
            raise ValueError('Current snapshot is not a complete recovery-only capture')
        capture_tag = next((t for t in rows[0]['tags'] if t.startswith('capture-')), None)
        if not capture_tag:
            raise ValueError('Current capture tag is missing')
        sql_config = self.workspace/'config/database-sync.json'
        sync = None
        if not dry_run and sql_config.exists() and read_json(sql_config).get('recovery_only'):
            from systematic_trading.storage.optional_sync import OptionalNasSync
            config = read_json(sql_config)
            sync = OptionalNasSync(self.workspace, config, LocalDatabases(self.workspace, config, self.settings))
            # Publish the verified replacement locator before forgetting its
            # predecessor. A later cleanup failure must not strand a stale ID.
            with sync.local_lock(), sync.lock():
                sync.publish_recovery_locator(proof, snapshot)
        env = dict(os.environ, RESTIC_REPOSITORY=str(self.repository),
                   RESTIC_PASSWORD_FILE=str(self.password), RESTIC_CACHE_DIR=str(self.local / 'cache'),
                   RESTIC_PROGRESS_FPS='0.1')
        args = [self.binary, 'forget', '--compact', '--host', socket.gethostname(),
                '--tag', 'system-complete', '--tag', 'system-candidate', '--group-by', 'host',
                '--keep-tag', capture_tag]
        args += ['--dry-run'] if dry_run else []
        self.command(args, env=env, capture_output=False)
        if not dry_run:
            # A retry may find no more snapshot references to forget after a
            # previous repack was interrupted. Always finish physical cleanup;
            # forget --prune only runs prune when it deletes new references.
            # Explicit progress keeps long non-interactive repacks observable
            # without disabling the stalled-command guard.
            self.command([self.binary, 'prune', '--max-unused', '0'], env=env, capture_output=False)
        write_json(self.local / 'retention-latest.json', dict(at=datetime.now(UTC).isoformat(),
            kept_snapshot=snapshot, dry_run=dry_run, scope='recovery-v1'))
        if sync is not None:
            with sync.local_lock(), sync.lock():
                sync.retire_generations(proof, snapshot)
        if not dry_run and self.config.get('recycle_root'):
            from systematic_trading.storage.recovery_retention import validate_recycle_mapping, purge_recycled_backups
            recycle = self.config['recycle_root']
            validate_recycle_mapping(recycle, str(self.repository))
            # NAS recycle bins otherwise retain every successfully pruned byte.
            # Check the retained live repository before purging retired copies.
            self.restic('check')
            purge_recycled_backups(recycle, self.repository, self.local/'recycle-retention-latest.json',
                                   progress=self.inventory_progress)

    def clickhouse(self, query):
        return json.loads(self.command(["docker", "exec", self.config["clickhouse_container"],
            "clickhouse-client", "--query", query + " FORMAT JSON"], timeout=120))

    def capture_clickhouse(self, target):
        container = self.config["clickhouse_container"]
        previous = self.state.get("native_backup")
        previous_id = self.state.get("native_backup_id", "")
        if previous and re.fullmatch(r"/var/lib/clickhouse/backups/system-[0-9a-f]{32}", previous) and re.fullmatch(r"[0-9a-f-]{36}", previous_id):
            active = self.clickhouse(f"SELECT status FROM system.backups WHERE id='{previous_id}'")["data"]
            if active and active[0]["status"] == "CREATING_BACKUP":
                raise RuntimeError("Previous native capture is still running; retry after it completes")
            # Only our generated, recorded native capture may be removed. A
            # crash between native capture and docker cp must not leak 25+ GiB
            # on every automatic retry. The pending manifest is created later.
            self.command(["docker", "exec", container, "rm", "-rf", "--", previous], timeout=60)
        identifier = "system-" + uuid4().hex
        native = "/var/lib/clickhouse/backups/" + identifier
        # Installation is repeatable and does not restart the server. Compose
        # mounts the same reviewed configuration on future container creation.
        # A future Compose-created container mounts this read-only. Only install
        # the file into an older container that predates that mount.
        configured = self.command(["docker", "exec", container, "sh", "-c",
            "if test -f /etc/clickhouse-server/config.d/system-backup.xml; then cat /etc/clickhouse-server/config.d/system-backup.xml; fi"], timeout=30)
        expected = (self.workspace / "deploy/clickhouse/backup.xml").read_text(encoding="utf8")
        if configured.strip() != expected.strip():
            self.command(["docker", "cp", self.workspace / "deploy/clickhouse/backup.xml",
                          container + ":/etc/clickhouse-server/config.d/system-backup.xml"], timeout=30)
        self.command(["docker", "exec", container, "clickhouse-client", "--query", "SYSTEM RELOAD CONFIG"], timeout=30)
        databases = [r["name"] for r in self.clickhouse("SELECT name FROM system.databases")['data']
                     if r["name"] not in {"system", "INFORMATION_SCHEMA", "information_schema"}]
        if not {"analytics", "market_data"}.issubset(databases):
            raise RuntimeError("Essential ClickHouse databases are missing")
        identifiers = ", ".join("DATABASE `" + name.replace("`", "``") + "`" for name in databases)
        response = self.clickhouse(f"BACKUP {identifiers} TO File('{native}') ASYNC")
        backup_id = response["data"][0]["id"]
        self.status("capturing_clickhouse", native_backup=native, native_backup_id=backup_id)
        deadline = time.monotonic()+3600
        while True:
            result = self.clickhouse(f"SELECT status, error FROM system.backups WHERE id='{backup_id}'")["data"]
            if not result:
                raise RuntimeError("ClickHouse backup status missing")
            status = result[0]["status"]
            if status == "BACKUP_CREATED":
                break
            if status != "CREATING_BACKUP" or time.monotonic() > deadline:
                raise RuntimeError("ClickHouse native backup failed or timed out")
            if self.stop_path.exists():
                raise BackupStopped("Native backup continues locally; upload deferred")
            time.sleep(1)
        target.mkdir()
        self.status("copying_clickhouse", error=None)
        self.command(["docker", "cp", container + ":" + native + "/.", target])
        if not (target / ".backup").is_file():
            raise RuntimeError("ClickHouse backup metadata missing after copy")
        # Fixed validated generated child, never a user-controlled shell path.
        self.command(["docker", "exec", container, "rm", "-rf", "--", native], timeout=60)
        return dict(databases=databases, version=self.clickhouse("SELECT version() AS version")["data"][0]["version"])

    def capture(self):
        self.status("inventorying_sources", error=None)
        # Native capture obtains its authoritative inventory inside the exported
        # SQL snapshot below. Do not hash every retained model/run twice.
        sources, dependencies = ([], {}) if self.settings.market_data_store_backend == 'parquet' else self.source_paths()
        if self.stop_path.exists():
            raise BackupStopped("Backup inventory paused for local shutdown")
        self.stage.mkdir(parents=True, exist_ok=True)
        marker = self.stage / ".system-backup-staging"
        if any(self.stage.iterdir()) and not marker.exists():
            raise ValueError("Refusing to replace unrecognized staging contents")
        marker.touch()
        capture = self.stage / "capture"
        if capture.exists():
            # Resolved, dedicated child checked before recursive removal.
            if capture.is_symlink() or capture.resolve().parent != self.stage:
                raise ValueError("Unsafe capture cleanup path")
            shutil.rmtree(capture)
        capture.mkdir()
        started = datetime.now(UTC).isoformat()
        self.status("capturing_postgres", error=None)
        databases = LocalDatabases(self.workspace, {"postgres": True, "sqlite_paths": []}, self.settings)
        if self.settings.market_data_store_backend=='parquet':
            # The SQL dump and analytical dependency inventory share one
            # exported PostgreSQL snapshot. Later publications cannot make the
            # restore prerequisite list disagree with the captured SQL state.
            from systematic_trading.storage.dependencies import native_backup_snapshot
            with native_backup_snapshot(self.settings, progress=self.inventory_progress) as (snapshot,dependencies):
                if self.config.get('scope') == 'recovery-v1':
                    from psycopg import sql
                    from systematic_trading.storage.recovery_checks import database_checks
                    with databases.connection() as connection:
                        connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                        connection.execute(sql.SQL('SET TRANSACTION SNAPSHOT {}').format(sql.Literal(snapshot)))
                        write_json(capture/'restore-checks.json', database_checks(connection))
                databases.pg('pg_dump','--no-password','--format=custom','--compress=0','--no-owner',
                    '--snapshot',snapshot,'--file',capture/'postgres.dump')
            sources,_=self.source_paths(dependencies)
        else:
            databases.pg("pg_dump", "--no-password", "--format=custom", "--compress=0", "--no-owner",
                         "--file", capture / "postgres.dump")
        databases.pg("pg_restore", "--list", capture / "postgres.dump")
        postgres_at = datetime.now(UTC).isoformat()
        if self.settings.market_data_store_backend=='parquet':
            self.status('capturing_native_analytics', native_backup=None, native_backup_id=None)
            # Only committed fragments from the SQL snapshot are included.
            clickhouse=None
            native=dependencies['native_analytics']
            write_json(capture/'native-analytics.json',native)
        else:
            self.status("capturing_clickhouse")
            clickhouse = self.capture_clickhouse(capture / "clickhouse")
            native=None
        self.status("capturing_queue")
        streams = asyncio.run(snapshot_nats(self.config["nats_url"], capture / "nats"))
        write_json(capture / "dependencies.json", dependencies)
        if self.config.get('scope') == 'recovery-v1':
            from systematic_trading.storage.recovery_checks import capture_code
            capture_code(self.workspace, capture)
        self.status("hashing_capture")
        files = {}
        for path in capture.rglob("*"):
            if self.stop_path.exists():
                raise BackupStopped("Capture hashing paused for local shutdown")
            if path.is_file():
                files[str(path.relative_to(capture)).replace("\\", "/")] = dict(sha256=file_hash(path), bytes=path.stat().st_size)
        manifest = dict(schema_version=1, scope=self.config.get('scope', 'full-system'),
            market_data_store_backend=self.settings.market_data_store_backend,
            captured_from=started, postgres_at=postgres_at,
            captured_to=datetime.now(UTC).isoformat(), host=socket.gethostname(),
            workspace=str(self.workspace), postgres_database=self.settings.postgres_database,
            clickhouse=clickhouse,native_analytics=native,nats_streams=list(streams), files=files,
            sources=list(map(str, sources)), excludes=self.config["exclude"],
            consistency="Each database/stream is native-consistent; live files are read during upload. Not a global transaction or disk image. Reconcile before execution after restore.",
            credentials="Reprovision private credentials and retain the separate restic recovery key.")
        write_json(capture / "manifest.json", manifest)
        write_json(self.local / "pending.json", dict(capture=str(capture), manifest_sha256=file_hash(capture/"manifest.json"),
                                                      captured_at=manifest["captured_to"], sources=list(map(str, sources))))
        return read_json(self.local / "pending.json")

    def publish(self, pending):
        capture = Path(pending["capture"])
        if capture != self.stage / "capture" or file_hash(capture / "manifest.json") != pending["manifest_sha256"]:
            raise ValueError("Pending capture identity changed")
        manifest = read_json(capture / "manifest.json")
        captured_backend = manifest.get("market_data_store_backend") or ("parquet" if manifest.get("native_analytics") else "clickhouse")
        if captured_backend != self.settings.market_data_store_backend:
            raise ValueError("Pending capture uses a different analytics backend; retire its pending record and capture the current native state before publishing")
        if manifest.get('scope', 'full-system') != self.config.get('scope', 'full-system'):
            raise ValueError('Pending capture scope differs; preserve the completed backup and recapture')
        # Preserve effective non-secret .env settings (ports, identities, paths,
        # feature flags) without putting private credentials on the NAS.
        raw_settings = self.settings.model_dump(mode="json")
        omitted = [name for name in raw_settings if any(word in name.lower()
                   for word in ("password", "secret", "token", "api_key"))]
        runtime_settings = self.stage / "runtime-settings.json"
        profile_path = self.run_dir / "local_recovery.profile.json"
        launch_profile = json.loads(profile_path.read_text(encoding="utf-8-sig")) if profile_path.exists() else None
        write_json(runtime_settings, dict(settings={name: value for name, value in raw_settings.items() if name not in omitted},
            launch_profile=launch_profile, reprovision_fields=omitted, backup_excludes=self.config["exclude"],
            note="Review restored environment and paper policy before starting services."))
        paths = [capture, runtime_settings, *map(Path, pending["sources"])]
        missing = [p for p in paths if not p.exists()]
        if missing:
            sample = ", ".join(str(p) for p in missing[:3])
            raise PendingSourceMissingError(
                f"A required pending backup source is missing ({len(missing)} missing, e.g. {sample})"
            )
        paths_file = self.local / "sources.txt"
        paths_file.write_text("\n".join(map(str, paths))+"\n", encoding="utf8")
        exclude_file = self.local / "exclude.txt"
        exclude_file.write_text("\n".join(self.config["exclude"])+"\n", encoding="utf8")
        self.status("uploading", error=None, capture_at=pending["captured_at"])
        self.restic("unlock", timeout=120)  # Only restic-proven stale locks; never --remove-all.
        backup_args = ["backup", "--tag", "system-candidate", "--host", socket.gethostname(),
            "--files-from-verbatim", str(paths_file), "--iexclude-file", str(exclude_file)]
        capture_tag = 'capture-' + pending['manifest_sha256']
        backup_args.extend(['--tag', capture_tag])
        if self.config.get('scope') == 'recovery-v1':
            backup_args.extend(['--tag', 'recovery-v1'])
        # Native committed fragment lists change with each publication. Restic's
        # default host+paths grouping otherwise misses the previous snapshot and
        # needlessly rereads every unchanged source file.
        previous_snapshot = self.state.get("snapshot") or ""
        if re.fullmatch(r"[0-9a-f]{64}", previous_snapshot):
            backup_args.extend(["--parent", previous_snapshot])
        output = self.restic(*backup_args)
        summaries = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
        summary = next((item for item in reversed(summaries) if item.get("message_type") == "summary"), None)
        if not summary or not summary.get("snapshot_id"):
            raise RuntimeError("Backup command did not return a snapshot identity")
        snapshot = summary["snapshot_id"]
        self.status("verifying", candidate_snapshot=snapshot, summary=summary)
        self.restic("check")
        # Decrypt/read the manifest independently from the NAS and compare bytes.
        # Windows absolute paths appear under /D/... in restic snapshots.
        manifest_path = "/" + str(capture / "manifest.json").replace("\\", "/").replace(":", "")
        restored = self.restic("dump", snapshot, manifest_path)
        if json.loads(restored) != read_json(capture / "manifest.json"):
            raise RuntimeError("NAS manifest readback mismatch")
        self.restic("tag", "--add", "system-complete", "--remove", "system-candidate", snapshot)
        # Tag changes the snapshot ID. Resolve the resulting immutable identity.
        snapshots = json.loads(self.restic("snapshots", "--tag", "system-complete," + capture_tag,
                                          "--host", socket.gethostname()))
        # --latest is per host/path group, so a changed source list can return
        # an older group's snapshot first. Tagging preserves the original ID.
        matches = [row for row in snapshots if row.get("original") == snapshot or row["id"] == snapshot]
        if len(matches) != 1:
            raise RuntimeError("Could not uniquely resolve the verified tagged snapshot")
        final_id = matches[0]["id"]
        self.status("complete", error=None, snapshot=final_id, completed_at=datetime.now(UTC).isoformat(),
                    captured_at=pending["captured_at"], candidate_snapshot=None,
                    verification="restic repository metadata check and decrypted manifest readback; full data scrub/restore is separate")
        (self.local / "pending.json").unlink()
        if self.config.get('retention_enabled'):
            try:
                self.prune()
                self.status('complete', retention_error=None)
            except Exception as exc:
                # A retention failure cannot invalidate a completed recovery point.
                self.status('complete', retention_error=str(exc))
        return final_id

    def once(self):
        if not self.config.get("enabled"):
            self.status("disabled", error=None)
            return None
        with exclusive_lock(self.local / "capture.lock"):
            try:
                # Retention cleanup probes this capture lock before deleting files,
                # and the tracked calculation has its own artifact lock. An upload
                # therefore never blocks strategy recalculation, and cleanup cannot
                # remove files while restic is reading them.
                self.status("connecting", error=None)
                check_nas(self.repository)  # Before expensive capture or NAS filesystem operations.
                self.initialize_repository()
                pending_path = self.local / "pending.json"
                resuming = pending_path.exists()
                pending = read_json(pending_path) if resuming else self.capture()
                try:
                    return self.publish(pending)
                except PendingSourceMissingError:
                    if not resuming:
                        raise
                    # A deferred pending capture can reference superseded governance/artifact
                    # paths retired while backup was offline. Discard only the stale pending
                    # descriptor and recapture fresh consistent state from live PostgreSQL.
                    # If the fresh capture still has a missing source, fail closed.
                    if pending_path.exists():
                        pending_path.unlink()
                    fresh = self.capture()
                    return self.publish(fresh)
            except BackupStopped:
                self.status("paused", error=None)
                return None
            except Exception as exc:
                self.status("deferred", error=f"{type(exc).__name__}: {exc}")
                return None

    def restore_files(self, snapshot, target, *, resume=False):
        with exclusive_lock(self.local / "capture.lock"):
            return self._restore_files(snapshot, target, resume=resume)

    def _restore_files(self, snapshot, target, *, resume=False):
        if not re.fullmatch(r"[0-9a-f]{64}", snapshot):
            raise ValueError("Use an exact complete snapshot ID")
        target = Path(target).resolve()
        identity = dict(snapshot=snapshot, repository=str(self.repository))
        if resume:
            if read_json(target/'restore-request.json') != identity:
                raise ValueError('Resume requires the same recorded snapshot and repository')
        elif target.exists() and any(target.iterdir()):
            raise ValueError("Restore requires an empty target; never restore onto running databases")
        protected = [self.workspace, self.stage, self.repository, self.settings.native_analytics_root.resolve(),
                     *[self.resolve(p) for p in self.config["required_paths"]]]
        if any(target == p or target.is_relative_to(p) or p.is_relative_to(target) for p in protected):
            raise ValueError("Restore target overlaps source, staging or backup storage")
        check_nas(self.repository)
        snapshots = json.loads(self.restic("snapshots", snapshot))
        if len(snapshots) != 1 or "system-complete" not in snapshots[0].get("tags", []):
            raise ValueError("Snapshot is not a verified complete candidate")
        # Restore each original root under a neutral directory. Recreating parent
        # C:/Users ACL/readonly attributes breaks non-admin Windows restores.
        # A mapping retains exact original locations without inheriting those
        # ancestors or ever overwriting production paths.
        target.mkdir(parents=True, exist_ok=True)
        write_json(target/'restore-request.json', identity)
        mapping = []
        sources = snapshots[0]["paths"]
        drives = {Path(source).drive for source in sources}
        if ('recovery-v1' in snapshots[0].get('tags', []) and drives == {self.workspace.drive}
                and self.workspace.drive and self.workspace.drive.upper() != 'C:'):
            # This recovery profile contains only selected data on the data
            # drive. One authenticated restore avoids rereading the NAS index
            # for every input file. Do not apply this to C:/Windows/User ACLs.
            drive = self.workspace.drive.rstrip(':')
            item = target / ('drive-' + drive)
            self.restic('restore', snapshot + ':/' + drive, '--target', str(item), '--verify',
                        '-o', 'local.connections=8')
            write_json(target/'restore-map.json', [dict(original=self.workspace.drive+'\\',
                restored=str(item), type='dir')])
            write_json(target/'restore-source.json', dict(snapshot=snapshot, repository=str(self.repository)))
            return target
        # The backup selects individual committed fragments. Restore their
        # authenticated snapshot subtree once, rather than launching restic
        # separately for every one of tens of thousands of immutable files.
        parquet_root = self.settings.native_analytics_root.resolve()/'parquet'
        fragments = [source for source in sources if Path(source).is_relative_to(parquet_root)]
        if fragments:
            fragment_set = set(fragments)
            sources = [source for source in sources if source not in fragment_set] + [str(parquet_root)]
        for index, source in enumerate(sources):
            source_path = Path(source)
            restic_path = "/" + source.replace("\\", "/").replace(":", "")
            item = target / f"root-{index:03d}"
            if source_path == parquet_root:
                # Retain a lake-root/parquet layout for isolated native readers.
                item = item / 'parquet'
            # Determine directory/file from the authenticated snapshot, not the
            # current PC (the original disk may no longer exist).
            listing = [json.loads(line) for line in self.restic("ls", snapshot, restic_path).splitlines() if line.startswith("{")]
            node = next((row for row in listing if row.get("path") == restic_path), None)
            if node is None:
                # Configured excluded roots (e.g. .env.example) are intentionally absent.
                continue
            if node.get("type") == "dir":
                self.restic("restore", snapshot + ":" + restic_path, "--target", str(item), "--verify")
            else:
                parent, name = restic_path.rsplit("/", 1)
                self.restic("restore", snapshot + ":" + parent, "--include", "/" + name,
                            "--target", str(item), "--verify")
            mapping.append(dict(original=str(source_path), restored=str(item), type=node.get("type")))
        write_json(target / "restore-map.json", mapping)
        write_json(target/'restore-source.json', dict(snapshot=snapshot, repository=str(self.repository)))
        return target
