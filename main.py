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

    stripped_lines: list[str] = [l.strip() for l in raw_lines if l]
    lines: list[str] = [l for l in stripped_lines if not l.startswith('#')]

    return lines


def main():
    for dir_name in [TEMP_DIR, LOG_DIR, CONF_DIR]:
        os.makedirs(dir_name, exist_ok=True)

    logger = logging.getLogger('rclone-backup')
    logger.setLevel(logging.DEBUG)
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    file_handler = logging.FileHandler(LOG_PATH)
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)
    
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

    remotes = read_lines_from_list(REMOTES_PATH)
    raw_directories = read_lines_from_list(DIRECTORIES_PATH)
    directories: list[Path] = [Path(d) for d in raw_directories]

    dry_run_str = '--dry-run' if DRY_RUN else ''

    if DRY_RUN:
        logger.warning('DRY_RUN set to True')

    for directory in directories:
        archive_name = f"{directory.name}.tar.gz"
        archive_path = TEMP_DIR / archive_name

        logger.info('Creating archive %s.tar.gz', directory.name)
        try:
            command = ['tar', '-czf', str(archive_path), '-X', str(EXCLUDES_PATH), str(directory)]
            logger.info('Command ran: %s', ' '.join(command))
            subprocess.run(
                command,
                check=True
            )
        except subprocess.CalledProcessError as e:
            logger.error('Error creating archive for %s: %s', archive_name, e)
            continue

        for remote in remotes:
            logger.info('Uploading %s to %s', archive_path, remote)
            try:
                command = ['rclone', 'sync', str(archive_path), remote, dry_run_str, '--transfers', str(RCLONE_TRANSFERS)]
                command = [c for c in command if c]
                logger.info('Command ran: %s', ' '.join(command))
                subprocess.run(
                    command,
                    check=True,
                    text=True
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
