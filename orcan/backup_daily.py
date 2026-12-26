"""Create a private, verified daily SQLite backup; retain the latest 14 dated backups."""
from datetime import datetime,timezone
from pathlib import Path
import os
import re
from .backup import backup

def main():
    folder=Path(os.getenv("ORCAN_BACKUP_DIR","/var/lib/orcan-mail/backups"))
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup(folder/f"orcan-mail-{stamp}.sqlite3")
    valid=sorted(p for p in folder.iterdir() if p.is_file() and not p.is_symlink()
        and re.fullmatch(r"orcan-mail-\d{8}T\d{6}Z\.sqlite3",p.name))
    for path in valid[:-14]:
        path.unlink()

if __name__=="__main__":
    main()
