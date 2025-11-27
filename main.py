import os
import sys
import logging
import subprocess

from pathlib import Path


try:
    os.chdir(os.path.dirname(sys.argv[0]))
except OSError:
    pass


TEMP_DIR = Path('temp/')
CONF_DIR = Path('conf/')
LOG_DIR = Path('logs/')

REMOTES_PATH = CONF_DIR / 'remotes.list'
EXCLUDES_PATH = CONF_DIR / 'excludes.list'
DIRECTORIES_PATH = CONF_DIR / 'directories.list'
LOG_PATH = LOG_DIR / 'backup.log'

DRY_RUN = os.getenv('DRY_RUN') or 'true'
DRY_RUN = DRY_RUN.lower().strip()

STREAM_LOG_LEVEL = os.getenv('STREAM_LOG_LEVEL') or 'INFO'
STREAM_LOG_LEVEL = STREAM_LOG_LEVEL.upper().strip()
STREAM_LOG_LEVEL = logging.getLevelName(STREAM_LOG_LEVEL)

logger = logging.getLogger('rclone-backup')
logger.setLevel(logging.DEBUG)
formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

file_handler = logging.FileHandler(LOG_PATH)
file_handler.setLevel(logging.INFO)
file_handler.setFormatter(formatter)

console_handler = logging.StreamHandler()
console_handler.setLevel(STREAM_LOG_LEVEL)
console_handler.setFormatter(formatter)

logger.addHandler(file_handler)
logger.addHandler(console_handler)

if DRY_RUN == 'true':
    DRY_RUN = True
elif DRY_RUN == 'false':
    DRY_RUN = False
else:
    DRY_RUN = True

RCLONE_TRANSFERS = int(os.getenv('RCLONE_TRANSFERS') or 16)

def read_lines_from_list(file: Path) -> list[str]:
    with open(file, 'r', encoding='utf-8') as f:
        raw_lines: list[str] = f.readlines()

    stripped_lines: list[str] = [l.strip() for l in raw_lines]
    lines: list[str] = [l for l in stripped_lines if l and not l.startswith('#')]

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


def log_subprocess_output(stdout: str, stderr: str) -> None:
    for line in stdout.splitlines():
        logger.debug('Subprocess: %s', line)

    for line in stderr.splitlines():
        logger.warning('Subprocess: %s', line)

class ArchiveContextManager:
    def __init__(self, file_path: Path):
        self.file_path = file_path

    def __enter__(self) -> Path:
        return self.file_path

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is not None:
            info = (exc_type, exc_value, traceback)
            logger.error('Exception occurred: ', exc_info=info)

        delete_file(self.file_path)


def main():
    for dir_name in [TEMP_DIR, LOG_DIR, CONF_DIR]:
        os.makedirs(dir_name, exist_ok=True)

    remotes = read_lines_from_list(REMOTES_PATH)
    raw_directories = read_lines_from_list(DIRECTORIES_PATH)
    directories: list[Path] = [Path(d) for d in raw_directories]

    dry_run_str = '--dry-run' if DRY_RUN else ''

    if DRY_RUN:
        logger.warning('DRY_RUN set to True')

    for directory in directories:
        directory_parent_name = directory.parent.name or 'ROOT'

        if not check_directory(directory):
            logger.error('Invalid directory path: %s', directory)
            continue

        archive_path = TEMP_DIR / f'{directory_parent_name}-{directory.name}.tar.gz'

        with ArchiveContextManager(archive_path) as a:
            logger.info('Creating archive %s.tar.gz', directory.name)
            try:
                command = ['tar', '-czvf', str(a), '-X', str(EXCLUDES_PATH), str(directory)]
                logger.info('Command ran: %s', ' '.join(command))
                process = subprocess.run(
                    command,
                    check=True,
                    text=True,
                    capture_output=True
                )
            except subprocess.CalledProcessError as e:
                logger.warning('Error creating archive for %s: %s', a, e)
            finally:
                log_subprocess_output(process.stdout, process.stderr)

            if not check_archive(a):
                logger.error('Archive %s not present, skipping', a)
                continue

            for remote in remotes:
                logger.info('Uploading %s to %s', a, remote)
                try:
                    command = ['rclone', 'copy', str(a), remote, dry_run_str, '--transfers', str(RCLONE_TRANSFERS)]
                    command = [c for c in command if c]
                    logger.info('Command ran: %s', ' '.join(command))
                    process = subprocess.run(
                        command,
                        check=True,
                        text=True,
                        capture_output=True
                    )
                except subprocess.CalledProcessError as e:
                    logger.error('Error uploading %s to rclone: %s', a, e)
                finally:
                    log_subprocess_output(process.stdout, process.stderr)


if __name__ == '__main__':
    main()
