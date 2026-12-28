"""Доступ к проекту относительно открытых каталогов POSIX, без перехода по ссылкам."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import stat
from uuid import uuid4

from .contract import RUN_ID, Refusal, digest, name, parse, require

DIRECTORY = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
REGULAR = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
CONFIG_LIMIT = 256 * 1024
INPUT_LIMIT = 1024 * 1024
RECORD_LIMIT = 32 * 1024


@contextmanager
def directory(parent, child):
    fd = os.open(child, DIRECTORY, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def read_at(parent, filename, limit):
    # O_NONBLOCK не даёт зависнуть на FIFO между stat и open.
    info = os.stat(filename, dir_fd=parent, follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unsafe_path")
    with os.fdopen(os.open(filename, REGULAR, dir_fd=parent), "rb") as stream:
        opened = os.fstat(stream.fileno())
        require(os.path.samestat(opened, info) and opened.st_nlink == 1, "unsafe_path")
        require(opened.st_size <= limit, "input_too_large")
        data = stream.read(limit + 1)
        require(len(data) <= limit, "input_too_large")
        return data


def read_input(root, path):
    *folders, filename = path.split("/")
    try:
        with ExitStack() as stack:
            for folder in folders:
                root = stack.enter_context(directory(root, folder))
            return read_at(root, filename, INPUT_LIMIT)
    except FileNotFoundError:
        raise Refusal("missing_input") from None
    except OSError:
        raise Refusal("unsafe_path") from None


def read_contract(config):
    try:
        return read_at(config, "project.json", CONFIG_LIMIT)
    except FileNotFoundError:
        raise Refusal("invalid_project") from None
    except OSError:
        raise Refusal("unsafe_path") from None


def approval_file(filename, project):
    try:
        file = Path(filename)
        require(not file.resolve().is_relative_to(Path(project).resolve()))
        return parse(read_at(None, file, 4096))
    except (OSError, RuntimeError, Refusal):
        raise Refusal("approval_required") from None


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def save(config, result):
    """Публикация целого файла в том же каталоге, без замены чужой записи."""
    try:
        os.mkdir("runs", mode=0o700, dir_fd=config)
    except FileExistsError:
        pass
    with directory(config, "runs") as runs:
        result["run_id"] = uuid4().hex
        final = result["run_id"] + ".json"
        data = encode({"result": result, "checksum": digest(encode(result))})
        require(len(data) <= RECORD_LIMIT, "storage_error")
        tmp = "." + uuid4().hex
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600, dir_fd=runs)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.link(tmp, final, src_dir_fd=runs, dst_dir_fd=runs, follow_symlinks=False)
        finally:
            os.unlink(tmp, dir_fd=runs)


def load(runs, ident, project_id):
    require(name(ident, RUN_ID), "storage_error")
    try:
        wrapper = parse(read_at(runs, ident + ".json", RECORD_LIMIT))
        result = wrapper["result"]
        require(result["project_id"] == project_id and result["run_id"] == ident
                and result["command"] == "run" and type(result["started_at_ns"]) is int
                and digest(encode(result)) == wrapper["checksum"])
        return result
    except (KeyError, TypeError, RecursionError, Refusal, OSError):
        raise Refusal("storage_error") from None


def replay(config, ident, project_id):
    try:
        with directory(config, "runs") as runs:
            return load(runs, ident, project_id)
    except (OSError, Refusal):
        raise Refusal("replay_mismatch") from None


def status(config, project_id):
    # Считаем только опубликованные записи. Для последней читаем содержимое
    # каждой, чтобы не зависеть от mtime после копирования дерева.
    latest = None
    count = 0
    try:
        with directory(config, "runs") as runs:
            for filename in os.listdir(runs):
                if not filename.endswith(".json"):
                    continue
                count += 1
                row = load(runs, filename[:-5], project_id)
                if latest is None or row["started_at_ns"] > latest["started_at_ns"]:
                    latest = row
    except FileNotFoundError:
        return {"runs": 0, "last_run": None}
    except OSError:
        raise Refusal("storage_error") from None
    return {"runs": count, "last_run": latest}
