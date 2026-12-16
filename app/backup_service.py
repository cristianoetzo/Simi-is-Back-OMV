"""Backup SQLite automatici, verificati e con rotazione."""

import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path


PREFIX = "simi-is-back_"


def backup_directory(data_directory: Path) -> Path:
    """Cartella dei backup: RIEPILOGHI_BACKUP_DIR se impostata, altrimenti data/backups.

    Conviene puntarla a un disco o a una condivisione diversa da quella del database,
    così un guasto del disco dati non porta via anche i backup.
    """
    esterna = os.environ.get("RIEPILOGHI_BACKUP_DIR", "").strip()
    directory = Path(esterna) if esterna else Path(data_directory) / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def backup_retention() -> int:
    try:
        return max(1, min(365, int(os.environ.get("RIEPILOGHI_BACKUP_RETENTION", "14"))))
    except (TypeError, ValueError):
        return 14


def backup_interval_hours() -> int:
    try:
        return max(1, min(720, int(os.environ.get("RIEPILOGHI_BACKUP_INTERVAL_HOURS", "24"))))
    except (TypeError, ValueError):
        return 24


def _database_path(database_path: Path) -> Path:
    path = Path(database_path).resolve()
    if not path.is_file():
        raise FileNotFoundError("Database SQLite non trovato.")
    return path


def create_sqlite_backup(database_path: Path, directory: Path, kind: str = "manual") -> Path:
    """Crea una copia coerente tramite SQLite Online Backup API."""
    source_path = _database_path(database_path)
    target_dir = backup_directory(directory)
    safe_kind = kind if kind in {"automatico", "manuale", "pre-ripristino", "pre-migrazione"} else "manuale"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    destination = target_dir / f"{PREFIX}{safe_kind}_{stamp}.db"
    fd, temporary_name = tempfile.mkstemp(prefix=".backup-", suffix=".tmp", dir=target_dir)
    os.close(fd)
    source = None
    target = None
    try:
        source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True, timeout=30)
        target = sqlite3.connect(temporary_name, timeout=30)
        source.backup(target)
        check = target.execute("PRAGMA integrity_check").fetchone()
        if not check or check[0] != "ok":
            raise sqlite3.DatabaseError("Il controllo di integrità della copia non è riuscito.")
        target.commit()
        target.close()
        target = None
        os.chmod(temporary_name, 0o600)
        os.replace(temporary_name, destination)
        apply_retention(target_dir, backup_retention())
        return destination
    finally:
        if target is not None:
            target.close()
        if source is not None:
            source.close()
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def apply_retention(directory: Path, keep: int) -> None:
    files = sorted(
        (p for p in Path(directory).glob(f"{PREFIX}*.db") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in files[max(1, keep):]:
        old.unlink(missing_ok=True)


def backup_if_due(database_path: Path, directory: Path) -> Path | None:
    target_dir = backup_directory(directory)
    files = sorted(
        (p for p in target_dir.glob(f"{PREFIX}*.db") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    interval = backup_interval_hours() * 3600
    if files and (datetime.now().timestamp() - files[0].stat().st_mtime) < interval:
        return None
    return create_sqlite_backup(database_path, directory, "automatico")


def list_backups(directory: Path) -> list[dict]:
    target_dir = backup_directory(directory)
    items = []
    for path in sorted(target_dir.glob(f"{PREFIX}*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
        if not path.is_file():
            continue
        stat = path.stat()
        items.append({
            "name": path.name,
            "size": stat.st_size,
            "created": datetime.fromtimestamp(stat.st_mtime).astimezone(),
        })
    return items


def get_backup_path(directory: Path, name: str) -> Path:
    if not name.startswith(PREFIX) or Path(name).name != name or not name.endswith(".db"):
        raise ValueError("Nome backup non valido.")
    path = (Path(directory) / name).resolve()
    if path.parent != Path(directory).resolve() or not path.is_file():
        raise FileNotFoundError("Backup non trovato.")
    return path
