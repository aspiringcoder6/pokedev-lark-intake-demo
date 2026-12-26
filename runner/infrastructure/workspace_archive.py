"""Export a dossier workspace independently of the Kiro session checkpoint."""

import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def archive_workspace(workspace: Path, destination: Path) -> Path:
    """ZIP the workspace contents to a file outside it. Pause writers before exporting."""
    workspace = Path(os.path.abspath(workspace))
    if workspace.resolve(strict=True) != workspace or not workspace.is_dir():
        raise ValueError('The source workspace must be a real directory.')
    destination = Path(destination)
    destination = destination.parent.resolve() / destination.name
    if destination.is_relative_to(workspace):
        raise ValueError('The archive must be outside the source workspace.')

    destination.parent.mkdir(parents=True, exist_ok=True)
    output = NamedTemporaryFile(dir=destination.parent, prefix='.workspace-', suffix='.tmp', delete=False)
    temporary = Path(output.name)
    try:
        with output, ZipFile(output, 'w', compression=ZIP_DEFLATED) as archive:
            pending = list(workspace.iterdir())
            while pending:
                path = pending.pop()
                name = path.relative_to(workspace).as_posix()
                mode = path.lstat().st_mode
                if stat.S_ISLNK(mode):
                    entry = ZipInfo(name)
                    entry.create_system = 3
                    entry.external_attr = mode << 16
                    archive.writestr(entry, os.fsencode(os.readlink(path)))
                elif path.is_junction():
                    raise ValueError(f'Cannot archive a junction: {name}')
                elif stat.S_ISDIR(mode):
                    archive.write(path, name)
                    pending.extend(path.iterdir())
                elif stat.S_ISREG(mode):
                    archive.write(path, name)
                else:
                    raise ValueError(f'Cannot archive a special file: {name}')
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination
