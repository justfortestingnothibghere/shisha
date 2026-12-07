"""Command line backup and restore.

    python manage.py backup
    python manage.py restore path/to/backup.zip     (stop the web server first)
"""
import sys

from shisha import backup, create_app

if __name__ == "__main__":
    data_dir = create_app().config["DATA_DIR"]
    if sys.argv[1:] == ["backup"]:
        print(f"{backup.folder(data_dir)}/{backup.create(data_dir)}")
    elif len(sys.argv) == 3 and sys.argv[1] == "restore":
        manifest, safety = backup.restore(data_dir, sys.argv[2])
        print(f"Restored {manifest['counts']}. Previous data saved as {safety}")
    else:
        sys.exit(__doc__)
