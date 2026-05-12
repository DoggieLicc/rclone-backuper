'''
    rclone-backuper.py - Multi-threaded script to compress multiple directories and copy to multiple remotes
    Author: DoggieLicc
    License: CC0 1.0 Universal Public Domain Dedication
    License text can be found at https://creativecommons.org/publicdomain/zero/1.0/
'''

import os
import sys
import logging
import threading
import subprocess

from datetime import datetime
from pathlib import Path

from typing import Optional, List, Union


try:
    os.chdir(os.path.dirname(sys.argv[0]))
except OSError:
    pass

current_date_str = datetime.now().strftime('%Y-%m-%d')

DRY_RUN: Union[str, bool] = (os.getenv('DRY_RUN') or 'false').upper().strip()
STREAM_LOG_LEVEL = (os.getenv('STREAM_LOG_LEVEL') or 'INFO').upper().strip()
FILE_LOG_LEVEL = (os.getenv('FILE_LOG_LEVEL') or 'DEBUG').upper().strip()
STOP_CONTAINERS: Union[str, bool] = (os.getenv('STOP_CONTAINERS') or 'false').upper().strip()
STOP_CONTAINERS_LABEL: str = (os.getenv('STOP_CONTAINERS_LABEL') or '').strip()
DOCKER_EXECUTABLE = (os.getenv('DOCKER_EXECUTABLE') or 'docker').strip()
RCLONE_TRANSFERS = int(os.getenv('RCLONE_TRANSFERS') or 16)
TEMP_DIR = Path(os.getenv('BACKUP_TEMP_DIR') or 'temp/')
CONF_DIR = Path(os.getenv('BACKUP_CONF_DIR') or 'conf/')
LOG_DIR = Path(os.getenv('BACKUP_LOG_DIR') or 'logs/')
SUBPROCESS_TIMEOUT = int(os.getenv('SUBPROCESS_TIMEOUT') or 3600)

REMOTES_PATH = CONF_DIR / 'remotes.list'
EXCLUDES_PATH = CONF_DIR / 'excludes.list'
DIRECTORIES_PATH = CONF_DIR / 'directories.list'
LOG_PATH = LOG_DIR / f'backup-{current_date_str}.log'

STREAM_LOG_LEVEL = logging.getLevelName(STREAM_LOG_LEVEL)
FILE_LOG_LEVEL = logging.getLevelName(FILE_LOG_LEVEL)

logger = logging.getLogger('rclone-backup')
logger.setLevel(logging.DEBUG)
formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

os.makedirs(LOG_DIR, exist_ok=True)
file_handler = logging.FileHandler(LOG_PATH)
file_handler.setLevel(FILE_LOG_LEVEL)
file_handler.setFormatter(formatter)

console_handler = logging.StreamHandler()
console_handler.setLevel(STREAM_LOG_LEVEL)
console_handler.setFormatter(formatter)

logger.addHandler(file_handler)
logger.addHandler(console_handler)

if DRY_RUN == 'TRUE':
    DRY_RUN = True
elif DRY_RUN == 'FALSE':
    DRY_RUN = False
else:
    DRY_RUN = True

if STOP_CONTAINERS == 'TRUE':
    STOP_CONTAINERS = True
elif STOP_CONTAINERS == 'FALSE':
    STOP_CONTAINERS = False
else:
    STOP_CONTAINERS = False


def read_lines_from_list(file: Path) -> List[str]:
    with open(file, 'r', encoding='utf-8') as f:
        raw_lines = f.readlines()

    stripped_lines = [l.strip() for l in raw_lines]
    lines = [l for l in stripped_lines if l and not l.startswith('#')]

    return lines


def delete_file(file_path: Path) -> None:
    try:
        file_path.unlink()
        logger.info('Deleted local archive: %s', file_path)
    except OSError as e:
        logger.error('Failed to delete %s: %s', file_path, e)


def check_archive(archive_path: Path) -> bool:
    if os.path.exists(archive_path) and os.path.isfile(archive_path):
        return os.path.getsize(archive_path) > 0

    return False


def check_directory(directory_path: Path) -> bool:
    return os.path.exists(directory_path) and os.path.isdir(directory_path)


def log_stream_line(line: str, default_level: int = logging.INFO) -> None:
    log_level = default_level
    if 'DEBUG' in line:
        log_level = logging.DEBUG
    if 'INFO' in line:
        log_level = logging.INFO
    if 'NOTICE' in line or 'WARN' in line:
        log_level = logging.WARNING
    if 'ERROR' in line:
        log_level = logging.ERROR

    logger.log(log_level, line)


def log_subprocess_output(
        stdout: Optional[str],
        stderr: Optional[str],
        stdout_level: int = logging.INFO,
        stderr_level: int = logging.WARNING
    ) -> None:
    if stdout:
        for line in stdout.splitlines():
            log_stream_line(line, stdout_level)

    if stderr:
        for line in stderr.splitlines():
            log_stream_line(line, stderr_level)


def run_subp(
        command: List[str],
        stdout_level: int = logging.INFO,
        stderr_level: int = logging.WARNING
    ) -> Optional[subprocess.CompletedProcess]:
    try:
        logger.info('Command ran: %s', ' '.join(command))
        process = subprocess.run(
            command,
            check=True,
            universal_newlines=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=SUBPROCESS_TIMEOUT if SUBPROCESS_TIMEOUT >= 1 else None
        )
    except subprocess.CalledProcessError as e:
        log_subprocess_output(str(e.stdout), str(e.stderr), stdout_level, logging.ERROR)
        logger.error('Error running command %s: %s', ' '.join(e.cmd), e)
        return None
    except subprocess.TimeoutExpired as e:
        log_subprocess_output(str(e.stdout), str(e.stderr), stdout_level, logging.ERROR)
        logger.error('Subprocess timed out after %d seconds: %s', e.timeout, ' '.join(e.cmd))
        return None

    log_subprocess_output(process.stdout, process.stderr, stdout_level, stderr_level)
    return process

def upload_dir(directory: Path, remote: str):
    remote_file = remote + '/' + directory.name
    dry_run_str = '--dry-run' if DRY_RUN else ''
    logger.info('Uploading %s to %s', directory, remote)
    command = [
        'rclone',
        'copyto', str(directory), remote_file, dry_run_str,
        '--transfers', str(RCLONE_TRANSFERS),
        '--no-update-modtime',
        '--log-format', 'UTC'
        ]
    command = [c for c in command if c]
    run_subp(command, stderr_level=logging.INFO)

def backup_dir(directory: Path, remotes: List[str]):
    directory_parent_name = directory.parent.name or 'ROOT'

    if not check_directory(directory):
        logger.error('Invalid directory path: %s', directory)
        return

    archive_path = TEMP_DIR / f'{directory_parent_name}-{directory.name}.tar.gz'

    with ArchiveContextManager(archive_path) as a:
        logger.info('Creating archive %s.tar.gz', directory.name)

        command = [
            'tar',
            '-czvf', str(a.resolve()),
            '--exclude', str(TEMP_DIR.resolve()), 
            '--exclude', str(LOG_DIR.resolve()),
            '-P', str(directory.resolve())
        ]

        if EXCLUDES_PATH.is_file():
            command.insert(len(command)-2, '-X')
            command.insert(len(command)-2, str(EXCLUDES_PATH.resolve()))

        run_subp(command)

        if not check_archive(a):
            logger.error('Archive %s not present, skipping', a)
            return

        secondary_threads = []
        for remote in remotes:
            t = threading.Thread(target=upload_dir, args=(a, remote))
            secondary_threads.append(t)

        for t in secondary_threads:
            t.start()

        for t in secondary_threads:
            t.join()


class ArchiveContextManager:
    def __init__(self, file_path: Path):
        self.file_path = file_path

    def __enter__(self) -> Path:
        return self.file_path

    def __exit__(self, exc_type, exc_value, traceback):
        delete_file(self.file_path)
        if exc_type is not None:
            info = (exc_type, exc_value, traceback)
            logger.error('Exception occurred: ', exc_info=info)


class DockerContextManager:
    def __init__(self, stop_containers: bool):
        self.stop_containers = stop_containers
        self.stopped_containers: List[str] = []

    def __enter__(self) -> None:
        if self.stop_containers:
            self.stop_docker_containers()

    def __exit__(self, exc_type, exc_value, traceback):
        if self.stop_containers:
            self.restart_docker_containers()

        if exc_type is not None:
            info = (exc_type, exc_value, traceback)
            logger.error('Exception occurred: ', exc_info=info)
            raise exc_value

    def list_docker_containers(self) -> List[str]:
        command = [DOCKER_EXECUTABLE, 'ps', '-q', '--filter', 'status=running']
        if STOP_CONTAINERS_LABEL:
            command += ['--filter', f'label={STOP_CONTAINERS_LABEL}']
        process = run_subp(command)
        if process is not None:
            return process.stdout.splitlines()
        return []

    def stop_docker_containers(self):
        containers = self.list_docker_containers()
        if not containers:
            logger.info('No containers to stop')
            return

        command = [DOCKER_EXECUTABLE, 'stop']
        for container in containers:
            command.append(container)

        logger.info('Stopping %d Docker containers...', len(containers))
        self.stopped_containers = containers
        try:
            run_subp(command)
        except BaseException:
            logger.critical('Was killed while stopping containers, gonna try to restart stopped containers...')
            self.restart_docker_containers()
            logger.critical('Crisis averted. Exiting...')
            raise

    def restart_docker_containers(self):
        if not self.stopped_containers:
            logger.info('No containers to restart')
            return

        logger.info('Restarting %d Docker containers...', len(self.stopped_containers))
        for container in self.stopped_containers:
            command = [DOCKER_EXECUTABLE, 'restart', container]
            logger.info('Restarting container: %s', container)
            run_subp(command)


def main():
    for dir_name in [TEMP_DIR, CONF_DIR]:
        os.makedirs(dir_name, exist_ok=True)

    remotes = read_lines_from_list(REMOTES_PATH)
    raw_directories = read_lines_from_list(DIRECTORIES_PATH)
    directories: List[Path] = [Path(d) for d in raw_directories]

    if DRY_RUN:
        logger.warning('DRY_RUN set to True')

    primary_threads = []
    for directory in directories:
        t = threading.Thread(target=backup_dir, args=(directory, remotes))
        primary_threads.append(t)

    for t in primary_threads:
        t.start()

    for t in primary_threads:
        t.join()

if __name__ == '__main__':
    if not DIRECTORIES_PATH.is_file():
        logger.critical('%s not found', DIRECTORIES_PATH)
        raise FileNotFoundError(f'File {DIRECTORIES_PATH} not found')

    if not REMOTES_PATH.is_file():
        logger.critical('%s not found', DIRECTORIES_PATH)
        raise FileNotFoundError(f'File {REMOTES_PATH}')

    if not EXCLUDES_PATH.is_file():
        logger.warning('%s is missing, not excluding any files.', EXCLUDES_PATH)

    with DockerContextManager(stop_containers=STOP_CONTAINERS):
        main()
