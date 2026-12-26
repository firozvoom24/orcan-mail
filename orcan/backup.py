"""Consistent online SQLite backup, with private file permissions and no overwrite."""
import argparse
import os
import sqlite3
from pathlib import Path
from dotenv import load_dotenv

def backup(output):
    load_dotenv()
    source=Path(os.getenv("ORCAN_DB","./data/orcan.sqlite3")).resolve()
    destination=Path(output).resolve()
    if source==destination or not source.is_file():
        raise ValueError("Choose a distinct output path; source must exist")
    fd=os.open(destination,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    os.close(fd)
    src=dst=None
    try:
        src=sqlite3.connect(source.as_uri()+"?mode=ro",uri=True,timeout=20)
        dst=sqlite3.connect(destination)
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise RuntimeError("Backup integrity check failed")
    except BaseException:
        if dst:
            dst.close()
            dst=None
        destination.unlink(missing_ok=True)
        raise
    finally:
        if dst:
            dst.close()
        if src:
            src.close()
    return destination

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",help="New private SQLite backup file")
    args=parser.parse_args()
    print(backup(args.output))
