#!/usr/bin/env python3
"""Link the checkout's skills into local agent skill directories."""
import argparse
from pathlib import Path
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills-dir", action="append", type=Path,
                        help="Destination; repeat for multiple agents. Defaults to ~/.agents/skills and ~/.claude/skills.")
    parser.add_argument("--replace", action="store_true",
                        help="Back up existing skills before replacing them with links.")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parent.parent
    directories = args.skills_dir or [Path.home() / ".agents/skills", Path.home() / ".claude/skills"]
    directories = dict.fromkeys(path.expanduser().resolve() for path in directories)
    links = [(directory / name, repo / "skills" / name)
             for directory in directories for name in ("show-me", "serve-html-tailnet")]

    conflicts = []
    for destination, source in links:
        if destination.is_symlink() and destination.resolve() == source:
            continue
        if destination.exists() or destination.is_symlink():
            conflicts.append(destination)
    if conflicts and not args.replace:
        parser.error("Existing skills would be replaced; use --replace to back them up first:\n" +
                     "\n".join(str(path) for path in conflicts))

    backup_dir = None
    if conflicts:
        backup_root = Path.home() / ".local/state/show-me/skill-backups"
        backup_root.mkdir(parents=True, exist_ok=True)
        backup_dir = Path(tempfile.mkdtemp(prefix="skills-", dir=backup_root))

    for index, (destination, source) in enumerate(links):
        if destination.is_symlink() and destination.resolve() == source:
            print(f"LINKED={destination}")
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        backup = None
        if destination in conflicts:
            backup = backup_dir / f"{index}-{destination.name}"
            destination.rename(backup)
            print(f"BACKUP={destination} -> {backup}")
        try:
            destination.symlink_to(source, target_is_directory=True)
        except OSError:
            if backup is not None:
                backup.rename(destination)
            raise
        print(f"LINKED={destination}")


if __name__ == "__main__":
    main()
