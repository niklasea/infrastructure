#!/usr/bin/env python3
"""One-way copy of the sandbox handoff directory into /tmp/opencode/handoff.

Only regular files and directories are copied. Symlinks and special files are
skipped, and every lookup is relative to an opened directory with O_NOFOLLOW so
a symlink created by the sandbox cannot redirect a copy out of the handoff tree.
"""
import os
import stat
import time

SOURCE = "/home/opencode/handoff"
DESTINATION = "/tmp/opencode/handoff"
INTERVAL = 0.2

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def open_subdir(parent_fd, name, create):
    try:
        return os.open(name, _DIR_FLAGS, dir_fd=parent_fd)
    except FileNotFoundError:
        if not create:
            return None
    except OSError:
        return None
    try:
        os.mkdir(name, 0o700, dir_fd=parent_fd)
    except FileExistsError:
        pass
    except OSError:
        return None
    try:
        return os.open(name, _DIR_FLAGS, dir_fd=parent_fd)
    except OSError:
        return None


def copy_file(source_fd, dest_fd, name, counter):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=source_fd)
    except OSError:
        return
    temp_name = None
    try:
        source_stat = os.fstat(fd)
        if not stat.S_ISREG(source_stat.st_mode):
            return
        try:
            dest_stat = os.stat(name, dir_fd=dest_fd, follow_symlinks=False)
        except FileNotFoundError:
            dest_stat = None
        except OSError:
            return
        if dest_stat is not None:
            if not stat.S_ISREG(dest_stat.st_mode):
                return
            if source_stat.st_mtime_ns <= dest_stat.st_mtime_ns:
                return
        counter[0] += 1
        temp_name = f".{name}.handoff-{os.getpid()}-{counter[0]}"
        temp_fd = os.open(
            temp_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=dest_fd,
        )
        try:
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                while chunk:
                    chunk = chunk[os.write(temp_fd, chunk) :]
            os.fchmod(temp_fd, source_stat.st_mode & 0o777)
            os.utime(
                temp_fd,
                ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns),
            )
        finally:
            os.close(temp_fd)
        os.replace(
            temp_name,
            name,
            src_dir_fd=dest_fd,
            dst_dir_fd=dest_fd,
        )
        temp_name = None
    except OSError:
        pass
    finally:
        os.close(fd)
        if temp_name is not None:
            try:
                os.unlink(temp_name, dir_fd=dest_fd)
            except OSError:
                pass


def sync_dir(source_fd, dest_fd, counter):
    try:
        names = os.listdir(source_fd)
    except OSError:
        return
    for name in names:
        try:
            source_stat = os.stat(name, dir_fd=source_fd, follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISDIR(source_stat.st_mode):
            sub_source = open_subdir(source_fd, name, create=False)
            if sub_source is None:
                continue
            try:
                sub_dest = open_subdir(dest_fd, name, create=True)
                if sub_dest is None:
                    continue
                try:
                    sync_dir(sub_source, sub_dest, counter)
                finally:
                    os.close(sub_dest)
            finally:
                os.close(sub_source)
        elif stat.S_ISREG(source_stat.st_mode):
            copy_file(source_fd, dest_fd, name, counter)


def sync_once():
    try:
        source_fd = os.open(SOURCE, _DIR_FLAGS)
    except OSError:
        return
    try:
        dest_parent_fd = os.open(os.path.dirname(DESTINATION), _DIR_FLAGS)
    except OSError:
        os.close(source_fd)
        return
    try:
        # Server file tools can delete the export subdirectory; recreate it so
        # handoff sync recovers without a container restart or deploy.
        dest_fd = open_subdir(dest_parent_fd, "handoff", create=True)
        if dest_fd is None:
            return
        try:
            sync_dir(source_fd, dest_fd, [0])
        finally:
            os.close(dest_fd)
    finally:
        os.close(dest_parent_fd)
        os.close(source_fd)


def main():
    while True:
        try:
            sync_once()
        except Exception:
            pass
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
