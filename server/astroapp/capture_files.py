"""Browse capture folders and manage selected files without following symlinks."""
import asyncio
import os
import stat
import tempfile
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import acquisition, security
from .database import connection

router = APIRouter(prefix="/api/acquisition/files", dependencies=[Depends(security.require_session)])
DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW


def storage_roots():
    current = str(acquisition.roots()[0])
    default = str(acquisition.default_roots()[0])
    with connection() as db:
        archives = [row[0] for row in db.execute("SELECT DISTINCT root FROM exposure_storage ORDER BY root")]
    mounts = acquisition.mounted_storage()
    usb = [item["path"] for item in mounts if item["usb"]]
    results = []
    for name in dict.fromkeys((current, default, *usb, *archives)):
        path = Path(name)
        external = any(path.is_relative_to(base) for base in ("/mnt", "/media", "/run/media"))
        if external:
            if any(path.is_relative_to(item["path"]) for item in mounts):
                results.append({"path": name, "current": name == current})
            continue
        if not path.is_dir() or not os.access(path, os.R_OK | os.X_OK):
            continue
        try:
            with directory(path):
                pass
        except OSError:
            continue
        results.append({"path": name, "current": name == current})
    return results


def capture_root(name):
    if not any(item["path"] == name for item in storage_roots()):
        raise HTTPException(409, "This capture folder is unavailable")
    return Path(name)


def relative_path(name):
    path = Path(name)
    if path.is_absolute() or ".." in path.parts or any(part.startswith(".") for part in path.parts):
        raise HTTPException(422, "Choose a path inside the capture folder")
    return path


@contextmanager
def directory(root, path=Path(), create=False):
    fd = os.open("/", os.O_PATH | DIRECTORY)
    try:
        for index, part in enumerate((*root.parts[1:], *path.parts)):
            if create and index >= len(root.parts) - 1:
                with suppress(FileExistsError):
                    os.mkdir(part, 0o775, dir_fd=fd)
            next_fd = os.open(part, os.O_PATH | DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        readable = os.open(".", os.O_RDONLY | DIRECTORY, dir_fd=fd)
        try:
            yield readable
        finally:
            os.close(readable)
    finally:
        os.close(fd)


def list_directory(root, path):
    with directory(root, path) as fd, os.scandir(fd) as entries:
        return sorted([
            {"name": entry.name, "directory": entry.is_dir(follow_symlinks=False),
             "size": entry.stat(follow_symlinks=False).st_size}
            for entry in entries if not entry.name.startswith(".") and
            (entry.is_file(follow_symlinks=False) or entry.is_dir(follow_symlinks=False))
        ], key=lambda item: (not item["directory"], item["name"].casefold()))


@router.get("")
def browse(root: str | None = None, folder: str = ""):
    if root is None:
        return {"roots": storage_roots()}
    try:
        return {"entries": list_directory(capture_root(root), relative_path(folder))}
    except OSError as exc:
        raise HTTPException(409, "Cannot open this capture folder") from exc


class Selection(BaseModel):
    root: str
    paths: list[str] = Field(min_length=1, max_length=5000)
    action: Literal["copy", "move", "delete"]
    mount_id: str = ""


def selected_files(root, selection, cancel=None):
    files, folders = {}, set()
    pending = [relative_path(name) for name in selection]
    while pending:
        acquisition.check_usb_cancel(cancel)
        path = pending.pop()
        if not path.parts:
            raise HTTPException(422, "Select a file or folder inside the capture root")
        if path in folders or path in files:
            continue
        with directory(root, path.parent) as fd:
            info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            folders.add(path)
            pending.extend(path / child["name"] for child in list_directory(root,path))
        elif stat.S_ISREG(info.st_mode):
            files[path] = info.st_size
        else:
            raise HTTPException(422, "Only regular files and folders can be selected")
    return files, sorted(folders, key=lambda path: (-len(path.parts), str(path)))


def record_change(root, relative, new_root=None, new_relative=None):
    with connection() as db:
        rows = db.execute("""SELECT e.job_id,e.sequence FROM exposure_records e
            LEFT JOIN exposure_storage s USING(job_id,sequence) WHERE COALESCE(s.root,?)=? AND e.fits_path=?""",
            (str(acquisition.default_roots()[0]), str(root), str(relative))).fetchall()
        for job, sequence in rows:
            if new_root is None:
                db.execute("INSERT OR IGNORE INTO deleted_images (job_id,sequence) VALUES(?,?)", (job, sequence))
            else:
                db.execute("INSERT OR REPLACE INTO exposure_storage VALUES(?,?,?)", (job, sequence, str(new_root)))
                db.execute("UPDATE exposure_records SET fits_path=? WHERE job_id=? AND sequence=?",
                           (str(new_relative), job, sequence))


def remove_selection(data):
    root = capture_root(data.root)
    files, folders = selected_files(root, data.paths)
    removed, errors = 0, []
    for path in (*files, *folders):
        try:
            with directory(root, path.parent) as fd:
                if path in files:
                    os.unlink(path.name, dir_fd=fd)
                    record_change(root, path)
                else:
                    os.rmdir(path.name, dir_fd=fd)
                removed += 1
        except OSError as exc:
            errors.append(f"{path}: {exc.strerror or exc}")
    return {"removed": removed, "errors": errors}


def measure_usb_write(mount_id):
    _, destination = acquisition.usb_destination(mount_id)
    size = 100 * 1024**2
    block = bytes(1024**2)
    with directory(destination) as fd:
        # Pin the selected mount, even if the drive is unplugged during the test.
        info = Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines()
        if f"mnt_id:\t{mount_id.partition(':')[0]}" not in info:
            raise HTTPException(409, "The USB mount changed. Refresh the drive list and try again.")
        space = os.fstatvfs(fd)
        if space.f_bavail * space.f_frsize < size:
            raise HTTPException(409, "The USB speed test needs 100 MiB of free space.")
        test = tempfile.NamedTemporaryFile(dir=f"/proc/self/fd/{fd}", prefix=".astroapp-speed-", suffix=".bin", delete=False)
        try:
            with test:
                start = time.perf_counter()
                for _ in range(100):
                    test.write(block)
                test.flush()
                os.fsync(test.fileno())
                elapsed = time.perf_counter() - start
                if test.tell() != size:
                    raise OSError("Incomplete USB test write")
        finally:
            os.unlink(Path(test.name).name, dir_fd=fd)
    speed = size / elapsed / 1_000_000
    return {"bytes": size, "seconds": elapsed, "mb_per_second": speed, "slow": speed < 100}


@router.post("/usb-speed")
async def usb_speed(data: acquisition.UsbMove):
    coordinator = acquisition.coordinator
    if (coordinator.controls.locked() or coordinator.active or coordinator.previews or coordinator.video_cameras
            or (acquisition.usb_task and not acquisition.usb_task.done())):
        raise HTTPException(409, "Finish acquisition, video or file transfers before testing USB speed.")
    async with coordinator.controls:
        try:
            return await asyncio.to_thread(measure_usb_write, data.mount_id)
        except OSError as exc:
            raise HTTPException(409, f"USB speed test failed: {exc.strerror or exc}") from exc


def transfer_selection(data, progress, cancel=None):
    root = capture_root(data.root)
    mount, destination = acquisition.usb_destination(data.mount_id)
    if destination.is_relative_to(root) or root.is_relative_to(destination):
        raise HTTPException(409, "Choose a different destination drive")
    files, folders = selected_files(root, data.paths, cancel)
    paths = {path: acquisition.portable_path(path, mount.get("filesystem")) for path in (*files, *folders)}
    if len(set(paths.values())) != len(paths):
        raise HTTPException(409, "Selected names would collide on the USB filesystem")
    total = sum(files.values())
    progress.update(total_files=len(files), total_bytes=total)
    info = os.statvfs(destination)
    block = info.f_frsize
    needed = sum((size + block - 1) // block * block for size in files.values())
    if needed > info.f_bavail * block:
        raise HTTPException(409, "Not enough space on the USB drive for the selected files")
    for folder in reversed(folders):
        acquisition.check_usb_cancel(cancel)
        with directory(destination, paths[folder], create=True):
            pass
    errors = []
    for path, size in files.items():
        acquisition.check_usb_cancel(cancel)
        new_path = paths[path]
        try:
            if data.action == "move" and new_path != path:
                with connection() as db:
                    if db.execute("SELECT 1 FROM exposure_records WHERE fits_path=?", (str(new_path),)).fetchone():
                        raise OSError("The USB filename conflicts with another recorded capture")
            with directory(root, path.parent) as source, directory(destination,new_path.parent,create=True) as target:
                with tempfile.NamedTemporaryFile(dir=f"/proc/self/fd/{target}",prefix=".astroapp-",delete=False) as staged:
                    temporary = Path(staged.name)
                    try:
                        with os.fdopen(os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=source), "rb") as original:
                            info = os.fstat(original.fileno())
                            if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                                raise OSError("The source file changed during transfer")
                            while chunk := original.read(4 * 1024**2):
                                acquisition.check_usb_cancel(cancel)
                                staged.write(chunk)
                                progress["bytes_copied"] += len(chunk)
                        staged.flush()
                        os.fsync(staged.fileno())
                        if staged.tell() != size or not any(m["id"] == data.mount_id for m in acquisition.mounted_storage()):
                            raise OSError("The source size changed or USB drive was removed")
                        acquisition.check_usb_cancel(cancel)
                        os.close(os.open(new_path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o664, dir_fd=target))
                        try:
                            os.fchmod(staged.fileno(), 0o664)
                            os.replace(temporary.name, new_path.name, src_dir_fd=target, dst_dir_fd=target)
                            os.fsync(target)
                        except OSError:
                            os.unlink(new_path.name, dir_fd=target)
                            raise
                    finally:
                        temporary.unlink(missing_ok=True)
                if data.action == "move":
                    record_change(root, path, destination, new_path)
                    os.unlink(path.name, dir_fd=source)
                progress["moved"] += 1
        except OSError as exc:
            errors.append(f"{path}: {exc.strerror or exc}")
    if data.action == "move" and not errors:
        for folder in folders:
            acquisition.check_usb_cancel(cancel)
            try:
                with directory(root, folder.parent) as fd:
                    os.rmdir(folder.name, dir_fd=fd)
            except OSError as exc:
                errors.append(f"{folder}: {exc.strerror or exc}")
    return errors


@router.post("")
async def manage(data: Selection):
    if data.action == "delete":
        async with acquisition.coordinator.controls:
            if acquisition.coordinator.active or acquisition.coordinator.previews:
                raise HTTPException(409, "Wait for acquisition and preview processing before deleting files")
            try:
                return await asyncio.to_thread(remove_selection, data)
            except OSError as exc:
                raise HTTPException(409, f"The selection could not be opened: {exc.strerror or exc}") from exc
    return await acquisition.start_usb_export(data, transfer_selection)
