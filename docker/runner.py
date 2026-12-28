"""Write only the mounted journal. Match the project owner's UID on Linux."""
import os
from pathlib import Path
import sys

project = Path("/project")
owner = project.stat()
journal = project / ".harness/runs"
if os.getuid() == 0:
    if journal.stat().st_uid == 0 and not any(journal.iterdir()):
        os.chown(journal, owner.st_uid, owner.st_gid)
    os.setgroups([])
    os.setgid(owner.st_gid)
    os.setuid(owner.st_uid)
if not os.access(journal, os.W_OK):
    sys.exit("Разрешите владельцу проекта запись в .harness/runs.")
if not (project / ".harness/project.json").is_file():
    sys.exit("Проверьте PROJECT и наличие .harness/project.json.")
os.execv(sys.executable, [sys.executable, "-B", "-m", "harness", *sys.argv[1:]])
