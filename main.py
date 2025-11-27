import os
import sys
import logging
import subprocess

from pathlib import Path


try:
    os.chdir(os.path.dirname(sys.argv[0]))
except OSError:
    pass

logger = logging.getLogger('rclone-backup')

TEMP_DIR = Path('temp/')
CONF_DIR = Path('conf/')
LOG_DIR = Path('logs/')

REMOTES_PATH = CONF_DIR / 'remotes.list'
EXCLUDES_PATH = CONF_DIR / 'excludes.list'
DIRECTORIES_PATH = CONF_DIR / 'directories.list'
LOG_PATH = LOG_DIR / 'backup.log'

DRY_RUN = os.getenv('DRY_RUN') or True
RCLONE_TRANSFERS = 16

def read_lines_from_list(file: Path) -> list[str]:
    with open(file, 'r', encoding='utf-8') as f:
        raw_lines: list[str] = f.readlines()

    stripped_lines: list[str] = [l.strip() for l in raw_lines]
    lines: list[str] = [l for l in stripped_lines if not l.startswith('#')]

    return lines


def main():
    logging.basicConfig(filename=LOG_PATH, level=logging.INFO)

    remotes = read_lines_from_list(REMOTES_PATH)
    raw_directories = read_lines_from_list(DIRECTORIES_PATH)
    directories: list[Path] = [Path(d) for d in raw_directories]
    excludes = read_lines_from_list(EXCLUDES_PATH)

    exclude_str = ' '.join(f'--exclude="{e}"' for e in excludes)
    dry_run_str = '--dry-run' if DRY_RUN else ''

    if DRY_RUN:
        logger.warning('DRY_RUN set to True')

    for dir_name in [TEMP_DIR, LOG_DIR, CONF_DIR]:
        os.makedirs(dir_name, exist_ok=True)

    for directory in directories:
        archive_name = f"{directory.name}.tar.gz"
        archive_path = TEMP_DIR / archive_name

        logger.log('Creating archive %s.tar.gz', directory.name)
        try:
            logger.log('Command ran: tar -czf %s -C %s %s', archive_path, directory, exclude_str)
            subprocess.run(
                ["tar", "-czf", str(archive_path), "-C", str(directory), exclude_str],
                check=True
            )
        except subprocess.CalledProcessError as e:
            logger.error('Error creating archive for %s: %s', archive_name, e)
            continue

        for remote in remotes:
            logger.log('Uploading %s to %s', archive_path, remote)
            try:
                logger.log('Command ran: rclone sync --transfers %s %s %s %s', RCLONE_TRANSFERS, archive_path, remote, dry_run_str)
                subprocess.run(
                    ["rclone", "sync", "--transfers", RCLONE_TRANSFERS, str(archive_path), remote, dry_run_str],
                    check=True
                )
            except subprocess.CalledProcessError as e:
                logger.error('Error uploading %s to rclone: %s', archive_name, e)
                continue

        try:
            archive_path.unlink()
            logger.info('Deleted local archive: %s', archive_path)
        except OSError as e:
            logger.error('Failed to delete %s: %s', archive_path, e)


if __name__ == '__main__':
    main()
